"""Integrated public Echo2 operation adapter; experimental, in-memory only."""
import hashlib, json, re, time, io
from pathlib import Path
from echo_file_transport import encrypt, decrypt
from contextlib import redirect_stdout, redirect_stderr
from echo_multi_client import canon, header, seal, unseal

PLAN = ("status","build","deploy","read","patch","build","deploy","http","screenshot","export","shutdown")
SOURCE = "src/views/HomePage.vue"
OLD = "Echo2 Remote Revision 1"
NEW = "Echo2 Encrypted Adapter Probe"
MAX_REQUEST = 8192
MAX_RESULT = 131072
MAX_WIRE = 180000

def digest(data):
    return hashlib.sha256(data).hexdigest()

def bounded(msg, limit=MAX_WIRE):
    raw=canon(msg)
    if len(raw)>limit: raise ValueError("oversize envelope")
    return raw

def decode(key, peer, expected, msg, limit):
    bounded(msg)
    raw=unseal(key,peer,expected,msg)
    if len(raw)>limit: raise ValueError("oversize payload")
    obj=json.loads(raw)
    if not isinstance(obj,dict) or canon(obj)!=raw: raise ValueError("invalid object")
    return obj

def validate(cmd, seq, read_sha):
    op=PLAN[seq]
    expected={"op":op}
    if op=="read": expected["path"]=SOURCE
    elif op=="patch":
        if not isinstance(read_sha,str) or not re.fullmatch("[0-9a-f]{64}",read_sha):
            raise ValueError("missing source hash")
        expected.update(path=SOURCE,sha256=read_sha,old=OLD,new=NEW)
    elif op=="http": expected["revision"]=NEW
    if cmd!=expected: raise ValueError("operation outside fixed public fixture plan")

class Peer:
    def __init__(self, session, key, peer, ttl=1200, clock=time.monotonic):
        self.session,self.key,self.peer=session,key,peer
        self.clock,self.deadline=clock,clock()+ttl
        self.seq=0
        self.previous=None
        self.read_sha=None
        self.failed=False
        self.closed=False
    def alive(self):
        if self.clock()>=self.deadline: raise TimeoutError("session expired")
    def h(self,sender,receiver,kind):
        return header(self.session,sender,receiver,self.seq,kind)
    def check_result(self, result):
        if not isinstance(result,dict) or type(result.get("ok")) is not bool or result.get("op")!=PLAN[self.seq]:
            raise ValueError("invalid agent result")
        if PLAN[self.seq]=="read" and result["ok"]:
            text=result.get("content")
            if not isinstance(text,str) or digest(text.encode())!=result.get("sha256"):
                raise ValueError("source result hash mismatch")
            return result["sha256"]
        return self.read_sha

class Controller(Peer):
    def __init__(self,*args,max_retries=3,**kw):
        super().__init__(*args,**kw)
        self.pending=None
        self.max_retries=max_retries
        self.retries=0
    def request(self,cmd):
        self.alive()
        if self.pending is not None or self.closed or self.failed or self.seq>=len(PLAN):
            raise ValueError("not ready")
        validate(cmd,self.seq,self.read_sha)
        obj={"cmd":cmd,"prior":digest(self.previous) if self.previous else None}
        self.pending=bounded(seal(self.key,self.peer,self.h("chat","runner","agent-command"),canon(obj)))
        self.retries=0
        return json.loads(self.pending)
    def retry(self):
        self.alive()
        if self.pending is None or self.retries>=self.max_retries: raise TimeoutError("no retry available")
        self.retries+=1
        return json.loads(self.pending)
    def accept(self,msg):
        self.alive()
        raw=bounded(msg)
        if raw==self.previous: return None
        if self.pending is None: raise ValueError("no pending command")
        obj=decode(self.key,self.peer,self.h("runner","chat","agent-result"),msg,MAX_RESULT)
        if set(obj)!={"request_sha256","result"} or obj["request_sha256"]!=digest(self.pending):
            raise ValueError("result not bound to request")
        result=obj["result"]
        self.read_sha=self.check_result(result)
        self.failed=not result["ok"]
        self.closed=PLAN[self.seq]=="shutdown" and result["ok"]
        self.seq+=1
        self.previous,self.pending=raw,None
        return result

class Worker(Peer):
    def __init__(self,*args,execute,**kw):
        super().__init__(*args,**kw)
        self.execute=execute
        self.last_request=None
        self.executions=0
        self.poisoned=False
    def respond(self,msg):
        self.alive()
        raw=bounded(msg)
        if raw==self.last_request and self.previous is not None:
            return json.loads(self.previous)
        if self.poisoned or self.closed or self.failed or self.seq>=len(PLAN):
            raise ValueError("worker terminal")
        obj=decode(self.key,self.peer,self.h("chat","runner","agent-command"),msg,MAX_REQUEST)
        if set(obj)!={"cmd","prior"} or obj["prior"]!=(digest(self.previous) if self.previous else None):
            raise ValueError("prior result binding mismatch")
        validate(obj["cmd"],self.seq,self.read_sha)
        self.poisoned=True # fail closed if execution/sealing fails; never rerun implicitly
        self.executions+=1
        try:
            # Python prints only; subprocess output must separately be audited.
            with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
                result=self.execute(obj["cmd"])
            new_sha=self.check_result(result)
            data=canon({"request_sha256":digest(raw),"result":result})
            if len(data)>MAX_RESULT: raise ValueError("oversize result")
            out=bounded(seal(self.key,self.peer,self.h("runner","chat","agent-result"),data))
        except Exception:
            raise RuntimeError("agent operation or result packaging failed") from None
        self.read_sha=new_sha
        self.failed=not result["ok"]
        self.closed=PLAN[self.seq]=="shutdown" and result["ok"]
        self.seq+=1
        self.last_request,self.previous=raw,out
        self.poisoned=False
        return json.loads(out)

# Fixed filenames for this experiment, not an unrestricted artifact API.
def artifact_entries(result):
    if result["op"]=="screenshot":
        name=result["file"]
        if not re.fullmatch(r"screen-[0-9]+\.png",name): raise ValueError("invalid screenshot name")
        return {name:result["sha256"]}
    if result["op"]=="export":
        files=result["files"]
        if set(files)!={"Echo2.zip","Echo2-debug.apk"}: raise ValueError("unexpected export files")
        return files
    return {}

def verify_artifacts(result, directory, output, key, peer, session, seq):
    expected=artifact_entries(result)
    if set(result.get("encrypted_files",{}))!=set(expected): raise ValueError("artifact list mismatch")
    for i,(name,sha) in enumerate(sorted(expected.items())):
        m=result["encrypted_files"][name]
        encrypted=Path(directory)/(name+".enc")
        if m["container_sha256"]!=digest(encrypted.read_bytes()): raise ValueError("container digest mismatch")
        info=decrypt(encrypted,Path(output)/name,key,peer,header(session,"runner","chat",seq,"artifact-"+str(i)))
        if info["name"]!=name or info["sha256"]!=sha or info["size"]!=m["bytes"]:
            raise ValueError("artifact manifest mismatch")

class IntegratedController(Controller):
    def __init__(self,*args,**kw):
        super().__init__(*args,**kw)
        self.closing=False
    def accept(self,msg):
        self.alive()
        raw=bounded(msg)
        if raw==self.previous: return None
        if self.closing:
            obj=decode(self.key,self.peer,self.h("runner","chat","close-receipt"),msg,MAX_RESULT)
            if obj!={"ack_sha256":digest(self.pending)}: raise ValueError("close receipt mismatch")
            self.previous,self.pending=raw,None
            self.closed=True;self.closing=False
            return obj
        result=super().accept(msg)
        if self.closed:self.closed=False  # shutdown result does not itself close transport
        return result
    def close(self):
        self.alive()
        if self.seq!=len(PLAN) or self.failed or self.closed or self.pending is not None: raise ValueError("not ready to close")
        self.pending=bounded(seal(self.key,self.peer,self.h("chat","runner","close-ack"),canon({"response_sha256":digest(self.previous)})))
        self.closing=True;self.retries=0
        return json.loads(self.pending)

class IntegratedWorker(Worker):
    def __init__(self,*args,execute,evidence,encrypted_dir,**kw):
        self.original_execute=execute
        self.evidence=Path(evidence).resolve()
        self.encrypted_dir=Path(encrypted_dir).resolve()
        if self.evidence==self.encrypted_dir or self.evidence in self.encrypted_dir.parents or self.encrypted_dir in self.evidence.parents:
            raise ValueError("plaintext and encrypted evidence must be separate")
        self.encrypted_dir.mkdir(mode=0o700)
        super().__init__(*args,execute=self.execute_and_encrypt,**kw)
    def execute_and_encrypt(self,cmd):
        result=self.original_execute(cmd)
        if result.get("ok"):
            entries=artifact_entries(result)
            if entries:
                result["encrypted_files"]={}
                for i,(name,expected) in enumerate(sorted(entries.items())):
                    src=self.evidence/name
                    if src.is_symlink() or not src.is_file() or digest(src.read_bytes())!=expected:
                        raise ValueError("artifact source mismatch")
                    dest=self.encrypted_dir/(name+".enc")
                    info=encrypt(src,dest,self.key,self.peer,header(self.session,"runner","chat",self.seq,"artifact-"+str(i)))
                    if info["sha256"]!=expected:raise ValueError("artifact changed")
                    result["encrypted_files"][name]={"bytes":info["size"],"container_sha256":digest(dest.read_bytes())}
        return result
    def respond(self,msg):
        self.alive()
        raw=bounded(msg)
        if raw==self.last_request and self.previous is not None:return json.loads(self.previous)
        if self.seq==len(PLAN) and not self.closed and not self.failed and not self.poisoned:
            obj=decode(self.key,self.peer,self.h("chat","runner","close-ack"),msg,MAX_REQUEST)
            if obj!={"response_sha256":digest(self.previous)}:raise ValueError("close ack mismatch")
            out=bounded(seal(self.key,self.peer,self.h("runner","chat","close-receipt"),canon({"ack_sha256":digest(raw)})))
            self.previous,self.last_request=out,raw
            self.closed=True
            return json.loads(out)
        out=super().respond(msg)
        if self.closed:self.closed=False
        return out

"""Bounded public Echo2 operation adapter; experimental, in-memory only."""
import hashlib, json, re, time, io
from contextlib import redirect_stdout, redirect_stderr
from echo_multi_client import canon, header, seal, unseal

# Artifact-bearing ops are deliberately excluded until encrypted export exists.
PLAN = ("status","build","deploy","read","patch","build","deploy","http","shutdown")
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

"""Fixed synthetic interactive experiment; no arbitrary command execution."""
import os, json, time, base64, subprocess, hashlib
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from echo_multi_client import canon, keygen
from echo_delivery_protocol import DeliveryWorker, wire

def public(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

def run_session(box, session, ttl=420, clock=time.monotonic):
    key=keygen()
    deadline=clock()+ttl
    box.put("ready.json", {"session":session,"public_key":public(key)})
    peer_obj=box.get("peer.json", deadline)
    if set(peer_obj)!={"session","public_key"} or peer_obj["session"]!=session:
        raise ValueError("invalid peer")
    peer=serialization.load_pem_public_key(peer_obj["public_key"].encode())
    if peer.key_size!=3072: raise ValueError("invalid key size")
    worker=DeliveryWorker(session,key,peer,ttl=max(0,deadline-clock()),clock=clock)
    dropped=[]
    for seq in range(4):
        q=box.get(f"q-{seq}-0.json",deadline)
        result=worker.respond(q)
        if seq in (0,3):
            # Deliberately withhold the first response after processing.
            before=worker.executions
            box.put(f"drop-{seq}.json", {"seq":seq,"executions":before,"response_sha256":hashlib.sha256(wire(result)).hexdigest()})
            retry=box.get(f"q-{seq}-1.json",deadline)
            if wire(q)!=wire(retry): raise ValueError("retry differs")
            repeated=worker.respond(retry)
            if wire(result)!=wire(repeated) or worker.executions!=before:
                raise ValueError("duplicate execution or changed response")
            result=repeated
            dropped.append(seq)
        box.put(f"r-{seq}.json",result)
        print("ROUND",seq,"PASS","executions",worker.executions,flush=True)
    if not worker.closed or worker.executions!=3: raise ValueError("close or execution count")
    box.put("summary.json",{"session":session,"executions":worker.executions,"closed":worker.closed,"dropped":dropped})
    print("REMOTE INTERACTIVE PASS",flush=True)

class GitHubBox:
    def __init__(self,repo,branch,root):
        self.repo,self.branch,self.root=repo,branch,root
    def api(self,args):
        return subprocess.run(["gh","api"]+args,capture_output=True,text=True,timeout=20)
    def endpoint(self,name):
        return f"repos/{self.repo}/contents/{self.root}/{name}"
    def put(self,name,obj):
        raw=canon(obj)
        if len(raw)>16384: raise ValueError("message too large")
        p=self.api(["--method","PUT",self.endpoint(name),"-f","branch="+self.branch,"-f","message=Synthetic interactive transport","-f","content="+base64.b64encode(raw).decode()])
        if p.returncode: raise RuntimeError("publish failed")
    def get(self,name,deadline):
        while time.monotonic()<deadline:
            p=self.api([self.endpoint(name)+"?ref="+self.branch,"--jq",".content"])
            if not p.returncode:
                raw=base64.b64decode("".join(p.stdout.split()),validate=True)
                if len(raw)>16384: raise ValueError("message too large")
                obj=json.loads(raw)
                if canon(obj)!=raw: raise ValueError("noncanonical message")
                return obj
            if "HTTP 404" not in p.stderr: raise RuntimeError("read failed")
            time.sleep(3)
        raise TimeoutError("session deadline")

if __name__=="__main__":
    sid=os.environ["GITHUB_RUN_ID"]+"-"+os.environ["GITHUB_RUN_ATTEMPT"]
    run_session(GitHubBox(os.environ["GITHUB_REPOSITORY"],os.environ["GITHUB_REF_NAME"],"transport-interactive/"+sid),sid)

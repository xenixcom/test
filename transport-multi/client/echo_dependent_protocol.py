"""Synthetic dependent command protocol; no general command execution."""
import hashlib, json, os, time
from echo_multi_client import canon, header, seal, unseal, keygen

REQ = ("source", "command", "command")
RES = ("receipt", "result", "artifact")
def digest(b):
    return hashlib.sha256(b).hexdigest()

class Endpoint:
    def __init__(self, role, session, key, peer, ttl=60, clock=time.monotonic):
        self.role, self.session, self.key, self.peer = role, session, key, peer
        self.clock, self.deadline = clock, clock()+ttl
        self.seq, self.phase = 0, "ready"
    def check(self, phase):
        if self.clock() >= self.deadline:
            raise TimeoutError("session expired")
        if self.seq >= len(REQ) or self.phase != phase:
            raise ValueError("invalid state")
    def pack(self, sender, receiver, kind, obj):
        return seal(self.key, self.peer, header(self.session,sender,receiver,self.seq,kind),canon(obj))
    def unpack(self, sender, receiver, kind, msg):
        if len(canon(msg)) > 16384:
            raise ValueError("envelope exceeds limit")
        raw=unseal(self.key,self.peer,header(self.session,sender,receiver,self.seq,kind),msg)
        if len(raw)>4096:
            raise ValueError("payload exceeds limit")
        obj=json.loads(raw)
        if not isinstance(obj,dict) or canon(obj)!=raw:
            raise ValueError("invalid canonical object")
        return obj

class Controller(Endpoint):
    def __init__(self, session, key, peer, **kw):
        super().__init__("chat",session,key,peer,**kw)
        self.last=None
        self.source=os.urandom(32).hex()
    def request(self):
        self.check("ready")
        obj={"source":self.source} if self.seq==0 else {"proof":digest(canon(self.last))}
        msg=self.pack("chat","runner",REQ[self.seq],obj)
        self.phase="waiting"
        return msg
    def accept(self,msg):
        self.check("waiting")
        obj=self.unpack("runner","chat",RES[self.seq],msg)
        expected=digest(canon({"source":self.source} if self.seq==0 else {"proof":digest(canon(self.last))}))
        if set(obj)!={"request_sha256","challenge"} or obj["request_sha256"]!=expected:
            raise ValueError("response does not bind request")
        if not isinstance(obj["challenge"],str) or len(obj["challenge"])!=64 or any(c not in "0123456789abcdef" for c in obj["challenge"]):
            raise ValueError("bad challenge")
        self.last=obj
        self.seq+=1
        self.phase="complete" if self.seq==len(REQ) else "ready"
        return obj

class Worker(Endpoint):
    def __init__(self, session, key, peer, **kw):
        super().__init__("runner",session,key,peer,**kw)
        self.last=None
    def respond(self,msg):
        self.check("ready")
        obj=self.unpack("chat","runner",REQ[self.seq],msg)
        if self.seq==0:
            if set(obj)!={"source"} or not isinstance(obj["source"],str) or len(obj["source"])!=64 or any(c not in "0123456789abcdef" for c in obj["source"]):
                raise ValueError("bad source")
        elif obj!={"proof":digest(canon(self.last))}:
            raise ValueError("missing dependent proof")
        response={"request_sha256":digest(canon(obj)),"challenge":os.urandom(32).hex()}
        out=self.pack("runner","chat",RES[self.seq],response)
        self.last=response
        self.seq+=1
        self.phase="complete" if self.seq==len(REQ) else "ready"
        return out

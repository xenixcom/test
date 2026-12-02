"""Bridge orchestration. Transport backend must be authorized separately."""
from dataclasses import dataclass
import re
from pathlib import Path
from echo2_integrated_adapter import PLAN, SOURCE, OLD, NEW

@dataclass(frozen=True)
class SourcePin:
    repository: str
    commit: str
    private: bool
    def __post_init__(self):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',self.repository):
            raise ValueError('invalid repository')
        if not re.fullmatch(r'[0-9a-f]{40}',self.commit) or type(self.private) is not bool:
            raise ValueError('invalid source identity')

@dataclass(frozen=True)
class Route:
    kind: str
    repository: str
    authorized: bool = False
    def check(self,source):
        if self.authorized is not True:
            raise PermissionError('execution route not authorized')
        if self.kind=='public-hosted':
            if source.private or self.repository!=source.repository:
                raise PermissionError('public runner is not a private or unrelated compute backend')
        elif self.kind in ('private-hosted','private-self-hosted'):
            if self.repository!=source.repository:
                raise PermissionError('execution repository mismatch')
        elif self.kind!='local':
            raise ValueError('unknown backend')

class Jumpboard:
    """Drive existing verified controller with a transport backend.

    backend.exchange(message, deadline) returns signed response or raises TimeoutError.
    backend.fetch_artifacts(seq, result, deadline) returns local ciphertext directory.
    Backend must enforce its own I/O deadlines. No hidden worker launch or billing.
    """
    def __init__(self,source,route,controller,backend,output_root):
        route.check(source)
        self.source,self.route=source,route
        self.c,self.backend=controller,backend
        self.output=Path(output_root)
        if not self.output.is_dir():raise ValueError('output root missing')
        self.events=[]
    def exchange(self,request):
        while True:
            self.c.alive()
            try:
                reply=self.backend.exchange(request,self.c.deadline)
            except TimeoutError:
                request=self.c.retry()
                continue
            result=self.c.accept(reply)
            if result is not None:return result
            request=self.c.retry() # stale exact previous reply; resend pending only
    def run(self):
        self.route.check(self.source)
        if self.c.seq!=0 or self.c.pending is not None:
            raise ValueError('fresh session required; durable resume not implemented')
        for seq,op in enumerate(PLAN):
            cmd={'op':op}
            if op=='read':cmd['path']=SOURCE
            if op=='patch':cmd.update(path=SOURCE,sha256=self.c.read_sha,old=OLD,new=NEW)
            if op=='http':cmd['revision']=NEW
            result=self.exchange(self.c.request(cmd))
            if not result['ok']:raise RuntimeError('agent operation failed')
            if op in ('screenshot','export'):
                ciphertext=self.backend.fetch_artifacts(seq,result,self.c.deadline)
                self.c.verify_batch(seq,ciphertext,self.output)
            self.events.append((seq,op))
        self.exchange(self.c.close())
        if not self.c.closed:raise RuntimeError('close not confirmed')
        return {'operations':len(self.events),'closed':True,'source_commit':self.source.commit}

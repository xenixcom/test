"""GitHub mailbox backend for an explicitly authorized execution route.
No runner launch; no private workload on public hosted compute.
Experimental, single-writer mailbox, no durable worker execution recovery.
"""
import base64, hashlib, json, os, re, subprocess, tempfile, time, urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from echo_multi_client import canon
from echo_jumpboard import SourcePin, Route
from echo_project_profile import DEFAULT_PROFILE
from echo2_integrated_adapter import PLAN, MAX_WIRE, artifact_entries, digest

CHUNK=262144
MAX_FILE=65*1024*1024
MAX_JSON=MAX_WIRE
SHA=re.compile(r'[0-9a-f]{40}')
SID=re.compile(r'[A-Za-z0-9_-]{1,128}')


def blob_sha(raw):
    return hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()

@dataclass(frozen=True)
class BoundSource:
    source: SourcePin
    tree: str
    def __post_init__(self):
        if not SHA.fullmatch(self.tree):raise ValueError('invalid source tree')
    def session(self,nonce,profile=DEFAULT_PROFILE):
        if not SID.fullmatch(nonce):raise ValueError('invalid session nonce')
        return nonce+'-'+digest(canon({'source':asdict(self.source),'tree':self.tree,'profile':asdict(profile)}))[:32]
    def verify_checkout(self, checkout, deadline):
        def git(*args):
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('checkout deadline')
            p=subprocess.run(['git','-C',str(checkout),*args],capture_output=True,timeout=min(remaining,15),check=True)
            return p.stdout.decode().strip()
        if Path(git('rev-parse','--show-toplevel')).resolve()!=Path(checkout).resolve():raise ValueError('checkout root mismatch')
        if git('rev-parse','HEAD')!=self.source.commit or git('rev-parse','HEAD^{tree}')!=self.tree:
            raise ValueError('checkout pin mismatch')
        if git('status','--porcelain=v1','--untracked-files=all'):
            raise ValueError('checkout dirty')

class GHError(Exception):
    def __init__(self,status): self.status=status;super().__init__('GitHub API request failed')

class GHCLI:
    """Uses host-provisioned gh authentication, never prints credentials or bodies."""
    def __call__(self,method,path,body,deadline):
        left=deadline-time.monotonic()
        if left<=0:raise TimeoutError('API deadline')
        cmd=['gh','api','--method',method,path]
        if body is not None:cmd+=['--input','-']
        try:
            p=subprocess.run(cmd,input=canon(body) if body is not None else None,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=min(20,left),check=False)
        except subprocess.TimeoutExpired:raise TimeoutError('API timeout') from None
        if p.returncode:
            m=re.search(rb'HTTP (\d{3})',p.stderr)
            raise GHError(int(m.group(1)) if m else 0)
        if len(p.stdout)>2*MAX_WIRE+2*CHUNK:raise ValueError('API response too large')
        return json.loads(p.stdout)

class GitHubMailbox:
    def __init__(self, bound, route, branch, nonce, api=None, poll=1, profile=DEFAULT_PROFILE):
        route.check(bound.source)
        # Local execution can use a matching private source repo as its mailbox;
        # do not place private metadata or payload in a different public repo.
        if route.repository!=bound.source.repository:raise PermissionError('mailbox repository mismatch')
        if not branch or len(branch)>200:raise ValueError('invalid branch')
        self.bound,self.route,self.branch=bound,route,branch
        self.profile=profile
        self.session=bound.session(nonce,profile);self.root='jumpboard-mailbox/'+self.session
        self.api=api or GHCLI();self.poll=poll
        self.prefix='repos/'+bound.source.repository
    def call(self,method,path,body,deadline):
        if time.monotonic()>=deadline:raise TimeoutError('mailbox deadline')
        return self.api(method,self.prefix+path,body,deadline)
    def path(self,name):
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,150}',name) or name in ('.','..'):raise ValueError('invalid mailbox name')
        return '/contents/'+self.root+'/'+name
    def get_now(self,name,deadline):
        try:
            v=self.call('GET',self.path(name)+'?ref='+urllib.parse.quote(self.branch,safe=''),None,deadline)
        except GHError as e:
            if e.status==404:return None
            raise
        b=base64.b64decode(''.join(v['content'].split()),validate=True)
        if len(b)>MAX_JSON or blob_sha(b)!=v['sha']:raise ValueError('mailbox blob mismatch')
        o=json.loads(b)
        if not isinstance(o,dict) or canon(o)!=b:raise ValueError('noncanonical message')
        return o
    def get(self,name,deadline):
        while time.monotonic()<deadline:
            v=self.get_now(name,deadline)
            if v is not None:return v
            time.sleep(min(self.poll,max(0,deadline-time.monotonic())))
        raise TimeoutError('mailbox message unavailable')
    def put(self,name,obj,deadline):
        raw=canon(obj)
        if len(raw)>MAX_JSON:raise ValueError('message too large')
        # Never overwrite; an ambiguous commit is reconciled by exact readback.
        v=self.get_now(name,deadline)
        if v is not None:
            if canon(v)!=raw:raise ValueError('immutable mailbox conflict')
            return
        try:
            self.call('PUT',self.path(name),{'branch':self.branch,'message':'Jumpboard immutable message','content':base64.b64encode(raw).decode()},deadline)
        except (GHError,TimeoutError):
            v=self.get_now(name,deadline)
            if v is None:raise
            if canon(v)!=raw:raise ValueError('immutable mailbox conflict')
            return
        if canon(self.get(name,deadline))!=raw:raise ValueError('mailbox readback mismatch')
    def put_blob(self,b,deadline):
        if not 0<len(b)<=CHUNK:raise ValueError('blob length')
        v=self.call('POST','/git/blobs',{'encoding':'base64','content':base64.b64encode(b).decode()},deadline)
        if v['sha']!=blob_sha(b):raise ValueError('blob write mismatch')
        return {'sha':v['sha'],'bytes':len(b)}
    def get_blob(self,part,deadline):
        sha,n=part['sha'],part['bytes']
        if not SHA.fullmatch(sha) or type(n)is not int or not 0<n<=CHUNK:raise ValueError('invalid part')
        v=self.call('GET','/git/blobs/'+sha,None,deadline)
        b=base64.b64decode(''.join(v['content'].split()),validate=True)
        if len(b)!=n or blob_sha(b)!=sha:raise ValueError('blob read mismatch')
        return b
    def publish_artifacts(self,seq,result,folder,deadline):
        entries=artifact_entries(result)
        files={}
        for name in sorted(entries):
            p=Path(folder)/(name+'.enc');n=p.stat().st_size
            if not 0<n<=MAX_FILE:raise ValueError('artifact size')
            d=hashlib.sha256();parts=[]
            with p.open('rb') as f:
                while b:=f.read(CHUNK):
                    d.update(b);parts.append(self.put_blob(b,deadline))
            if d.hexdigest()!=result['encrypted_files'][name]['container_sha256']:raise ValueError('artifact source mismatch')
            files[name]={'bytes':n,'sha256':d.hexdigest(),'parts':parts}
        self.put(f'a-{seq}.json',{'session':self.session,'seq':seq,'files':files},deadline)
    def download_artifacts(self,seq,result,root,deadline):
        m=self.get(f'a-{seq}.json',deadline);expected=artifact_entries(result)
        if m.get('session')!=self.session or m.get('seq')!=seq or set(m['files'])!=set(expected):raise ValueError('artifact manifest mismatch')
        folder=Path(tempfile.mkdtemp(prefix='cipher-',dir=root))
        try:
            for name in sorted(expected):
                v=m['files'][name];n=v['bytes'];parts=v['parts']
                if type(n)is not int or not 0<n<=MAX_FILE or len(parts)!=(n+CHUNK-1)//CHUNK:raise ValueError('artifact bounds')
                if v['sha256']!=result['encrypted_files'][name]['container_sha256']:raise ValueError('artifact signed digest mismatch')
                h=hashlib.sha256();total=0
                with (folder/(name+'.enc')).open('xb') as f:
                    for i,part in enumerate(parts):
                        b=self.get_blob(part,deadline)
                        if len(b)!=min(CHUNK,n-i*CHUNK):raise ValueError('part length mismatch')
                        f.write(b);h.update(b);total+=len(b)
                if total!=n or h.hexdigest()!=v['sha256']:raise ValueError('artifact digest mismatch')
            return folder
        except BaseException:
            import shutil;shutil.rmtree(folder);raise

class GitHubBackend:
    def __init__(self,box,download_root,attempt_wait=120):
        self.box=box;self.root=Path(download_root);self.wait=attempt_wait
    def exchange(self,msg,deadline):
        seq=msg['header']['seq']
        if msg['header']['session']!=self.box.session or type(seq)is not int or not 0<=seq<=len(PLAN):raise ValueError('wrong session or sequence')
        end=min(deadline,time.monotonic()+self.wait)
        self.box.put(f'q-{seq}.json',msg,end)
        return self.box.get(f'r-{seq}.json',end)
    def fetch_artifacts(self,seq,result,deadline):
        return self.box.download_artifacts(seq,result,self.root,deadline)

def serve(box,worker):
    """Use only after local checkout verification and peer key provisioning."""
    if worker.session!=box.session or worker.profile!=box.profile:raise ValueError('worker source/session/profile mismatch')
    for seq in range(len(PLAN)+1):
        q=box.get(f'q-{seq}.json',worker.deadline)
        r=worker.respond(q)
        # Signed result is decrypted by controller; the worker's own cached
        # artifact metadata supplies names and ciphertext hash for publication.
        if seq<len(PLAN) and PLAN[seq] in ('screenshot','export') and not worker.failed:
            if not hasattr(worker,'last_artifact_result'):raise RuntimeError('artifact-aware worker required')
            box.publish_artifacts(seq,worker.last_artifact_result,worker.encrypted_dir,worker.deadline)
        box.put(f'r-{seq}.json',r,worker.deadline)
        if worker.failed or worker.closed:return
    raise RuntimeError('missing close')

from echo2_integration_guards import VerifiedWorker
class MailboxWorker(VerifiedWorker):
    def execute_and_encrypt(self,cmd):
        result=super().execute_and_encrypt(cmd)
        if result.get('ok') and cmd['op'] in ('screenshot','export'):
            self.last_artifact_result=result
        return result

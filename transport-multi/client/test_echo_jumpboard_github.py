import base64, hashlib, json, os, subprocess, tempfile, threading, time, unittest, zipfile
from pathlib import Path
from echo_multi_client import keygen, canon
from echo2_integrated_adapter import PLAN, OLD, NEW
from echo2_integration_guards import VerifiedController
from echo_jumpboard import SourcePin, Route, Jumpboard
from echo_jumpboard_github import BoundSource, GHError, GitHubMailbox, GitHubBackend, MailboxWorker, serve, blob_sha

class TestAPI:
    def __init__(self):self.files={};self.blobs={};self.lock=threading.Lock();self.lost=False
    def __call__(self,method,path,body,deadline):
        with self.lock:
            path=path.split('?')[0]
            if '/contents/' in path:
                if method=='GET':
                    if path not in self.files:raise GHError(404)
                    b=self.files[path];return {'content':base64.b64encode(b).decode(),'sha':blob_sha(b)}
                if path in self.files:raise GHError(422)
                self.files[path]=base64.b64decode(body['content'])
                if path.endswith('/q-4.json') and not self.lost:
                    self.lost=True;raise GHError(503) # committed but acknowledgement lost
                return {}
            if path.endswith('/git/blobs'):
                b=base64.b64decode(body['content']);sha=blob_sha(b);self.blobs[sha]=b;return {'sha':sha}
            b=self.blobs[path.rsplit('/',1)[1]];return {'content':base64.b64encode(b).decode()}

class Tests(unittest.TestCase):
    def test_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            def git(*args):return subprocess.check_output(['git','-C',d,*args],stderr=subprocess.DEVNULL).decode().strip()
            git('init');Path(d,'hello').write_text('example');git('add','hello');git('-c','user.name=fixture','-c','user.email=fixture@example.invalid','commit','-m','fixture')
            bound=BoundSource(SourcePin('example/private',git('rev-parse','HEAD'),True),git('rev-parse','HEAD^{tree}'))
            bound.verify_checkout(d,time.monotonic()+10)
            other=BoundSource(bound.source,'a'*40)
            self.assertNotEqual(bound.session('n'),other.session('n'))
            with self.assertRaises(ValueError):other.verify_checkout(d,time.monotonic()+10)
            Path(d,'hello').write_text('changed')
            with self.assertRaises(ValueError):bound.verify_checkout(d,time.monotonic()+10)
            with self.assertRaises(PermissionError):GitHubMailbox(bound,Route('public-hosted','example/public',True),'test','n',TestAPI())
    def test_mailbox(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);ev=root/'evidence';ev.mkdir();out=root/'out';out.mkdir();download=root/'download';download.mkdir()
            bound=BoundSource(SourcePin('example/public','a'*40,False),'b'*40);route=Route('local','example/public',True)
            api=TestAPI();box=GitHubMailbox(bound,route,'test','n',api,poll=.005)
            a,b=keygen(),keygen();c=VerifiedController(box.session,a,b.public_key(),ttl=20);calls=[];page=root/'page';page.write_text(OLD)
            def execute(cmd):
                op=cmd['op'];calls.append(op);r={'op':op,'ok':True}
                if op=='read':r.update(content=page.read_text(),sha256=hashlib.sha256(page.read_bytes()).hexdigest())
                if op=='patch':page.write_text(page.read_text().replace(cmd['old'],cmd['new']))
                if op=='screenshot':
                    f=ev/'screen-1.png';f.write_bytes(b'screenshot');r.update(file=f.name,sha256=hashlib.sha256(f.read_bytes()).hexdigest())
                if op=='export':
                    with zipfile.ZipFile(ev/'Echo2.zip','w') as z:z.write(page,'Echo2/HomePage.vue')
                    (ev/'Echo2-debug.apk').write_bytes(os.urandom(600000));r['files']={n:hashlib.sha256((ev/n).read_bytes()).hexdigest() for n in ('Echo2.zip','Echo2-debug.apk')}
                return r
            w=MailboxWorker(box.session,b,a.public_key(),ttl=20,execute=execute,evidence=ev,encrypted_dir=root/'cipher');errors=[]
            def worker():
                try:serve(box,w)
                except BaseException as e:errors.append(e)
            t=threading.Thread(target=worker,daemon=True);t.start()
            r=Jumpboard(bound.source,route,c,GitHubBackend(box,download),out).run();t.join(5)
            self.assertFalse(t.is_alive());self.assertFalse(errors);self.assertTrue(r['closed'] and w.closed);self.assertEqual(calls,list(PLAN));self.assertTrue(api.lost)
            self.assertEqual((out/'batch-9'/'Echo2-debug.apk').read_bytes(),(ev/'Echo2-debug.apk').read_bytes());self.assertGreaterEqual(len(api.blobs),5)
            self.assertEqual(page.read_text(),NEW)
            with self.assertRaises(ValueError):box.put('q-4.json',{'different':True},time.monotonic()+5)
if __name__=='__main__':unittest.main(verbosity=2)

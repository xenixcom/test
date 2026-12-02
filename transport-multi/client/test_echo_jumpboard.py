import unittest, tempfile, os, hashlib, shutil, zipfile
from pathlib import Path
from echo_multi_client import keygen,canon
from echo2_integrated_adapter import PLAN,OLD,NEW
from echo2_integration_guards import VerifiedController,VerifiedWorker
from echo_jumpboard import SourcePin,Route,Jumpboard

class Mailbox:
    """Filesystem-backed simulated transport, separate sender/receiver files."""
    def __init__(self,root,worker):
        self.root=root;self.w=worker;self.n=0;self.drops=set();self.downloads=[]
    def exchange(self,msg,deadline):
        import json,time
        if time.monotonic()>=deadline:raise TimeoutError('expired')
        i=self.n;self.n+=1
        q=self.root/f'q-{i}.json';q.write_bytes(canon(msg))
        r=self.w.respond(json.loads(q.read_bytes()))
        seq=msg['header']['seq']
        p=self.root/f'r-{i}.json';p.write_bytes(canon(r))
        if seq in (4,len(PLAN)) and seq not in self.drops:
            self.drops.add(seq);raise TimeoutError('injected response loss')
        return json.loads(p.read_bytes())
    def fetch_artifacts(self,seq,result,deadline):
        d=self.root/f'download-{seq}';d.mkdir()
        for name in result['encrypted_files']:
            shutil.copyfile(self.w.encrypted_dir/(name+'.enc'),d/(name+'.enc'))
        self.downloads.append(seq);return d

class Tests(unittest.TestCase):
    def test_route_gate(self):
        p=SourcePin('example/private','a'*40,True)
        for r in (Route('public-hosted','example/public',True),Route('private-hosted','example/private'),Route('private-self-hosted','example/other',True)):
            with self.assertRaises(PermissionError):r.check(p)
        Route('private-self-hosted','example/private',True).check(p)
        Route('local','example/private',True).check(p)
    def test_bridge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); evidence=root/'evidence';evidence.mkdir();out=root/'out';out.mkdir();mb=root/'mailbox';mb.mkdir()
            a,b=keygen(),keygen();c=VerifiedController('jumpboard-test',a,b.public_key());calls=[]
            page=root/'HomePage.vue';page.write_text(OLD)
            def execute(cmd):
                op=cmd['op'];calls.append(op);r={'op':op,'ok':True}
                if op=='read':r.update(content=page.read_text(),sha256=hashlib.sha256(page.read_bytes()).hexdigest())
                if op=='patch':
                    assert hashlib.sha256(page.read_bytes()).hexdigest()==cmd['sha256'];page.write_text(page.read_text().replace(cmd['old'],cmd['new']))
                if op=='screenshot':
                    f=evidence/'screen-1.png';f.write_bytes(b'synthetic screenshot');r.update(file=f.name,sha256=hashlib.sha256(f.read_bytes()).hexdigest())
                if op=='export':
                    with zipfile.ZipFile(evidence/'Echo2.zip','w') as z:z.write(page,'Echo2/HomePage.vue')
                    (evidence/'Echo2-debug.apk').write_bytes(b'synthetic apk');r['files']={n:hashlib.sha256((evidence/n).read_bytes()).hexdigest() for n in ('Echo2.zip','Echo2-debug.apk')}
                return r
            w=VerifiedWorker('jumpboard-test',b,a.public_key(),execute=execute,evidence=evidence,encrypted_dir=root/'cipher')
            backend=Mailbox(mb,w);source=SourcePin('example/public-fixture','b'*40,False)
            j=Jumpboard(source,Route('local','example/public-fixture',True),c,backend,out)
            r=j.run();self.assertTrue(r['closed'] and w.closed);self.assertEqual(r['operations'],11);self.assertEqual(calls,list(PLAN));self.assertEqual(w.executions,11);self.assertEqual(backend.drops,{4,11});self.assertEqual(backend.downloads,[8,9]);self.assertEqual(page.read_text(),NEW)
            with zipfile.ZipFile(out/'batch-9'/'Echo2.zip') as z:self.assertEqual(z.read('Echo2/HomePage.vue').decode(),NEW)
            self.assertEqual((out/'batch-9'/'Echo2-debug.apk').read_bytes(),b'synthetic apk')
            self.assertEqual(backend.n,14)
if __name__=='__main__':unittest.main(verbosity=2)

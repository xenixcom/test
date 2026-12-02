import unittest, tempfile, os, io, json, zipfile, importlib.util, types
from pathlib import Path
from contextlib import redirect_stdout
from unittest.mock import patch
from echo_multi_client import keygen,canon
from echo2_integrated_adapter import PLAN,SOURCE,OLD,NEW,digest
from echo2_integration_guards import VerifiedController,VerifiedWorker,run_bounded
from echo_multi_client import seal
import time,sys

class IntegratedTest(unittest.TestCase):
    def test_original_core_with_emulator_and_build_stubs(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=root/"starter/Echo2";p.mkdir(parents=True)
            (p/"capacitor.config.ts").write_text("fixture")
            page=p/SOURCE;page.parent.mkdir(parents=True);page.write_text("<div>"+OLD+"</div>")
            apk=p/"android/app/build/outputs/apk/debug/app-debug.apk";apk.parent.mkdir(parents=True)
            calls=[]; build_count=[0]
            def run(args,**kw):
                calls.append(tuple(args))
                if args[0]=="npm":
                    build_count[0]+=1
                    apk.write_bytes(("mock APK "+str(build_count[0])+page.read_text()).encode())
                return types.SimpleNamespace(returncode=0,stdout="synthetic build log" if args[0]!="adb" else "123")
            def urlopen(url,**kw):
                return io.StringIO(json.dumps([{"webSocketDebuggerUrl":"ws://fixture"}] if "9222" in url else {"method":"GET","path":"/v5"}))
            class WS:
                def send(self,s):self.expr=json.loads(s)["params"]["expression"]
                def recv(self):
                    v=page.read_text().removeprefix("<div>").removesuffix("</div>") if "#v5-revision" in self.expr else True
                    return json.dumps({"id":1,"result":{"result":{"value":v}}})
                def close(self):pass
            oldcwd=os.getcwd()
            try:
                os.chdir(root)
                with patch.dict(os.environ,{"GITHUB_RUN_ID":"fixture","GITHUB_RUN_ATTEMPT":"1"}):
                    spec=importlib.util.spec_from_file_location("echo2_ops_fixture",Path(__file__).parent/"echo2_original_operations.py")
                    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
                a,b=keygen(),keygen()
                c=VerifiedController("fixture-session",a,b.public_key())
                w=VerifiedWorker("fixture-session",b,a.public_key(),execute=mod.execute,evidence=mod.evidence,encrypted_dir=root/"cipher")
                out=root/"restored";out.mkdir()
                capture=io.StringIO()
                with patch.object(mod.subprocess,"run",side_effect=run),patch.object(mod.subprocess,"check_output",return_value=b"mock screenshot"),patch.object(mod.time,"sleep"),patch.object(mod.urllib.request,"urlopen",side_effect=urlopen),patch.object(mod.websocket,"create_connection",return_value=WS()),redirect_stdout(capture):
                    for seq,op in enumerate(PLAN):
                        cmd={"op":op}
                        if op=="read":cmd["path"]=SOURCE
                        if op=="patch":cmd.update(path=SOURCE,sha256=c.read_sha,old=OLD,new=NEW)
                        if op=="http":cmd["revision"]=NEW
                        q=c.request(cmd);r=w.respond(q)
                        self.assertEqual(canon(r),canon(w.respond(c.retry())))
                        result=c.accept(r)
                        self.assertTrue(result["ok"],result)
                        self.assertEqual(w.executions,seq+1)
                        if op in ("screenshot","export"):
                            if op=="export":
                                bad=w.encrypted_dir/"Echo2.zip.enc"
                                original=bad.read_bytes()
                                bad.write_bytes(original[:-1])
                                with self.assertRaises(ValueError):
                                    c.verify_batch(seq,w.encrypted_dir,out)
                                self.assertFalse((out/f"batch-{seq}").exists())
                                self.assertFalse(list(out.glob(".echo-stage-*")))
                                bad.write_bytes(original)
                                deferred_seq=seq
                            else:
                                c.verify_batch(seq,w.encrypted_dir,out)
                    self.assertFalse(c.closed or w.closed)
                    with self.assertRaisesRegex(ValueError,"artifact verification incomplete"):
                        c.close()
                    c.verify_batch(deferred_seq,w.encrypted_dir,out)
                    with self.assertRaises(ValueError):
                        c.verify_batch(deferred_seq,w.encrypted_dir,out)
                    bad=seal(a,b.public_key(),c.h("chat","runner","close-ack"),canon({"response_sha256":digest(c.previous),"verified_artifacts":{}}))
                    with self.assertRaisesRegex(ValueError,"acknowledgement mismatch"):
                        w.respond(bad)
                    self.assertFalse(w.closed)
                    q=c.close();r=w.respond(q)
                    self.assertEqual(canon(r),canon(w.respond(c.retry())))
                    self.assertTrue(c.accept(r));self.assertTrue(c.closed and w.closed)
                self.assertEqual(capture.getvalue(),"")
                self.assertEqual(build_count[0],2)
                self.assertEqual(w.executions,len(PLAN))
                self.assertEqual(page.read_text(),"<div>"+NEW+"</div>")
                self.assertEqual((out/"batch-9"/"Echo2-debug.apk").read_bytes(),apk.read_bytes())
                self.assertEqual(len(list((out/"batch-8").glob("screen-*.png"))),1)
                self.assertEqual(next((out/"batch-8").glob("screen-*.png")).read_bytes(),b"mock screenshot")
                with zipfile.ZipFile(out/"batch-9"/"Echo2.zip") as z:
                    self.assertIsNone(z.testzip())
                    self.assertEqual(z.read("Echo2/"+SOURCE),page.read_bytes())
                self.assertEqual(len(list(w.encrypted_dir.iterdir())),3)
                self.assertTrue(all(x.suffix==".enc" for x in w.encrypted_dir.iterdir()))
            finally:os.chdir(oldcwd)
class DeadlineTests(unittest.TestCase):
    def test_normal_exit(self):
        self.assertEqual(run_bounded([sys.executable,"-c","pass"],10),0)
    def test_failed_exit(self):
        self.assertEqual(run_bounded([sys.executable,"-c","raise SystemExit(7)"],10),7)
    def test_group_deadline(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            marker=root/"ready"; late=root/"late"
            child="import signal,time,pathlib,sys; signal.signal(signal.SIGTERM,signal.SIG_IGN); pathlib.Path(sys.argv[1]).touch(); time.sleep(2); pathlib.Path(sys.argv[2]).touch()"
            parent="import subprocess,sys,time,signal; signal.signal(signal.SIGTERM,signal.SIG_IGN); subprocess.Popen([sys.executable,'-S','-c',sys.argv[1],sys.argv[2],sys.argv[3]]); time.sleep(20)"
            start=time.monotonic()
            with self.assertRaisesRegex(TimeoutError,"agent process deadline"):
                run_bounded([sys.executable,"-S","-c",parent,child,str(marker),str(late)],0.8,0.2)
            self.assertTrue(marker.exists(),"child did not start")
            self.assertLess(time.monotonic()-start,2)
            time.sleep(2)
            self.assertFalse(late.exists(),"descendant survived deadline")
if __name__=="__main__":unittest.main(verbosity=2)

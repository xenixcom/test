import unittest, copy, io
from contextlib import redirect_stdout
from echo_multi_client import keygen, canon, seal
from echo2_encrypted_adapter import Controller, Worker, PLAN, SOURCE, OLD, NEW, digest

class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ck,cls.wk=keygen(),keygen()
    def setUp(self):
        self.calls=[]
        self.source=OLD
        self.c=Controller(self.id(),self.ck,self.wk.public_key())
        self.w=Worker(self.id(),self.wk,self.ck.public_key(),execute=self.execute)
    def execute(self,cmd):
        self.calls.append(cmd["op"])
        print("synthetic captured log")
        op=cmd["op"]
        r={"op":op,"ok":True,"boot_id":"fixture"}
        if op=="read":r.update(content=self.source,sha256=digest(self.source.encode()))
        if op=="patch":
            assert cmd["sha256"]==digest(self.source.encode())
            self.source=self.source.replace(cmd["old"],cmd["new"])
        if op=="build":r["stages"]=[{"name":"gradle","log_tail":"x"*48000}]
        if op=="http":r["revision"]=self.source
        return r
    def command(self):
        op=PLAN[self.c.seq];q={"op":op}
        if op=="read":q["path"]=SOURCE
        if op=="patch":q.update(path=SOURCE,sha256=self.c.read_sha,old=OLD,new=NEW)
        if op=="http":q["revision"]=NEW
        return q
    def step(self):
        q=self.c.request(self.command());r=self.w.respond(q)
        return q,r,self.c.accept(r)
    def test_full_plan_retry_and_large_result(self):
        capture=io.StringIO()
        with redirect_stdout(capture):
            for i in range(len(PLAN)):
                q=self.c.request(self.command());r=self.w.respond(q)
                self.assertEqual(canon(self.w.respond(self.c.retry())),canon(r))
                result=self.c.accept(r)
                self.assertTrue(result["ok"])
                if PLAN[i]=="build":self.assertEqual(len(result["stages"][0]["log_tail"]),48000)
        self.assertEqual(capture.getvalue(),"")
        self.assertEqual(self.calls,list(PLAN))
        self.assertEqual(self.w.executions,len(PLAN))
        self.assertTrue(self.c.closed and self.w.closed)
        self.assertEqual(self.source,NEW)
    def test_unsupported_operation(self):
        with self.assertRaises(ValueError):self.c.request({"op":"export"})
        self.assertEqual(self.w.executions,0)
    def test_bad_prior(self):
        q=self.c.request(self.command())
        bad=seal(self.ck,self.wk.public_key(),q["header"],canon({"cmd":{"op":"status"},"prior":"bad"}))
        with self.assertRaises(ValueError):self.w.respond(bad)
        self.assertEqual(self.w.executions,0)
    def test_reject_changed_request_after_execution(self):
        q,r,_=self.step()
        other=seal(self.ck,self.wk.public_key(),q["header"],canon({"cmd":{"op":"status"},"prior":None}))
        with self.assertRaises(ValueError):self.w.respond(other)
        self.assertEqual(self.w.executions,1)
    def test_failure_result_is_terminal(self):
        self.w.execute=lambda cmd:{"op":cmd["op"],"ok":False,"error":"fixture"}
        q,r,result=self.step()
        self.assertFalse(result["ok"])
        self.assertEqual(canon(self.w.respond(q)),canon(r))
        with self.assertRaises(ValueError):self.c.request(self.command())
    def test_packaging_failure_no_implicit_rerun(self):
        self.w.execute=lambda cmd:{"op":cmd["op"],"ok":True,"data":"x"*140000}
        q=self.c.request(self.command())
        with self.assertRaises(RuntimeError):self.w.respond(q)
        with self.assertRaises(ValueError):self.w.respond(q)
        self.assertEqual(self.w.executions,1)
    def test_invalid_read_hash(self):
        for _ in range(3):self.step()
        self.w.execute=lambda cmd:{"op":"read","ok":True,"content":"abc","sha256":"0"*64}
        q=self.c.request(self.command())
        with self.assertRaises(RuntimeError):self.w.respond(q)
        self.assertTrue(self.w.poisoned)
    def test_result_binding(self):
        q=self.c.request(self.command())
        fake=seal(self.wk,self.ck.public_key(),self.c.h("runner","chat","agent-result"),canon({"request_sha256":"bad","result":{"op":"status","ok":True}}))
        with self.assertRaises(ValueError):self.c.accept(fake)
        self.assertEqual(self.c.seq,0)
    def test_wrong_patch(self):
        for _ in range(4):self.step()
        q=self.command();q["new"]="other"
        with self.assertRaises(ValueError):self.c.request(q)
        self.assertEqual(self.w.executions,4)

if __name__=="__main__":unittest.main(verbosity=2)

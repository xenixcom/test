"""Public fixture integration guards; single controller, in-memory state."""
import copy, json, os, shutil, signal, subprocess, tempfile, time
from pathlib import Path
from echo_multi_client import canon, seal
from echo2_integrated_adapter import (
    IntegratedController, IntegratedWorker, PLAN, MAX_REQUEST, bounded,
    decode, digest, artifact_entries, verify_artifacts,
)

class VerifiedController(IntegratedController):
    def __init__(self,*args,**kw):
        super().__init__(*args,**kw)
        self.required={}
        self.verified={}
    def accept(self,msg):
        seq=self.seq
        result=super().accept(msg)
        if result is not None and not self.closed and result.get("ok") and PLAN[seq] in ("screenshot","export"):
            self.required[seq]=copy.deepcopy(result)
        return result
    def verify_batch(self,seq,encrypted_dir,output_root):
        self.alive()
        if seq not in self.required or seq in self.verified:
            raise ValueError("no unverified artifact batch")
        root=Path(output_root).resolve()
        if not root.is_dir(): raise ValueError("output root missing")
        dest=root/f"batch-{seq}"
        if dest.exists(): raise FileExistsError(dest)
        stage=Path(tempfile.mkdtemp(prefix=".echo-stage-",dir=root))
        try:
            result=self.required[seq]
            verify_artifacts(result,encrypted_dir,stage,self.key,self.peer,self.session,seq)
            expected=artifact_entries(result)
            if set(p.name for p in stage.iterdir())!=set(expected):
                raise ValueError("unexpected restored file")
            self.alive()
            # Single-writer output root; publish complete batch only.
            if dest.exists(): raise FileExistsError(dest)
            stage.rename(dest)
            self.verified[seq]=digest(canon(result["encrypted_files"]))
            return dest
        finally:
            if stage.exists():shutil.rmtree(stage)
    def close(self):
        self.alive()
        if self.seq!=len(PLAN) or self.failed or self.closed or self.pending is not None:
            raise ValueError("not ready to close")
        expected={i for i,op in enumerate(PLAN) if op in ("screenshot","export")}
        if set(self.required)!=expected or set(self.verified)!=expected:
            raise ValueError("artifact verification incomplete")
        manifest={str(i):self.verified[i] for i in sorted(self.verified)}
        self.pending=bounded(seal(self.key,self.peer,self.h("chat","runner","close-ack"),
            canon({"response_sha256":digest(self.previous),"verified_artifacts":manifest})))
        self.closing=True;self.retries=0
        return json.loads(self.pending)

class VerifiedWorker(IntegratedWorker):
    def __init__(self,*args,**kw):
        super().__init__(*args,**kw)
        self.artifact_manifest={}
    def execute_and_encrypt(self,cmd):
        result=super().execute_and_encrypt(cmd)
        if result.get("ok") and cmd["op"] in ("screenshot","export"):
            self.artifact_manifest[str(self.seq)]=digest(canon(result["encrypted_files"]))
        return result
    def respond(self,msg):
        self.alive()
        raw=bounded(msg)
        if raw==self.last_request and self.previous is not None:
            return json.loads(self.previous)
        if self.seq==len(PLAN) and not self.closed and not self.failed and not self.poisoned:
            obj=decode(self.key,self.peer,self.h("chat","runner","close-ack"),msg,MAX_REQUEST)
            expected={"response_sha256":digest(self.previous),"verified_artifacts":self.artifact_manifest}
            if obj!=expected: raise ValueError("close artifact acknowledgement mismatch")
            out=bounded(seal(self.key,self.peer,self.h("runner","chat","close-receipt"),
                             canon({"ack_sha256":digest(raw)})))
            self.previous,self.last_request=out,raw
            self.closed=True
            return json.loads(out)
        return super().respond(msg)

def run_bounded(argv,ttl,grace=0.5):
    """POSIX process group watchdog. Output discarded, no shell."""
    if os.name!="posix":raise NotImplementedError("POSIX only")
    if ttl<=0 or grace<0:raise ValueError("invalid timeout")
    start=time.monotonic()
    p=subprocess.Popen(argv,start_new_session=True,stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def sig(s):
        try:os.killpg(p.pid,s)
        except ProcessLookupError:pass
    try:
        code=p.wait(timeout=max(0,ttl-(time.monotonic()-start)))
        return code
    except subprocess.TimeoutExpired:
        sig(signal.SIGTERM)
        try:p.wait(timeout=grace)
        except subprocess.TimeoutExpired:pass
        raise TimeoutError("agent process deadline") from None
    finally:
        # Also kill surviving same-group descendants if leader exited.
        sig(signal.SIGKILL)
        p.wait()

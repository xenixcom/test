import array, hashlib, json, math, pathlib, re, subprocess as sp, sys, time, wave
out=pathlib.Path("audio-evidence/lifecycle");out.mkdir(parents=True,exist_ok=True)
app="io.ionic.echo"
expected_bytes=576000
sequence=[0,733,1237,0,1237,733,0,733,1237,0]
def run(*args,timeout=20):
    return sp.run(args,check=True,capture_output=True,timeout=timeout)
def shell(command,timeout=20):
    return run("adb","shell",command,timeout=timeout).stdout.decode().strip()
def sha(data):return hashlib.sha256(data).hexdigest()
def save(name,obj):
    (out/name).write_text(json.dumps(obj,indent=2))
def wait_json(name,seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        r=sp.run(["adb","shell","run-as",app,"cat","files/"+name],capture_output=True,timeout=8)
        if r.returncode==0 and r.stdout.strip():
            return json.loads(r.stdout)
        e=sp.run(["adb","shell","run-as",app,"cat","files/v20-error.json"],capture_output=True,timeout=8)
        if e.returncode==0 and e.stdout.strip():raise RuntimeError(e.stdout.decode())
        time.sleep(.3)
    raise TimeoutError(name)
def metrics(raw,hz):
    if len(raw)!=expected_bytes:raise ValueError("PCM length "+str(len(raw)))
    a=array.array("h");a.frombytes(raw)
    if sys.byteorder!="little":a.byteswap()
    x=a[48000:240000]
    amps={}
    for f in [220,440,733,1237]:
        vals=[]
        for i in range(0,len(x),48000):
            block=x[i:i+48000]
            c=sum(v*math.cos(2*math.pi*f*j/48000) for j,v in enumerate(block))
            s=sum(v*math.sin(2*math.pi*f*j/48000) for j,v in enumerate(block))
            vals.append(2*math.hypot(c,s)/len(block))
        amps[str(f)]=round(sum(vals)/len(vals),2)
    return dict(frequency=hz,samples=len(a),rms=round(math.sqrt(sum(v*v for v in x)/len(x)),2),amplitude=amps,peak=max(map(abs,a)),clipped=sum(v in (-32768,32767) for v in a))
def content_ok(m,hz):
    if hz==0:return m["rms"]<100 and max(m["amplitude"].values())<100
    target=m["amplitude"][str(hz)]
    return target>100 and target>5*max([1]+[v for k,v in m["amplitude"].items() if k!=str(hz)])
def tone(hz):
    p=out/f"tone-{hz}.wav"
    if not p.exists():
        a=array.array("h",(int(10000*math.sin(2*math.pi*hz*i/48000)) if hz else 0 for i in range(48000*24)))
        if sys.byteorder!="little":a.byteswap()
        with wave.open(str(p),"wb") as w:w.setparams((1,2,48000,0,"NONE","not compressed"));w.writeframes(a.tobytes())
    return p
def boot():return shell("cat /proc/sys/kernel/random/boot_id")
def pid():return shell("pidof "+app)
def transfer(id,expected_boot):
    rows=[]
    for i in range(1,5):
        try:
            path="files/"+id+".raw"
            def meta():
                return (int(shell(f"run-as {app} stat -c %s {path}")),shell(f"run-as {app} sha256sum {path}").split()[0])
            b=boot();before=meta()
            r=sp.run(["adb","exec-out","run-as",app,"cat",path],capture_output=True,timeout=20)
            raw=r.stdout;after=meta();a=boot()
            row=dict(attempt=i,guest_before=before,guest_after=after,host_bytes=len(raw),host_sha256=sha(raw),exit=r.returncode,boot_before=b,boot_after=a)
            row["verified"]=b==a==expected_boot and r.returncode==0 and before==after==(len(raw),sha(raw))
            (out/f"{id}-attempt-{i}.raw").write_bytes(raw)
            rows.append(row);save(id+"-transfer.json",rows)
            if b!=expected_boot or a!=expected_boot:raise RuntimeError("boot identity changed")
            if row["verified"]:return raw,row
        except (sp.SubprocessError,OSError,ValueError) as e:
            rows.append(dict(attempt=i,error=str(e)));save(id+"-transfer.json",rows)
        time.sleep(1)
    raise RuntimeError("transfer unverified "+id)
def stop(p):
    if p.poll() is None:p.terminate()
    try:p.wait(timeout=5)
    except sp.TimeoutExpired:p.kill();p.wait()
apk="source/Echo/android/app/build/outputs/apk/debug/app-lifecycle.apk"
run("adb","install","-r",apk,timeout=120)
shell("pm grant "+app+" android.permission.RECORD_AUDIO")
run("adb","emu","avd","hostmicon")
run("pactl","set-source-mute","echo_in.monitor","0")
run("pactl","set-source-volume","echo_in.monitor","100%")
shell("am force-stop "+app)
# Only the disposable synthetic app's V20 evidence files are removed.
shell(f"run-as {app} sh -c 'rm -f files/cycle-* files/v20-*.json'")
b=boot();assert b
launch=shell("am start -W -n "+app+"/.MainActivity",60)
assert "Status: ok" in launch,launch
ready=wait_json("v20-ready.json",30);assert ready["id"]=="ready"
expected_pid=str(ready["pid"]);instance=ready["instance"]
assert pid()==expected_pid
save("identity.json",dict(boot_id=b,ready=ready,launch=launch,sequence=sequence))
print("V20_READY",json.dumps(ready),b,flush=True)
report=[]
for index,hz in enumerate(sequence,1):
    id=f"cycle-{index:02d}"
    assert boot()==b and pid()==expected_pid
    wav=tone(hz)
    player=sp.Popen(["paplay","--device=echo_in",str(wav)])
    try:
        time.sleep(1)
        with (out/f"{id}-host.raw").open("wb") as fp:
            recorder=sp.Popen(["parec","--device=echo_in.monitor","--raw","--format=s16le","--rate=48000","--channels=1"],stdout=fp)
            try:time.sleep(7)
            finally:stop(recorder)
        host=metrics((out/f"{id}-host.raw").read_bytes()[:expected_bytes],hz)
        assert content_ok(host,hz),("host control",host)
        stop(player)
        player=sp.Popen(["paplay","--device=echo_in",str(wav)])
        time.sleep(1)
        requested=time.monotonic_ns()
        shell(f"run-as {app} touch files/{id}.start")
        recording=wait_json(id+".recording.json",20)
        done=wait_json(id+".done.json",35)
        observed=time.monotonic_ns()
        for marker in [recording,done]:
            assert marker["id"]==id and str(marker["pid"])==expected_pid and marker["instance"]==instance
        assert recording["start_ns"]==done["start_ns"]
        assert done["samples"]==288000 and done["released"] is True and done["rate"]==48000
        raw,integrity=transfer(id,b)
        (out/f"{id}-guest.raw").write_bytes(raw)
        guest=metrics(raw,hz)
        duration=done["duration_ns"]/1e9
        ok=content_ok(guest,hz) and 5<=duration<=10 and guest["clipped"]==0 and boot()==b and pid()==expected_pid
        row=dict(id=id,frequency=hz,host=host,guest=guest,recording=recording,done=done,transfer=integrity,duration_s=duration,host_observed_s=(observed-requested)/1e9,pass_case=ok)
        report.append(row);save("lifecycle-report.json",report)
        print("V20_CASE",json.dumps(row),flush=True)
    finally:stop(player)
finished=wait_json("v20-finished.json",15)
assert finished["id"]=="finished" and str(finished["pid"])==expected_pid and finished["instance"]==instance and boot()==b and pid()==expected_pid
verdict=dict(cases=len(report),passed=sum(r["pass_case"] for r in report),same_boot=True,same_pid=True,same_activity_instance=True,pass_all=len(report)==10 and all(r["pass_case"] for r in report))
save("verdict.json",verdict)
print("V20_VERDICT",json.dumps(verdict),flush=True)
if not verdict["pass_all"]:sys.exit(1)

import array, hashlib, json, math, pathlib, re, subprocess as sp, sys, time, wave
out=pathlib.Path("audio-evidence/warmup");out.mkdir(parents=True,exist_ok=True)
app="io.ionic.echo"
formats=[(16000,1),(44100,1),(44100,2),(48000,1),(48000,2)]
sequence=[(r,c,mode,warm) for warm in (0,250) for r,c in formats for mode in ("silence","normal","swap")]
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
        e=sp.run(["adb","shell","run-as",app,"cat","files/v22-error.json"],capture_output=True,timeout=8)
        if e.returncode==0 and e.stdout.strip():raise RuntimeError(e.stdout.decode())
        time.sleep(.3)
    raise TimeoutError(name)
# Host stays 44100/2. Stereo stimulus uses independent tones, with a swapped repeat.
def tone(mode,channels):
    p=out/f"tone-{channels}-{mode}.wav"
    if not p.exists():
        pair=(0,0) if mode=="silence" else ((733,733) if mode=="normal" else (1237,1237)) if channels==1 else ((733,1237) if mode=="normal" else (1237,733))
        a=array.array("h",(int(10000*math.sin(2*math.pi*hz*i/44100)) if hz else 0 for i in range(44100*24) for hz in pair))
        if sys.byteorder!="little":a.byteswap()
        with wave.open(str(p),"wb") as w:w.setparams((2,2,44100,0,"NONE","not compressed"));w.writeframes(a.tobytes())
    return p
def metrics(raw,rate,channels):
    if len(raw)!=rate*channels*6*2:raise ValueError("PCM length "+str(len(raw)))
    a=array.array("h");a.frombytes(raw)
    if sys.byteorder!="little":a.byteswap()
    result=[]
    for ch in range(channels):
        full=a[ch::channels];x=full[rate:5*rate]
        amps={}
        for hz in (220,440,733,1237):
            vals=[]
            for i in range(0,len(x),rate):
                block=x[i:i+rate]
                c=sum(v*math.cos(2*math.pi*hz*j/rate) for j,v in enumerate(block))
                s=sum(v*math.sin(2*math.pi*hz*j/rate) for j,v in enumerate(block))
                vals.append(2*math.hypot(c,s)/len(block))
            amps[str(hz)]=round(sum(vals)/len(vals),2)
        windows=[]
        step=rate//100
        for i in range(0,len(full),step):
            z=full[i:i+step];windows.append(dict(t_ms=round(i*1000/rate,3),peak=max(map(abs,z)),rms=round(math.sqrt(sum(v*v for v in z)/len(z)),2)))
        active=[w for w in windows if w["rms"]>=100]
        result.append(dict(channel=ch,frames=len(full),rms=round(math.sqrt(sum(v*v for v in x)/len(x)),2),amplitude=amps,peak=max(map(abs,full)),clipped=sum(v in (-32768,32767) for v in full),active_first_ms=active[0]["t_ms"] if active else None,active_last_ms=active[-1]["t_ms"] if active else None,windows=windows))
    return result
def expected(mode,channels):
    if mode=="silence":return [0]*channels
    if channels==1:return [733 if mode=="normal" else 1237]
    return [733,1237] if mode=="normal" else [1237,733]
def content_ok(rows,targets):
    return all((m["rms"]<100 and max(m["amplitude"].values())<100) if hz==0 else (m["amplitude"][str(hz)]>100 and m["amplitude"][str(hz)]>5*max([1]+[v for k,v in m["amplitude"].items() if k!=str(hz)])) for m,hz in zip(rows,targets)) and len(rows)==len(targets)
def summary(rows):return [{k:v for k,v in m.items() if k!="windows"} for m in rows]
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
shell(f"run-as {app} sh -c 'rm -f files/cycle-* files/v22-*.json'")
b=boot();assert b
launch=shell("am start -W -n "+app+"/.MainActivity",60)
assert "Status: ok" in launch,launch
ready=wait_json("v22-ready.json",30);assert ready["id"]=="ready"
expected_pid=str(ready["pid"]);instance=ready["instance"]
assert pid()==expected_pid
save("identity.json",dict(boot_id=b,ready=ready,launch=launch,sequence=sequence))
print("V22_READY",json.dumps(ready),b,flush=True)
report=[]
for index,(rate,channels,mode,warm) in enumerate(sequence,1):
    id=f"cycle-{index:02d}"
    assert boot()==b and pid()==expected_pid
    wav=tone(mode,channels)
    player=sp.Popen(["paplay","--device=echo_in",str(wav)])
    try:
        time.sleep(1)
        with (out/f"{id}-host.raw").open("wb") as fp:
            recorder=sp.Popen(["parec","--device=echo_in.monitor","--raw","--format=s16le","--rate=44100","--channels=2"],stdout=fp)
            try:time.sleep(7)
            finally:stop(recorder)
        host=metrics((out/f"{id}-host.raw").read_bytes()[:44100*2*6*2],44100,2)
        targets=expected(mode,channels)
        host_targets=targets if channels==2 else targets*2
        assert content_ok(host,host_targets),("host control",summary(host))
        stop(player)
        player=sp.Popen(["paplay","--device=echo_in",str(wav)])
        time.sleep(1)
        shell(f"run-as {app} touch files/{id}.start")
        done=wait_json(id+".done.json",35)
        assert done["id"]==id and str(done["pid"])==expected_pid and done["instance"]==instance
        row=dict(id=id,rate=rate,channels=channels,mode=mode,warm_ms=warm,host=summary(host),done=done,pass_case=False)
        if "error" in done:
            row["classification"]="guest_capture_error"
        else:
            recording=wait_json(id+".recording.json",5)
            assert recording["id"]==id and str(recording["pid"])==expected_pid and recording["instance"]==instance
            assert recording["start_ns"]==done["start_ns"]
            assert done["samples"]==rate*channels*6 and done["frames"]==rate*6 and done["released"] is True
            assert done["rate"]==rate and done["channels"]==channels and done["encoding"]==2
            raw,integrity=transfer(id,b)
            (out/f"{id}-guest.raw").write_bytes(raw)
            guest=metrics(raw,rate,channels)
            duration=done["duration_ns"]/1e9
            assert done["warm_ms"]==warm and done["warm_samples"]==rate*warm//1000*channels
            warm_evidence=None
            if warm:
                warm_raw,warm_transfer=transfer(id+"-warm",b)
                assert len(warm_raw)==rate*warm//1000*channels*2
                (out/f"{id}-warm.raw").write_bytes(warm_raw)
                w=array.array("h");w.frombytes(warm_raw)
                if sys.byteorder!="little":w.byteswap()
                warm_evidence=[]
                for ch in range(channels):
                    vals=w[ch::channels]
                    windows=[]
                    for i in range(0,len(vals),rate//100):
                        z=vals[i:i+rate//100]
                        windows.append(dict(t_ms=round(i*1000/rate,3),peak=max(map(abs,z)),rms=round(math.sqrt(sum(v*v for v in z)/len(z)),2)))
                    warm_evidence.append(dict(channel=ch,peak=max(map(abs,vals)),clipped=sum(v in (-32768,32767) for v in vals),windows=windows))
                row["warm_transfer"]=warm_transfer
                row["warm_evidence"]=summary(warm_evidence)
            # The complete delivered six seconds must meet quality criteria.
            # Silence: every 10ms window RMS <100, peak <1000.
            # Tone: steady-state identity plus no 10ms dropout or peak >12000.
            # Thresholds are engineering gates, not claimed product requirements.
            quality=all(all(w["rms"]<100 and w["peak"]<1000 for w in m["windows"]) if mode=="silence" else all(w["rms"]>=100 and w["peak"]<=12000 for w in m["windows"]) for m in guest)
            content=content_ok(guest,targets) and 5<=duration<=10 and all(m["clipped"]==0 for m in guest)
            ok=content and quality
            row.update(guest=summary(guest),transfer=integrity,duration_s=duration,content_pass=content,quality_pass=quality,pass_case=ok,classification="pass" if ok else "content_or_quality_failure")
            save(id+"-windows.json",dict(host=host,guest=guest,warm=warm_evidence))
        assert boot()==b and pid()==expected_pid
        report.append(row);save("format-report.json",report)
        print("V22_CASE",json.dumps(row),flush=True)
    finally:stop(player)
finished=wait_json("v22-finished.json",15)
assert finished["id"]=="finished" and str(finished["pid"])==expected_pid and finished["instance"]==instance and boot()==b and pid()==expected_pid
groups=[dict(rate=r,channels=c,warm_ms=w,passed=sum(x["pass_case"] for x in report if (x["rate"],x["channels"],x["warm_ms"])==(r,c,w)),cases=sum(1 for x in report if (x["rate"],x["channels"],x["warm_ms"])==(r,c,w))) for w in (0,250) for r,c in formats]
warm_pass=len(report)==30 and all(r["pass_case"] for r in report if r["warm_ms"]==250)
verdict=dict(cases=len(report),passed=sum(r["pass_case"] for r in report),formats=groups,same_boot=True,same_pid=True,same_activity_instance=True,baseline_passed=sum(r["pass_case"] for r in report if r["warm_ms"]==0),warm_passed=sum(r["pass_case"] for r in report if r["warm_ms"]==250),pass_all=warm_pass)
save("verdict.json",verdict)
print("V22_VERDICT",json.dumps(verdict),flush=True)
if not verdict["pass_all"]:sys.exit(1)

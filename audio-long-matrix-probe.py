import array, hashlib, json, math, pathlib, re, subprocess as sp, sys, time, wave
out=pathlib.Path("audio-evidence/long");out.mkdir(parents=True,exist_ok=True)
app="io.ionic.echo"
formats=[(16000,1),(44100,1),(44100,2),(48000,1),(48000,2)]
sequence=[(r,c,mode,warm) for rep in range(2) for r,c in formats for mode in ("silence","normal","swap") for warm in ((250,500) if rep==0 else (500,250))]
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
def zero_runs(raw,rate,channels):
    if len(raw)%(channels*2):raise ValueError("unaligned PCM")
    a=array.array("h");a.frombytes(raw)
    if sys.byteorder!="little":a.byteswap()
    def runs(values):
        start=None; result=[]; longest=0; n=0
        for i,zero in enumerate(values):
            n=i+1
            if zero and start is None:start=i
            if not zero and start is not None:
                length=i-start;longest=max(longest,length)
                if length*1000>=rate:result.append(dict(start_frame=start,end_frame=i,frames=length,start_ms=start*1000/rate,duration_ms=length*1000/rate))
                start=None
        if start is not None:
            length=n-start;longest=max(longest,length)
            if length*1000>=rate:result.append(dict(start_frame=start,end_frame=n,frames=length,start_ms=start*1000/rate,duration_ms=length*1000/rate))
        return dict(longest_frames=longest,longest_ms=longest*1000/rate,runs_ge_1ms=result)
    per_channel=[runs(v==0 for v in a[ch::channels]) for ch in range(channels)]
    all_channels=runs(all(a[i+j]==0 for j in range(channels)) for i in range(0,len(a),channels))
    return dict(per_channel=per_channel,all_channels=all_channels)
def zero_gate(z,rate):
    # >=1ms exact zeros on any tone channel is an engineering failure.
    # Natural zero crossings of the fixed synthetic tones are much shorter.
    return all(x["longest_frames"]*1000<rate for x in z["per_channel"])
def self_test():
    def pcm(frames):return b"".join(int(v).to_bytes(2,"little",signed=True) for frame in frames for v in frame)
    z=zero_runs(pcm([(1,1)]*10+[(0,1)]*48+[(1,1)]*10),48000,2)
    assert z["per_channel"][0]["longest_frames"]==48 and z["all_channels"]["longest_frames"]==0 and not zero_gate(z,48000)
    z=zero_runs(pcm([(0,0)]*47+[(1,1)]+[(0,0)]*48),48000,2)
    assert z["all_channels"]["longest_frames"]==48 and z["all_channels"]["runs_ge_1ms"][0]["start_frame"]==48 and not zero_gate(z,48000)
    assert zero_gate(zero_runs(pcm([(0,)]*47+[(1,)]),48000,1),48000)
    assert zero_runs(b"",48000,1)["all_channels"]["longest_frames"]==0
    print("ZERO_RUN_SELF_TEST_PASS",flush=True)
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
            r=sp.run(["adb","exec-out","run-as",app,"cat",path],capture_output=True,timeout=180)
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

# Each second has a deterministic amplitude label on both independent carriers.
# Labels provide coarse continuity evidence, not sample-exact drop/dup proof.
RATE=44100
def label(i):return 4000+2000*((i*73 ^ (i>>2)*29 ^ (i>>5))%4)
def stimulus(seconds,channels):
    p=out/f"reference-{channels}ch.wav"
    with wave.open(str(p),"wb") as w:
        w.setparams((2,2,RATE,0,"NONE","not compressed"))
        for i in range(seconds):
            a=array.array("h",(int(label(i)*math.sin(2*math.pi*hz*j/RATE)) for j in range(RATE) for hz in ((733,733) if channels==1 else (733,1237))))
            if sys.byteorder!="little":a.byteswap()
            w.writeframes(a.tobytes())
    return p
def long_metrics(raw,rate,channels):
    import numpy as np
    a=np.frombuffer(raw,dtype="<i2").reshape(-1,channels)
    frames=len(a)
    assert frames>rate
    report=[]
    for ch,hz in enumerate((733,) if channels==1 else (733,1237)):
        x=a[:,ch].astype(np.int32)
        edges=np.flatnonzero(np.diff(np.r_[False,x==0,False]))
        lengths=edges[1::2]-edges[::2]
        maxzero=int(lengths.max(initial=0))
        step=rate//100
        windows=[x[i:i+step] for i in range(0,frames,step)]
        rms=np.array([np.sqrt(np.mean(z.astype(np.float64)**2)) for z in windows])
        peak=int(np.max(np.abs(x)))
        # Project each full one-second interval, require intended carrier dominance.
        t=np.arange(rate)/rate
        basis=[np.exp(-2j*np.pi*h*t) for h in (220,440,733,1237)]
        blocks=x[:frames//rate*rate].reshape(-1,rate)
        amps=np.abs(blocks@np.stack(basis).T)*2/rate
        k=(220,440,733,1237).index(hz)
        other=np.delete(amps,k,axis=1).max(axis=1)
        content=bool(np.all((amps[:,k]>100)&(amps[:,k]>5*np.maximum(1,other))))
        report.append(dict(channel=ch,peak=peak,clipped=int(np.count_nonzero((x==-32768)|(x==32767))),max_zero_frames=maxzero,zero_runs=[dict(start_frame=int(i),frames=int(n)) for i,n in zip(edges[::2],lengths) if n*1000>=rate],min_window_rms=float(rms.min()),max_window_rms=float(rms.max()),content_pass=content,pass_channel=bool(content and peak<=12000 and maxzero*1000<rate and rms.min()>=100 and not np.any((x==-32768)|(x==32767))),rms_10ms=rms.tolist()))
    return dict(frames=frames,channels=report,pass_quality=all(r["pass_channel"] for r in report))
def align_labels(host,guest,rate,channels):
    # Compare 100ms RMS envelope against concurrently captured host.
    # Offset search and drift diagnostics are coarse, not absolute latency.
    import numpy as np
    def envelope(raw,r,c):
        a=np.frombuffer(raw,dtype="<i2").reshape(-1,c).astype(np.float64)
        step=r//10
        n=len(a)//step
        return np.sqrt(np.mean(a[:n*step].reshape(n,step,c)**2,axis=(1,2)))
    h=envelope(host,RATE,2);g=envelope(guest,rate,channels)
    if len(h)<len(g):return dict(pass_envelope=False,reason="host shorter")
    scores=[]
    for offset in range(len(h)-len(g)+1):
        x=h[offset:offset+len(g)]
        scores.append(float(np.corrcoef(x,g)[0,1]))
    best=int(np.nanargmax(scores))
    x=h[best:best+len(g)]
    # Evaluate every complete ten-second block, including final partial block >=2s.
    segments=[]
    for i in range(0,len(g),100):
        if len(g[i:i+100])>=20:
            e=float(np.mean(np.abs(x[i:i+100]-g[i:i+100])))
            segments.append(dict(start_100ms=i,mean_absolute_rms_error=e))
    return dict(offset_100ms=best,correlation=scores[best],segments=segments,pass_envelope=bool(scores[best]>=.90 and all(x["mean_absolute_rms_error"]<=1200 for x in segments)))
def main():
    self_test()
    if "--self-test" in sys.argv:return
    run("adb","install","-r","source/Echo/android/app/build/outputs/apk/debug/app-lifecycle.apk",timeout=120)
    shell("pm grant "+app+" android.permission.RECORD_AUDIO")
    run("adb","emu","avd","hostmicon")
    run("pactl","set-source-mute","echo_in.monitor","0")
    run("pactl","set-source-volume","echo_in.monitor","100%")
    shell("am force-stop "+app)
    shell(f"run-as {app} sh -c 'rm -f files/cycle-* files/v22-*.json'")
    b=boot()
    assert "Status: ok" in shell("am start -W -n "+app+"/.MainActivity",60)
    ready=wait_json("v22-ready.json",30)
    expected_pid=str(ready["pid"]);instance=ready["instance"]
    def identity(row):return str(row["pid"])==expected_pid and row["instance"]==instance
    wavs={c:stimulus(325,c) for c in (1,2)}
    report=[]
    cases=[(r,c,s) for r,c in ((16000,1),(44100,1),(48000,1),(48000,2)) for s in (60,300,6)]
    for index,(rate,channels,seconds) in enumerate(cases,1):
        wav=wavs[channels]
        id=f"cycle-{index:02d}"
        assert boot()==b and pid()==expected_pid
        player=sp.Popen(["paplay","--device=echo_in",str(wav)])
        try:
            time.sleep(1)
            with (out/(id+"-host.raw")).open("wb") as fp:
                recorder=sp.Popen(["parec","--device=echo_in.monitor","--raw","--format=s16le","--rate=44100","--channels=2"],stdout=fp)
                try:
                    time.sleep(.5)
                    shell(f"run-as {app} touch files/{id}.start")
                    r=wait_json(id+".ready.json",15)
                    assert identity(r)
                    ready_seen=time.monotonic_ns()
                    print("V24_RECORDING_READY",id,seconds,flush=True)
                    deadline=time.monotonic()+seconds
                    while time.monotonic()<deadline:
                        assert player.poll() is None and recorder.poll() is None
                        time.sleep(min(.25,max(0,deadline-time.monotonic())))
                    stop_before=time.monotonic_ns()
                    shell(f"run-as {app} touch files/{id}.stop")
                    stop_after=time.monotonic_ns()
                    done=wait_json(id+".done.json",15)
                    ack=time.monotonic_ns()
                    assert identity(done) and "error" not in done,done
                    assert done["released"] and done["external_stop"]
                    assert done["record_begin_ns"]==r["record_begin_ns"]
                    assert done["rate"]==rate and done["channels"]==channels and done["encoding"]==2
                    assert done["warm_samples"]==rate*channels//2 and done["warm_ms"]==500
                    assert player.poll() is None and recorder.poll() is None
                    time.sleep(.5)
                finally:stop(recorder)
        finally:stop(player)
        raw,integrity=transfer(id,b)
        warm,wi=transfer(id+"-warm",b)
        assert len(warm)==rate*channels and len(raw)==done["frames"]*channels*2==done["samples"]*2
        (out/(id+"-guest.raw")).write_bytes(raw)
        (out/(id+"-warm.raw")).write_bytes(warm)
        host=(out/(id+"-host.raw")).read_bytes()
        assert len(host)%4==0
        metrics=long_metrics(raw,rate,channels)
        alignment=align_labels(host,raw,rate,channels)
        elapsed=(done["stop_seen_ns"]-done["record_begin_ns"])/1e9
        frame_seconds=done["frames"]/rate
        # Experimental gates, not production timing requirements.
        timing=abs(elapsed-seconds)<=1.5 and abs(frame_seconds-elapsed)<=.25 and (ack-stop_before)/1e9<=2
        row=dict(id=id,target_seconds=seconds,done=done,host_sha256=sha(host),integrity=integrity,warm_integrity=wi,host_ready_seen_ns=ready_seen,host_stop_before_ns=stop_before,host_stop_after_ns=stop_after,host_ack_ns=ack,stop_ack_seconds=(ack-stop_before)/1e9,elapsed=elapsed,frame_seconds=frame_seconds,timing_pass=timing,alignment=alignment,metrics=metrics,pass_case=bool(timing and metrics["pass_quality"] and alignment["pass_envelope"]))
        assert boot()==b and pid()==expected_pid
        save(id+"-report.json",row)
        report.append({**row,"metrics":{**metrics,"channels":[{k:v for k,v in c.items() if k!="rms_10ms"} for c in metrics["channels"]]}})
        print("V24_CASE",json.dumps(report[-1]),flush=True)
    finished=wait_json("v22-finished.json",15)
    assert identity(finished) and boot()==b and pid()==expected_pid
    verdict=dict(cases=report,same_boot=True,same_pid=True,same_instance=True,pass_all=len(report)==len(cases) and all(r["pass_case"] for r in report))
    save("verdict.json",verdict)
    print("V24_VERDICT",json.dumps(dict(passed=sum(r["pass_case"] for r in report),cases=len(report),pass_all=verdict["pass_all"])),flush=True)
    if not verdict["pass_all"]:sys.exit(1)
if __name__=="__main__":main()

import json, subprocess as sp, time, pathlib, math, array, sys, wave, re, threading
out=pathlib.Path("audio-evidence");out.mkdir(exist_ok=True)
app="io.ionic.echo"
project=pathlib.Path("source/Echo")
def run(*a, **kw):
    print("+",*a,flush=True)
    return sp.run(a,check=True,timeout=kw.pop("timeout",60),**kw)
def adb(*a,**kw):return run("adb",*a,**kw)
def shell(*a):return adb("shell",*a,capture_output=True,text=True).stdout.strip()
def wavefile(f):
    p=out/f"tone-{f}.wav"
    data=array.array("h",(int(10000*math.sin(2*math.pi*f*i/48000)) if f else 0 for i in range(48000*18)))
    if sys.byteorder!="little": data.byteswap()
    with wave.open(str(p),"wb") as w:w.setparams((1,2,48000,0,"NONE","not compressed"));w.writeframes(data.tobytes())
    return p
def measure(raw,f):
    a=array.array("h");a.frombytes(raw)
    if sys.byteorder!="little":a.byteswap()
    if len(a)!=48000*6:raise ValueError(f"sample count {len(a)}")
    # middle 4 s, one second blocks; exact integer Hz projection tolerates phase shifts
    x=a[48000:5*48000]; rms=math.sqrt(sum(v*v for v in x)/len(x))
    def amplitude(hz):
        vals=[]
        for offset in range(0,len(x),48000):
            block=x[offset:offset+48000]
            c=sum(v*math.cos(2*math.pi*hz*i/48000) for i,v in enumerate(block))
            s=sum(v*math.sin(2*math.pi*hz*i/48000) for i,v in enumerate(block))
            vals.append(2*math.hypot(c,s)/len(block))
        return round(sum(vals)/len(vals),2)
    return {"frequency":f,"samples":len(a),"rms":round(rms,2),"amplitude":{str(h):amplitude(h) for h in [220,440,733,1237]}}

# V19 read-only sampler. The original recording and acceptance code remains unchanged.
def diag(args, timeout=8):
    t=time.time_ns(); m=time.monotonic_ns()
    try:
        r=sp.run(args,capture_output=True,text=True,timeout=timeout)
        return dict(host_epoch_ns=t,host_monotonic_ns=m,elapsed_ns=time.monotonic_ns()-m,exit=r.returncode,stdout=r.stdout,stderr=r.stderr)
    except (OSError,sp.TimeoutExpired) as e:
        return dict(host_epoch_ns=t,host_monotonic_ns=m,elapsed_ns=time.monotonic_ns()-m,exit=None,error=str(e))
def ds(s,timeout=8):return diag(["adb","shell",s],timeout)
def save(name,obj):
    (out/name).write_text(json.dumps(obj,indent=2))
# Read-only root acquisition, no remount, no vendor changes.
for attempt in range(12):
    state=diag(["adb","get-state"],5)
    if state.get("stdout","").strip()=="device":
        ident=ds("id",5)
        if "uid=0(root)" not in ident.get("stdout",""):
            print("V19_ROOT",diag(["adb","root"],10),flush=True)
            diag(["adb","wait-for-device"],10)
        time.sleep(2)
        ident=ds("id",5)
        if "uid=0(root)" in ident.get("stdout","") and ds("getprop sys.boot_completed",5).get("stdout","").strip()=="1":
            break
    time.sleep(2)
else:
    print("V19_ROOT_UNAVAILABLE: preserve baseline, diagnostics may be denied",flush=True)
inventory=ds("id; uname -a; getprop ro.build.fingerprint; getprop | grep tinyalsa; ls -ld /proc/asound; cat /proc/asound/cards; cat /proc/asound/pcm; ls -l /dev/snd")
save("live-inventory.json",inventory)
print("V19_INVENTORY",json.dumps(inventory),flush=True)
# Explicit paths derived from actual /proc/asound/pcm, not assumed card0.
pcm=ds("cat /proc/asound/pcm")
devices=[(int(c),int(d)) for c,d in re.findall(r"(?m)^(\d+)-(\d+):[^\n]*capture\s+[1-9]",pcm.get("stdout",""))]
dirs=[]
for c,d in devices:
    base=f"/proc/asound/card{c}/pcm{d}c"
    r=ds(f"ls -d {base}/sub[0-9]*")
    dirs.extend(x for x in r.get("stdout","").splitlines() if re.fullmatch(r"/proc/asound/card\d+/pcm\d+c/sub\d+",x.strip()))
dirs=sorted(set(dirs))
print("V19_CAPTURE_PATHS",json.dumps({"devices":devices,"paths":dirs}),flush=True)
# Capture all available read-only fields; preserve failures per file, no guesses.
parts=["echo GUEST_EPOCH; date +%s.%N; echo GUEST_UPTIME; cat /proc/uptime"]
for d in dirs:
    for n in ("status","hw_params","sw_params"):
        path=f"{d}/{n}"
        parts.append(f"echo 'FILE {path}'; cat {path} 2>&1; echo FILE_RC=$?")
snapshot_cmd="; ".join(parts)
save("live-before.json",{"pcm":ds(snapshot_cmd),"dmesg":ds("dmesg",15),"pulse":diag(["pactl","list","source-outputs"])})
def sample(f,stop):
    start=time.monotonic(); count=0
    with (out/f"live-{f}.jsonl").open("w") as fp:
        while not stop.is_set() and count<32 and time.monotonic()-start<20:
            row={"frequency":f,"index":count,"pcm":ds(snapshot_cmd,4)}
            if count%4==0:row["pulse"]=diag(["pactl","list","source-outputs"],4)
            fp.write(json.dumps(row)+"\n");fp.flush();count+=1
            stop.wait(.5)
    print("V19_SAMPLER_END",f,count,flush=True)

adb("install","-r",str(project/"android/app/build/outputs/apk/debug/app-debug.apk"))
adb("shell","pm","grant",app,"android.permission.RECORD_AUDIO")
# Explicitly enable host microphone after boot.
print(adb("emu","avd","hostmicon",capture_output=True,text=True).stdout,flush=True)
run("pactl","set-source-mute","echo_in.monitor","0")
run("pactl","set-source-volume","echo_in.monitor","100%")
run("pactl","list","short","sources")
report=[]
host_report=[]
for f in [0,733,1237]:
    adb("shell","am","force-stop",app)
    adb("shell","run-as",app,"rm","-f","files/probe.done","files/probe.raw")
    wav=wavefile(f)
    player=sp.Popen(["paplay","--device=echo_in",str(wav)])
    stop=None; sampler=None
    try:
        time.sleep(1)
        hp=out/f"host-{f}.raw"
        with hp.open("wb") as hf:
            recorder=sp.Popen(["parec","--device=echo_in.monitor","--raw","--format=s16le","--rate=48000","--channels=1"],stdout=hf)
            try:
                time.sleep(7)
            finally:
                recorder.terminate()
                recorder.wait(timeout=5)
        hraw=hp.read_bytes()[:576000]
        hm=measure(hraw,f)
        host_report.append(hm)
        print("HOST PCM",hm,flush=True)
        (out/"host-report.json").write_text(json.dumps(host_report,indent=2))
        if f and hm["amplitude"][str(f)]<100:raise RuntimeError("host audio source silent")
        player.terminate()
        player.wait(timeout=5)
        player=sp.Popen(["paplay","--device=echo_in",str(wav)])
        time.sleep(1)
        stop=threading.Event()
        sampler=threading.Thread(target=sample,args=(f,stop),daemon=True)
        sampler.start()
        print("V19_LAUNCH",f,time.time_ns(),flush=True)
        launch=shell("am","start","-W","-n",app+"/.MainActivity")
        print(launch,flush=True)
        if "Status: ok" not in launch:raise RuntimeError("launch not OK")
        time.sleep(2)
        run("pactl","list","short","source-outputs")
        run("pactl","list","source-outputs")
        run("pactl","list","short","sink-inputs")
        print(shell("dumpsys","audio"),flush=True)
        print(shell("dumpsys","media.audio_flinger"),flush=True)
        until=time.monotonic()+30
        while time.monotonic()<until:
            p=sp.run(["adb","shell","run-as",app,"cat","files/probe.done"],capture_output=True,text=True,timeout=10)
            if p.returncode==0:
                if p.stdout.strip()!="OK":raise RuntimeError(p.stdout)
                break
            time.sleep(1)
        else:raise RuntimeError("record timeout")
        print("V19_RECORD_DONE",f,time.time_ns(),flush=True)
        stop.set(); sampler.join(timeout=12)
        raw=adb("exec-out","run-as",app,"cat","files/probe.raw",capture_output=True).stdout
        (out/f"guest-{f}.raw").write_bytes(raw)
        report.append(measure(raw,f))
        print("PCM",report[-1],flush=True)
        (out/"report.json").write_text(json.dumps(report,indent=2))
    finally:
        if stop is not None:stop.set()
        if sampler is not None:sampler.join(timeout=12)
        player.terminate()
        try:player.wait(timeout=5)
        except sp.TimeoutExpired:player.kill()
    adb("shell","am","force-stop",app)
save("live-after.json",{"pcm":ds(snapshot_cmd),"dmesg":ds("dmesg",15),"pulse":diag(["pactl","list","source-outputs"])})
silence,a,b=report
for row,target,other in [(a,"733","1237"),(b,"1237","733")]:
    amp=row["amplitude"][target]
    assert amp>100 and amp>5*max(row["amplitude"][other],row["amplitude"]["220"],row["amplitude"]["440"],silence["amplitude"][target],1),row
print("PASS: both distinct host tones detected in guest PCM above negative controls",flush=True)

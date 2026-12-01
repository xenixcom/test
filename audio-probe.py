import json, subprocess as sp, time, pathlib, math, array, sys, wave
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
        raw=adb("exec-out","run-as",app,"cat","files/probe.raw",capture_output=True).stdout
        (out/f"guest-{f}.raw").write_bytes(raw)
        report.append(measure(raw,f))
        print("PCM",report[-1],flush=True)
        (out/"report.json").write_text(json.dumps(report,indent=2))
    finally:
        player.terminate()
        try:player.wait(timeout=5)
        except sp.TimeoutExpired:player.kill()
    adb("shell","am","force-stop",app)
silence,a,b=report
for row,target,other in [(a,"733","1237"),(b,"1237","733")]:
    amp=row["amplitude"][target]
    assert amp>100 and amp>5*max(row["amplitude"][other],row["amplitude"]["220"],row["amplitude"]["440"],silence["amplitude"][target],1),row
print("PASS: both distinct host tones detected in guest PCM above negative controls",flush=True)

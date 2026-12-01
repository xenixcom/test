import array,json,math,pathlib,subprocess as sp,time,wave,sys
out=pathlib.Path("audio-evidence");out.mkdir(exist_ok=True)
log=out/"alsa-diagnostics.txt"
def cmd(args,timeout=20):
    try:
        r=sp.run(args,capture_output=True,text=True,timeout=timeout)
        s=f"\n=== {args!r} EXIT={r.returncode} ===\n{r.stdout}{r.stderr}"
        print(s,flush=True)
        with log.open("a") as f:f.write(s)
        return r
    except (sp.TimeoutExpired,OSError) as e:
        with log.open("a") as f:f.write(str(e)+"\n")
        print(e,flush=True)
        return None
def shell(s,timeout=20):return cmd(["adb","shell",s],timeout)
def snap():
    return shell('for d in /proc/asound/card*/pcm*c/sub*; do for n in status hw_params sw_params; do f="$d/$n"; echo "$f"; cat "$f"; done; done')
def save_log(name):
    r=sp.run(["adb","logcat","-b","all","-d","-v","threadtime"],capture_output=True,timeout=30)
    (out/name).write_bytes(r.stdout+r.stderr)
    for line in r.stdout.decode(errors="replace").splitlines():
        if any(k in line.lower() for k in ["pcm_read","pcm read","xrun","virtio","echomic","tinyalsa","pcm_open","read failed"]):print(line,flush=True)
save_log("audio-record-logcat.txt")
shell("am force-stop io.ionic.echo")
cmd(["adb","root"])
cmd(["adb","wait-for-device"],60)
root=shell("id")
usage=shell("command -v tinycap; tinycap 2>&1; cat /proc/asound/cards; cat /proc/asound/pcm; ls -l /dev/snd")
shell("getprop | grep -E 'audio|tinyalsa'")
helptext=(usage.stdout+usage.stderr) if usage else ""
duration_flag="-T" if "-T" in helptext else "-t" if "-t" in helptext else None
print("DURATION_FLAG",duration_flag,flush=True)
snap()
shell("dmesg")
cmd(["adb","emu","avd","hostmicon"])
if root is None or "uid=0(root)" not in root.stdout:
    print("DIRECT_ALSA_BLOCKED: root unavailable");sys.exit(2)
# Discover capture card/device rather than assume card0/device0.
r=shell("cat /proc/asound/pcm")
import re
devices=re.findall(r"(?m)^(\d+)-(\d+):[^\n]*capture\s+[1-9]",r.stdout if r else "")
if not devices:
    print("DIRECT_ALSA_BLOCKED: no capture PCM discovered");sys.exit(2)
card,dev=map(int,devices[0])
print("CAPTURE_DEVICES",devices,"SELECTED",card,dev,flush=True)
report=[]
# Mono isolates period size; stereo 1024 is a reference. All conditions use three tones.
for channels,period in [(1,p) for p in [192,384,768,1024,2048]]+[(2,1024)]:
    for hz in [0,733,1237]:
        remote=f"/data/local/tmp/echo-alsa-{channels}-{period}-{hz}.wav"
        local=out/f"alsa-{channels}-{period}-{hz}.wav"
        shell("rm -f "+remote)
        player=sp.Popen(["paplay","--device=echo_in",str(out/f"tone-{hz}.wav")])
        try:
            time.sleep(1)
            args=["adb","shell","tinycap",remote,"-D",str(card),"-d",str(dev),"-c",str(channels),"-r","48000","-b","16","-p",str(period),"-n","4"]
            if duration_flag:args += [duration_flag,"6"]
            started=time.monotonic()
            timed_out=False
            controlled_stop=False
            p=sp.Popen(args,stdout=sp.PIPE,stderr=sp.STDOUT,text=True)
            time.sleep(1)
            state=snap()
            if not duration_flag:
                time.sleep(max(0,6-(time.monotonic()-started)))
                if p.poll() is None:
                    controlled_stop=True
                    shell("pkill -INT tinycap")
            try: msg,_=p.communicate(timeout=max(1,10-(time.monotonic()-started)))
            except sp.TimeoutExpired:
                timed_out=True
                shell("pkill -INT tinycap")
                try:msg,_=p.communicate(timeout=3)
                except sp.TimeoutExpired:p.kill();msg,_=p.communicate()
            elapsed=time.monotonic()-started
            print("TINYCAP",channels,hz,p.returncode,msg,flush=True)
            with log.open("a") as f:f.write(f"TINYCAP {channels} {hz} rc={p.returncode} {msg}\n")
            pulled=cmd(["adb","pull",remote,str(local)])
            row={"channels":channels,"period_requested":period,"period_count_requested":4,"frequency":hz,"exit":p.returncode,"timed_out":timed_out,"controlled_stop":controlled_stop,"elapsed":round(elapsed,3),"status_read_exit":state.returncode if state else None}
            if state:
                row["pcm_state"]=state.stdout
            try:
                with wave.open(str(local),"rb") as w:
                    rate=w.getframerate();ch=w.getnchannels();width=w.getsampwidth();n=w.getnframes()
                    raw=w.readframes(n)
                if width!=2 or rate!=48000 or ch!=channels:raise ValueError("unexpected WAV format")
                if len(raw)!=n*ch*width:raise ValueError("truncated WAV")
                a=array.array("h");a.frombytes(raw)
                if sys.byteorder!="little":a.byteswap()
                row.update(rate=rate,actual_channels=ch,frames=n,metrics=[])
                for c in range(ch):
                    x=a[c::ch];x=x[rate:min(len(x),5*rate)]
                    if not x:raise ValueError("empty analysis interval")
                    amps={}
                    for f in [220,440,733,1237]:
                        vals=[]
                        for i in range(0,len(x)-rate+1,rate):
                            b=x[i:i+rate];vals.append(2*math.hypot(sum(v*math.cos(2*math.pi*f*j/rate) for j,v in enumerate(b)),sum(v*math.sin(2*math.pi*f*j/rate) for j,v in enumerate(b)))/rate)
                        amps[str(f)]=round(sum(vals)/len(vals),2) if vals else None
                    row["metrics"].append({"channel":c,"rms":round(math.sqrt(sum(v*v for v in x)/len(x)),2),"amplitude":amps})
            except Exception as e:row["error"]=str(e)
            row["content_pass"]=bool(row.get("metrics")) and n>=5*48000 and all((m["rms"]<10 if hz==0 else (m["amplitude"][str(hz)] or 0)>100 and (m["amplitude"][str(hz)] or 0)>5*max([1]+[v or 0 for k,v in m["amplitude"].items() if k!=str(hz)])) for m in row["metrics"])
            row["strict_pass"]=row["content_pass"] and not timed_out and p.returncode==0 and 5*48000<=n<=7*48000
            report.append(row);print("DIRECT_ALSA",json.dumps(row),flush=True)
            (out/"alsa-report.json").write_text(json.dumps(report,indent=2))
        finally:
            if player.poll() is None:player.terminate()
            try:player.wait(timeout=5)
            except sp.TimeoutExpired:player.kill();player.wait()
        snap()
save_log("direct-alsa-logcat.txt")
shell("dmesg")
print("DIRECT_ALSA_COLLECTION_COMPLETE",flush=True)

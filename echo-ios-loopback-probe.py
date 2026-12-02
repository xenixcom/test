import array, json, math, pathlib, sys, wave
out=pathlib.Path("ios-audio-evidence");out.mkdir(exist_ok=True)
if sys.argv[1]=="generate":
    with wave.open(str(out/"reference.wav"),"wb") as w:
        w.setparams((2,2,44100,0,"NONE","not compressed"))
        for left,right in [(0,0),(733,1237),(733,1237),(0,0),(1237,733),(1237,733),(0,0)]:
            a=array.array("h",(int(10000*math.sin(2*math.pi*hz*i/44100)) if hz else 0 for i in range(44100) for hz in (left,right)))
            if sys.byteorder!="little":a.byteswap()
            w.writeframes(a.tobytes())
else:
    with wave.open(str(out/"null-input.wav"),"rb") as w:
        rate=w.getframerate();channels=w.getnchannels();width=w.getsampwidth();frames=w.getnframes()
        raw=w.readframes(frames)
    assert width==2 and channels>0 and rate>0
    a=array.array("h");a.frombytes(raw)
    if sys.byteorder!="little":a.byteswap()
    step=rate//4
    rows=[]
    for i in range(0,frames-step+1,step):
        row=[]
        for ch in range(channels):
            x=a[i*channels+ch:(i+step)*channels:channels]
            rms=math.sqrt(sum(v*v for v in x)/len(x))
            amps=[2*math.hypot(sum(v*math.cos(2*math.pi*hz*j/rate) for j,v in enumerate(x)),sum(v*math.sin(2*math.pi*hz*j/rate) for j,v in enumerate(x)))/len(x) for hz in (733,1237)]
            row.append(dict(rms=rms,amps=amps,peak=max(map(abs,x))))
        rows.append(dict(time=i/rate,channels=row))
    def tone(row,swap):
        if channels!=2:return False
        return all(c["amps"][k]>100 and c["amps"][k]>5*max(1,c["amps"][1-k]) for c,k in zip(row["channels"],(1,0) if swap else (0,1)))
    normal=[r["time"] for r in rows if tone(r,False)]
    swapped=[r["time"] for r in rows if tone(r,True)]
    silence=[r["time"] for r in rows if all(c["rms"]<100 for c in r["channels"])]
    between=[t for t in silence if normal and swapped and max(normal)<t<min(swapped)]
    verdict=dict(rate=rate,channels=channels,frames=frames,normal_windows=normal,swapped_windows=swapped,silence_between=between,pass_loopback=bool(len(normal)>=4 and len(swapped)>=4 and len(between)>=1 and max(normal)<min(swapped)),windows=rows)
    (out/"host-verdict.json").write_text(json.dumps(verdict,indent=2))
    print("IOS_HOST_VERDICT",json.dumps({k:v for k,v in verdict.items() if k!="windows"}),flush=True)
    sys.exit(0 if verdict["pass_loopback"] else 1)

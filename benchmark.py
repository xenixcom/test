import subprocess,time,json,pathlib,datetime
p=pathlib.Path("source/Echo").resolve()
results=[]
def run(name,args,cwd=None):
    start=time.monotonic()
    print("BEGIN",name,datetime.datetime.now(datetime.timezone.utc).isoformat(),flush=True)
    r=subprocess.run(args,cwd=cwd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    print(r.stdout,flush=True)
    results.append(dict(stage=name,seconds=round(time.monotonic()-start,3),exit_code=r.returncode,finished=datetime.datetime.now(datetime.timezone.utc).isoformat()))
    pathlib.Path("timing.json").write_text(json.dumps(results,indent=2))
    print("END",results[-1],flush=True)
    r.check_returncode()
run("boot-ready",["adb","shell","getprop","sys.boot_completed"])
run("ionic",["npm","run","build"],p)
run("capacitor",["npx","cap","sync","android"],p)
run("gradle",["bash","gradlew","assembleDebug"],p/"android")
run("install",["adb","install","-r",str(p/"android/app/build/outputs/apk/debug/app-debug.apk")])
run("launch",["adb","shell","am","start","-W","-n","io.ionic.echo/.MainActivity"])

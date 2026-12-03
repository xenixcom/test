"""Profile-driven executor derived from existing Echo2 operations. Dedicated authorized host only."""
import os,json,time,subprocess,hashlib,urllib.request,shutil,zipfile,re
import websocket
from pathlib import Path

def make_executor(project,evidence,profile,serial,session):
    project=Path(project).resolve(strict=True)
    evidence=Path(evidence).resolve()
    if evidence==project or evidence.is_relative_to(project) or project.is_relative_to(evidence):raise ValueError('evidence must be separate')
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',serial):raise ValueError('invalid device serial')
    profile.verify_project(project)
    evidence.mkdir(mode=0o700)
    def adb(*args):
        p=subprocess.run(['adb','-s',serial,*args],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=60)
        if p.returncode: raise RuntimeError(p.stdout)
        return p.stdout.strip()
    def identity():
        return {'run':session,'boot_id':adb('shell','cat','/proc/sys/kernel/random/boot_id'),'uptime':adb('shell','cat','/proc/uptime')}
    def source(cmd):
        p=(project/cmd['path']).resolve()
        if not p.is_relative_to(project/'src') or p.suffix not in ('.vue','.ts','.js','.css','.html','.json'): raise ValueError('source path not allowed')
        return p
    def digest(data): return hashlib.sha256(data).hexdigest()
    def execute(cmd):
        op=cmd['op']
        result=identity()
        result['op']=op
        try:
            if op=='status':
                p=subprocess.run(['adb','-s',serial,'shell','pidof',profile.app_id],capture_output=True,text=True,timeout=10)
                result['pid']=p.stdout.strip()
            elif op=='read':
                data=source(cmd).read_bytes()
                if len(data)>48000: raise ValueError('file too large')
                result.update(content=data.decode(),sha256=digest(data))
            elif op=='patch':
                p=source(cmd)
                data=p.read_bytes()
                if digest(data)!=cmd['sha256']: raise ValueError('source hash mismatch')
                old=cmd['old']; new=cmd['new']
                if not old or data.decode().count(old)!=1: raise ValueError('patch anchor must occur once')
                updated=data.decode().replace(old,new,1).encode()
                if len(updated)>48000: raise ValueError('file too large')
                p.write_bytes(updated)
                result.update(before=digest(data),after=digest(updated))
            elif op=='launch': result['output']=adb('shell','am','start','-W','-n',profile.app_id+'/'+profile.activity)
            elif op=='screenshot':
                data=subprocess.check_output(['adb','-s',serial,'exec-out','screencap','-p'],timeout=30)
                p=evidence/('screen-'+str(time.time_ns())+'.png')
                p.write_bytes(data)
                result.update(file=p.name,sha256=digest(data),bytes=len(data))
            elif op=='logcat':
                result['output']=adb('logcat','-d','-t','300')[-24000:]
            elif op=='deploy':
                apk=project/'android/app/build/outputs/apk/debug/app-debug.apk'
                result['sha256']=hashlib.sha256(apk.read_bytes()).hexdigest()
                adb('shell','am','force-stop',profile.app_id)
                result['install']=adb('install','-r',str(apk))
                adb('shell','pm','grant',profile.app_id,'android.permission.POST_NOTIFICATIONS')
                result['launch']=adb('shell','am','start','-W','-n',profile.app_id+'/'+profile.activity)
            elif op=='http':
                time.sleep(3)
                pid=adb('shell','pidof',profile.app_id)
                forwarded=[]; ws=None; started=False
                try:
                    adb('forward','--no-rebind','tcp:9222','localabstract:webview_devtools_remote_'+pid);forwarded.append('tcp:9222')
                    adb('forward','--no-rebind','tcp:18080','tcp:8080');forwarded.append('tcp:18080')
                    targets=json.load(urllib.request.urlopen('http://127.0.0.1:9222/json/list',timeout=5))
                    ws=websocket.create_connection(targets[0]['webSocketDebuggerUrl'],timeout=10,suppress_origin=True)
                    def evaluate(expr):
                        ws.send(json.dumps({'id':1,'method':'Runtime.evaluate','params':{'expression':expr,'returnByValue':True}}))
                        while True:
                            msg=json.loads(ws.recv())
                            if msg.get('id')==1:return msg['result']['result'].get('value')
                    result['revision']=evaluate("document.querySelector('#v5-revision')?.textContent || ''")
                    if result['revision']!=cmd['revision']:raise RuntimeError('revision missing')
                    if not evaluate("(()=>{const b=[...document.querySelectorAll('ion-button')].find(b=>b.textContent.trim()==='Start');if(!b||b.disabled)return false;b.click();return true})()"):raise RuntimeError('start unavailable')
                    started=True
                    for attempt in range(10):
                        try:
                            response=json.load(urllib.request.urlopen('http://127.0.0.1:18080/v5',timeout=2));break
                        except OSError:time.sleep(1)
                    else:raise RuntimeError('HTTP unavailable')
                    if response['method']!='GET' or response['path']!='/v5':raise RuntimeError('HTTP mismatch')
                    result['http']=response
                finally:
                    try:
                        if started:evaluate("[...document.querySelectorAll('ion-button')].find(b=>b.textContent.trim()==='Stop')?.click()")
                    finally:
                        try:
                            if ws is not None:ws.close()
                        finally:
                            for name in reversed(forwarded):adb('forward','--remove',name)
            elif op=='build':
                result['stages']=[]
                for name,args,cwd in [('ionic',['npm','run','build'],project),('capacitor',['npx','cap','sync','android'],project),('gradle',['bash','gradlew','assembleDebug','--no-daemon'],project/'android')]:
                    t=time.monotonic()
                    p=subprocess.run(args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=420)
                    result['stages'].append({'name':name,'seconds':round(time.monotonic()-t,2),'exit_code':p.returncode,'log_tail':p.stdout[-16000:]})
                    if p.returncode: raise RuntimeError(name+' failed')
            elif op=='export':
                archive=evidence/'Echo2.zip'
                # Export only Git-tracked regular files, never host credentials or ignored caches.
                names=subprocess.check_output(['git','-C',str(project),'ls-files','-z'],timeout=15).split(b'\0')
                with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
                    for name in names:
                        if not name:continue
                        rel=Path(os.fsdecode(name)); p=project/rel
                        if rel.is_absolute() or '..' in rel.parts or not p.resolve().is_relative_to(project) or p.is_symlink() or not p.is_file():raise ValueError('invalid tracked file')
                        if p.suffix.lower() in ('.jks','.keystore','.pem','.p12','.key') or any(x=='.env' or x.startswith('.env.') for x in rel.parts):raise ValueError('sensitive tracked file; export refused')
                        z.write(p,Path('project')/rel)
                apk=project/'android/app/build/outputs/apk/debug/app-debug.apk'
                shutil.copy2(apk,evidence/'Echo2-debug.apk')
                result['files']={p.name:digest(p.read_bytes()) for p in (archive,evidence/'Echo2-debug.apk')}
            elif op=='shutdown': pass
            else: raise ValueError('unsupported command')
            result['ok']=True
        except Exception as e: result.update(ok=False,error=str(e))
        return result
    return execute

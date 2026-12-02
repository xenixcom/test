import os,json,time,base64,subprocess,hashlib,urllib.request
import websocket
from pathlib import Path
run=os.environ['GITHUB_RUN_ID']
attempt_id=os.environ['GITHUB_RUN_ATTEMPT']
prefix=f'echo2-dynamic/{run}/{attempt_id}'
def adb(*args):
    p=subprocess.run(['adb',*args],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=60)
    if p.returncode: raise RuntimeError(p.stdout)
    return p.stdout.strip()
def identity():
    return {'run':run,'boot_id':adb('shell','cat','/proc/sys/kernel/random/boot_id'),'uptime':adb('shell','cat','/proc/uptime')}
import shutil,zipfile
project=next(Path('starter').rglob('capacitor.config.ts')).parent.resolve()
evidence=Path('agent-evidence').resolve()
evidence.mkdir(exist_ok=True)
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
            p=subprocess.run(['adb','shell','pidof','io.ionic.echo2'],capture_output=True,text=True,timeout=10)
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
        elif op=='launch': result['output']=adb('shell','am','start','-W','-n','io.ionic.echo2/.MainActivity')
        elif op=='screenshot':
            data=subprocess.check_output(['adb','exec-out','screencap','-p'],timeout=30)
            p=evidence/('screen-'+str(time.time_ns())+'.png')
            p.write_bytes(data)
            result.update(file=p.name,sha256=digest(data),bytes=len(data))
        elif op=='logcat':
            result['output']=adb('logcat','-d','-t','300')[-24000:]
        elif op=='deploy':
            apk=project/'android/app/build/outputs/apk/debug/app-debug.apk'
            result['sha256']=hashlib.sha256(apk.read_bytes()).hexdigest()
            adb('shell','am','force-stop','io.ionic.echo2')
            result['install']=adb('install','-r',str(apk))
            adb('shell','pm','grant','io.ionic.echo2','android.permission.POST_NOTIFICATIONS')
            result['launch']=adb('shell','am','start','-W','-n','io.ionic.echo2/.MainActivity')
        elif op=='http':
            time.sleep(3)
            pid=adb('shell','pidof','io.ionic.echo2')
            adb('forward','tcp:9222','localabstract:webview_devtools_remote_'+pid)
            adb('forward','tcp:18080','tcp:8080')
            targets=json.load(urllib.request.urlopen('http://127.0.0.1:9222/json/list',timeout=5))
            ws=websocket.create_connection(targets[0]['webSocketDebuggerUrl'],timeout=10,suppress_origin=True)
            def evaluate(expr):
                ws.send(json.dumps({'id':1,'method':'Runtime.evaluate','params':{'expression':expr,'returnByValue':True}}))
                while True:
                    msg=json.loads(ws.recv())
                    if msg.get('id')==1: return msg['result']['result'].get('value')
            result['revision']=evaluate("document.querySelector('#v5-revision')?.textContent || ''")
            if 'revision' in cmd: assert result['revision']==cmd['revision'], 'revision missing'
            assert evaluate("(()=>{const b=[...document.querySelectorAll('ion-button')].find(b=>b.textContent.trim()==='Start');if(!b||b.disabled)return false;b.click();return true})()")
            try:
                for attempt in range(10):
                    try:
                        response=json.load(urllib.request.urlopen('http://127.0.0.1:18080/v5',timeout=2));break
                    except OSError: time.sleep(1)
                else: raise RuntimeError('HTTP unavailable')
                assert response['method']=='GET' and response['path']=='/v5'
                result['http']=response
            finally:
                evaluate("[...document.querySelectorAll('ion-button')].find(b=>b.textContent.trim()==='Stop')?.click()")
                ws.close()
        elif op=='build':
            result['stages']=[]
            for name,args,cwd in [('ionic',['npm','run','build'],project),('capacitor',['npx','cap','sync','android'],project),('gradle',['bash','gradlew','assembleDebug'],project/'android')]:
                t=time.monotonic()
                p=subprocess.run(args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=420)
                result['stages'].append({'name':name,'seconds':round(time.monotonic()-t,2),'exit_code':p.returncode,'log_tail':p.stdout[-16000:]})
                print(p.stdout,flush=True)
                if p.returncode: raise RuntimeError(name+' failed')
        elif op=='export':
            archive=evidence/'Echo2.zip'
            with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
                for p in project.rglob('*'):
                    rel=p.relative_to(project)
                    if any(x in ('node_modules','.git','.gradle','build','.idea') for x in rel.parts): continue
                    if p.is_file() and not p.is_symlink() and p.suffix not in ('.jks','.keystore'): z.write(p,Path('Echo2')/rel)
            apk=project/'android/app/build/outputs/apk/debug/app-debug.apk'
            shutil.copy2(apk,evidence/'Echo2-debug.apk')
            result['files']={p.name:digest(p.read_bytes()) for p in (archive,evidence/'Echo2-debug.apk')}
        elif op=='shutdown': pass
        else: raise ValueError('unsupported command')
        result['ok']=True
    except Exception as e: result.update(ok=False,error=str(e))
    return result

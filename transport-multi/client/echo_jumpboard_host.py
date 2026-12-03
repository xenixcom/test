"""Single-session host entrypoint. No installation, credential issuance or runner launch."""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from echo_jumpboard import SourcePin, Route
from echo_project_profile import ProjectProfile
from echo_jumpboard_github import BoundSource, GitHubMailbox, GitHubBackend, MailboxWorker, serve
from echo2_integration_guards import VerifiedController, run_bounded
from echo_host_operations import make_executor
from echo_jumpboard import Jumpboard

REQUIRED=('git','gh','adb','java','node','npm','npx','bash')

def readiness():
    return {name:shutil.which(name) is not None for name in REQUIRED}

def read_key(path,private):
    p=Path(path)
    if private and p.stat().st_mode & 0o077:raise PermissionError('private key permissions')
    data=p.read_bytes()
    key=serialization.load_pem_private_key(data,password=None) if private else serialization.load_pem_public_key(data)
    if not isinstance(key,rsa.RSAPrivateKey if private else rsa.RSAPublicKey) or key.key_size!=3072:raise ValueError('invalid endpoint key')
    return key

def fingerprint(pub):
    return hashlib.sha256(pub.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()

def load_config(path):
    c=json.loads(Path(path).read_text())
    pin=SourcePin(**c['source']); bound=BoundSource(pin,c['tree']);profile=ProjectProfile(**c['profile']);route=Route(**c['route'])
    route.check(pin)
    if route.repository!=pin.repository:raise PermissionError('mailbox mismatch')
    if not 30<=c['ttl']<=1800:raise ValueError('invalid session ttl')
    if route.kind=='local' or route.kind=='private-self-hosted':pass
    else:raise PermissionError('host entrypoint only for approved independent hosts')
    return c,bound,profile,route

def device_preflight(serial):
    if not re.fullmatch(r'emulator-[0-9]+',serial):raise ValueError('dedicated emulator serial required')
    def adb(*args):
        return subprocess.check_output(['adb','-s',serial,*args],timeout=15,stderr=subprocess.DEVNULL).decode().strip()
    if adb('get-state')!='device' or adb('shell','getprop','ro.kernel.qemu')!='1':raise RuntimeError('emulator unavailable')
    if adb('shell','getprop','sys.boot_completed')!='1':raise RuntimeError('emulator not booted')

def run(role,config):
    c,bound,profile,route=load_config(config)
    if not readiness()['gh']:raise RuntimeError('GitHub CLI unavailable')
    own=read_key(c['private_key'],True);peer=read_key(c['peer_public_key'],False)
    if fingerprint(peer)!=c['peer_fingerprint']:raise PermissionError('peer fingerprint mismatch')
    box=GitHubMailbox(bound,route,c['branch'],c['nonce'],profile=profile)
    root=Path(c['workspace']).resolve(strict=True)
    if not root.is_dir() or root.stat().st_mode & 0o077:raise PermissionError('workspace must be private')
    # Actual endpoint access and visibility, no credential output.
    info=box.call('GET','',None,time.monotonic()+20)
    if info.get('full_name')!=bound.source.repository or info.get('private') is not bound.source.private:raise PermissionError('repository identity mismatch')
    if role=='worker':
        if not all(readiness().values()):raise RuntimeError('worker prerequisites missing')
        checkout=Path(c['checkout']).resolve(strict=True)
        bound.verify_checkout(checkout,time.monotonic()+30)
        profile.verify_project(checkout)
        device_preflight(c['serial'])
        # Dependencies and emulator must already be provisioned on this isolated host.
        if not (checkout/'node_modules').is_dir():raise RuntimeError('project dependencies missing')
        executor=make_executor(checkout,root/'evidence',profile,c['serial'],box.session)
        worker=MailboxWorker(box.session,own,peer,ttl=c['ttl'],profile=profile,execute=executor,evidence=root/'evidence',encrypted_dir=root/'cipher')
        serve(box,worker)
        if not worker.closed:raise RuntimeError('worker did not close')
    else:
        out=root/'output';out.mkdir(mode=0o700)
        download=root/'download';download.mkdir(mode=0o700)
        controller=VerifiedController(box.session,own,peer,ttl=c['ttl'],profile=profile)
        result=Jumpboard(bound.source,route,controller,GitHubBackend(box,download),out).run()
        if not result['closed']:raise RuntimeError('controller did not close')

def main():
    p=argparse.ArgumentParser();p.add_argument('role',choices=['check','worker','controller','_worker','_controller']);p.add_argument('--config');args=p.parse_args()
    if args.role=='check':
        status=readiness();print(json.dumps(status,sort_keys=True));return 0 if all(status.values()) else 2
    if not args.config:p.error('--config required')
    try:
        c,*_=load_config(args.config)
        if args.role.startswith('_'):
            run(args.role[1:],args.config);return 0
        # Parent reports only bounded status; child output suppressed by watchdog.
        code=run_bounded([sys.executable,str(Path(__file__).resolve()),'_'+args.role,'--config',str(Path(args.config).resolve())],c['ttl']+30)
        print('SESSION_PASS' if code==0 else 'SESSION_FAILED');return 0 if code==0 else 1
    except Exception:
        print('SESSION_FAILED');return 1
if __name__=='__main__':raise SystemExit(main())

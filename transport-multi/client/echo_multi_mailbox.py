import argparse, hashlib, json, os, re
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from echo_multi_client import canon, keygen, header, seal, unseal

KINDS=('source','command','command')
REPLIES=('receipt','result','artifact')
def write_new(path,data,mode=0o600):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,mode)
    with os.fdopen(fd,'wb') as f: f.write(data)
def load(path):
    with Path(path).open('rb') as f: return json.load(f)
def pub(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()
def prepare(ready_path,state_dir,out_dir):
    ready=load(ready_path); session=ready['session']
    if not re.fullmatch(r'[0-9]+-[0-9]+',session): raise ValueError('invalid session')
    peer=serialization.load_pem_public_key(ready['public_key'].encode())
    if peer.key_size!=3072: raise ValueError('unexpected peer key size')
    state,out=Path(state_dir).resolve(),Path(out_dir).resolve()
    if state==out or state in out.parents or out in state.parents: raise ValueError('state and out must be separate')
    state.mkdir(mode=0o700); out.mkdir(mode=0o700)
    key=keygen()
    write_new(state/'private.pem',key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    expected=[]
    for i,kind in enumerate(KINDS):
        raw=os.urandom(4096); expected.append(hashlib.sha256(raw).hexdigest())
        msg=seal(key,peer,header(session,'chat','runner',i,kind),raw)
        write_new(out/f'request-{i}.json',canon(msg))
    write_new(state/'session.json',canon(dict(ready=ready,expected=expected)))
    write_new(out/'peer.json',canon(dict(public_key=pub(key))))
def verify(state_dir,in_dir):
    state,inc=Path(state_dir),Path(in_dir); meta=load(state/'session.json')
    key=serialization.load_pem_private_key((state/'private.pem').read_bytes(),password=None)
    peer=serialization.load_pem_public_key(meta['ready']['public_key'].encode())
    session=meta['ready']['session']
    for i,kind in enumerate(REPLIES):
        raw=unseal(key,peer,header(session,'runner','chat',i,kind),load(inc/f'response-{i}.json'))
        if len(raw)!=4096 or hashlib.sha256(raw).hexdigest()!=meta['expected'][i]: raise ValueError('response mismatch')
    return len(REPLIES)
if __name__=='__main__':
    p=argparse.ArgumentParser(); s=p.add_subparsers(dest='cmd',required=True)
    a=s.add_parser('prepare'); a.add_argument('ready'); a.add_argument('state'); a.add_argument('out')
    a=s.add_parser('verify'); a.add_argument('state'); a.add_argument('incoming')
    a=p.parse_args()
    if a.cmd=='prepare': prepare(a.ready,a.state,a.out); print('PREPARED 3 synthetic requests; publish out directory only')
    else: print('VERIFIED',verify(a.state,a.incoming),'responses')

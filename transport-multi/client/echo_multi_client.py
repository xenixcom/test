import base64, json, os
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

def canon(x): return json.dumps(x,sort_keys=True,separators=(',',':')).encode()
def enc(x): return base64.b64encode(x).decode()
def dec(x): return base64.b64decode(x,validate=True)
def oaep(): return padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None)
def pss(): return padding.PSS(mgf=padding.MGF1(hashes.SHA256()),salt_length=32)
def keygen(): return rsa.generate_private_key(public_exponent=65537,key_size=3072)
def header(session,sender,receiver,seq,kind): return dict(protocol='multi-v1',session=session,sender=sender,receiver=receiver,seq=seq,kind=kind)
def seal(key,peer,h,raw):
    k,n=os.urandom(32),os.urandom(12)
    m=dict(header=h,nonce=enc(n),wrapped=enc(peer.encrypt(k,oaep())),ciphertext=enc(AESGCM(k).encrypt(n,raw,canon(h))))
    m['signature']=enc(key.sign(canon(m),pss(),hashes.SHA256()))
    return m
def unseal(key,peer,expected,msg):
    m=dict(msg); sig=dec(m.pop('signature')); peer.verify(sig,canon(m),pss(),hashes.SHA256())
    if m['header']!=expected: raise ValueError('header mismatch')
    return AESGCM(key.decrypt(dec(m['wrapped']),oaep())).decrypt(dec(m['nonce']),dec(m['ciphertext']),canon(expected))
def test():
    chat,runner=keygen(),keygen(); session='local-'+os.urandom(16).hex()
    for i,kind in enumerate(['source','command','command']):
        raw=os.urandom(4096); h=header(session,'chat','runner',i,kind)
        m=json.loads(canon(seal(chat,runner.public_key(),h,raw)))
        got=unseal(runner,chat.public_key(),h,m); assert got==raw
        rh=header(session,'runner','chat',i,['receipt','result','artifact'][i])
        response=json.loads(canon(seal(runner,chat.public_key(),rh,got)))
        assert unseal(chat,runner.public_key(),rh,response)==raw
        try: unseal(runner,chat.public_key(),header(session,'chat','runner',i+1,kind),m)
        except ValueError: pass
        else: raise AssertionError('sequence accepted')
        print('round',i,'PASS; serialized request bytes',len(canon(m)))
    print('SELFTEST PASS 3/3 roundtrips and 3/3 wrong-sequence rejections')
if __name__=='__main__': test()

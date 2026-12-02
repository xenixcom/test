"""Experimental file transport for synthetic/public fixtures only."""
import hashlib, json, os, re, struct, tempfile
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from echo_multi_client import canon, header, seal, unseal, enc, dec

CHUNK=262144
MAX_SIZE=64*1024*1024
MAGIC=b"ECHO-FILE-1\n"
MAX_MANIFEST=16384

def sha(b): return hashlib.sha256(b).hexdigest()
def aad(h,i,n): return canon({"header":h,"index":i,"bytes":n})
def check_name(name):
    if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}",name):
        raise ValueError("invalid file name")
def read_exact(f,n):
    b=f.read(n)
    if len(b)!=n: raise ValueError("truncated file")
    return b

def encrypt(source,dest,key,peer,h):
    source,dest=Path(source),Path(dest)
    check_name(source.name)
    n=source.stat().st_size
    if not 0<=n<=MAX_SIZE: raise ValueError("file size")
    k=os.urandom(32); prefix=os.urandom(8)
    count=(n+CHUNK-1)//CHUNK
    digest=hashlib.sha256()
    # First pass hashes source; second pass confirms it did not change.
    with source.open("rb") as f:
        while b:=f.read(CHUNK): digest.update(b)
    manifest={"name":source.name,"size":n,"chunks":count,"sha256":digest.hexdigest(),
              "key":enc(k),"nonce_prefix":enc(prefix),"chunk_bytes":CHUNK}
    m=canon(seal(key,peer,h,canon(manifest)))
    if len(m)>MAX_MANIFEST: raise ValueError("manifest too large")
    check=hashlib.sha256()
    created=False
    try:
        with dest.open("xb") as out,source.open("rb") as f:
            created=True
            out.write(MAGIC+struct.pack(">I",len(m))+m)
            for i in range(count):
                size=min(CHUNK,n-i*CHUNK)
                b=read_exact(f,size); check.update(b)
                out.write(AESGCM(k).encrypt(prefix+struct.pack(">I",i),b,aad(h,i,size)))
            if f.read(1) or check.hexdigest()!=manifest["sha256"]: raise ValueError("source changed")
    except BaseException:
        if created: dest.unlink(missing_ok=True)
        raise
    return {x:manifest[x] for x in ("name","size","chunks","sha256")}

def decrypt(source,dest,key,peer,h):
    source,dest=Path(source),Path(dest)
    if dest.exists(): raise FileExistsError(dest)
    temporary=None
    try:
        with source.open("rb") as f:
            if read_exact(f,len(MAGIC))!=MAGIC: raise ValueError("invalid magic")
            mlen=struct.unpack(">I",read_exact(f,4))[0]
            if not 1<=mlen<=MAX_MANIFEST: raise ValueError("manifest length")
            m=json.loads(read_exact(f,mlen))
            obj=json.loads(unseal(key,peer,h,m))
            if set(obj)!={"name","size","chunks","sha256","key","nonce_prefix","chunk_bytes"}: raise ValueError("manifest fields")
            check_name(obj["name"])
            n=obj["size"]; count=obj["chunks"]
            if type(n)is not int or not 0<=n<=MAX_SIZE or type(count)is not int or count!=(n+CHUNK-1)//CHUNK or obj["chunk_bytes"]!=CHUNK: raise ValueError("manifest sizes")
            if not re.fullmatch("[0-9a-f]{64}",obj["sha256"]): raise ValueError("manifest hash")
            k,prefix=dec(obj["key"]),dec(obj["nonce_prefix"])
            if len(k)!=32 or len(prefix)!=8: raise ValueError("manifest key length")
            digest=hashlib.sha256()
            with tempfile.NamedTemporaryFile(dir=dest.parent,prefix=".echo-incoming-",delete=False) as out:
                temporary=Path(out.name)
                for i in range(count):
                    size=min(CHUNK,n-i*CHUNK)
                    b=AESGCM(k).decrypt(prefix+struct.pack(">I",i),read_exact(f,size+16),aad(h,i,size))
                    digest.update(b);out.write(b)
                if f.read(1) or digest.hexdigest()!=obj["sha256"]: raise ValueError("file integrity")
                out.flush();os.fsync(out.fileno())
            os.link(temporary,dest) # atomic no-overwrite on same filesystem
            return {x:obj[x] for x in ("name","size","chunks","sha256")}
    finally:
        if temporary is not None: temporary.unlink(missing_ok=True)

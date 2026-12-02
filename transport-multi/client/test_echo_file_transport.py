import unittest, tempfile, os, struct
from pathlib import Path
from cryptography.exceptions import InvalidSignature, InvalidTag
from echo_multi_client import keygen,header
from echo_file_transport import encrypt,decrypt,CHUNK,MAGIC

class FileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.a,cls.b=keygen(),keygen()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.src=self.root/"fixture.zip";self.enc=self.root/"fixture.enc";self.out=self.root/"decoded.zip"
        self.h=header(self.id(),"chat","runner",0,"file")
    def prepare(self,n):
        self.src.write_bytes(os.urandom(n))
        return encrypt(self.src,self.enc,self.a,self.b.public_key(),self.h)
    def restore(self,h=None):
        return decrypt(self.enc,self.out,self.b,self.a.public_key(),h or self.h)
    def rejected(self,errors):
        with self.assertRaises(errors):self.restore()
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.root.glob(".echo-incoming-*")))
    def offset(self,b):
        return len(MAGIC)+4+struct.unpack(">I",b[len(MAGIC):len(MAGIC)+4])[0]
    def test_sizes(self):
        for n in (0,1,CHUNK-1,CHUNK,CHUNK+1,1464939,5238711):
            meta=self.prepare(n)
            self.assertEqual(self.restore(),meta)
            self.assertEqual(self.src.read_bytes(),self.out.read_bytes())
            self.enc.unlink();self.out.unlink()
    def test_tamper(self):
        self.prepare(CHUNK+20);b=bytearray(self.enc.read_bytes());b[-1]^=1;self.enc.write_bytes(b)
        self.rejected(InvalidTag)
    def test_truncate(self):
        self.prepare(CHUNK+20);self.enc.write_bytes(self.enc.read_bytes()[:-1])
        self.rejected(ValueError)
    def test_extra_bytes(self):
        self.prepare(100);self.enc.write_bytes(self.enc.read_bytes()+b"x")
        self.rejected(ValueError)
    def test_swap_chunks(self):
        self.prepare(2*CHUNK);b=self.enc.read_bytes();i=self.offset(b);s=CHUNK+16
        self.enc.write_bytes(b[:i]+b[i+s:i+2*s]+b[i:i+s])
        self.rejected(InvalidTag)
    def test_wrong_session(self):
        self.prepare(100)
        with self.assertRaises(ValueError):self.restore(header("other","chat","runner",0,"file"))
        self.assertFalse(self.out.exists())
    def test_no_overwrite(self):
        self.prepare(100);self.out.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):self.restore()
        self.assertEqual(self.out.read_bytes(),b"existing")
        with self.assertRaises(FileExistsError):encrypt(self.src,self.enc,self.a,self.b.public_key(),self.h)
        self.out.unlink();self.restore()
    def test_manifest_tamper(self):
        self.prepare(100);b=bytearray(self.enc.read_bytes());i=len(MAGIC)+4
        # A changed manifest byte must fail parsing, signature, or decryption.
        b[i+12]^=1;self.enc.write_bytes(b)
        self.rejected((ValueError,InvalidSignature,InvalidTag,KeyError))
if __name__=="__main__":unittest.main(verbosity=2)

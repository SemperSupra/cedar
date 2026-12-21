import hashlib, io, json, os, tarfile, tempfile, unittest
from pathlib import Path
from contextlib import redirect_stdout
import runtime as r

class Runtime(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.root=Path(self.t.name);self.src=self.root/'source';self.src.mkdir();(self.src/'a').write_bytes(b'abc');(self.src/'bin').mkdir();(self.src/'bin'/'x').write_bytes(b'x');(self.src/'bin'/'x').chmod(0o755);self.arc=self.root/'ok.tar.gz'
  with redirect_stdout(io.StringIO()):r.pack(self.src,self.arc)
  self.digest=r.sha(self.arc);self.dest=self.root/'dest'
 def tearDown(self):self.t.cleanup()
 def corrupt(self,change):
  bad=self.root/'bad.tar.gz'
  with tarfile.open(self.arc,'r:gz') as a, tarfile.open(bad,'w:gz') as b:
   for h in a:
    data=a.extractfile(h).read();out=change(h,data)
    if out is None:continue
    h,data=out;h.size=len(data);b.addfile(h,io.BytesIO(data))
  return bad
 def refuse(self,arc,digest):
  with self.assertRaises((ValueError,FileExistsError,TypeError,KeyError)):r.hydrate(arc,digest,self.dest)
  self.assertFalse(self.dest.exists());self.assertEqual(list(self.root.glob('.cedar-hydrate-*')),[])
 def test_roundtrip(self):
  r.hydrate(self.arc,self.digest,self.dest);self.assertEqual((self.dest/'a').read_bytes(),b'abc');self.assertTrue(os.access(self.dest/'bin'/'x',os.X_OK));r.dehydrate(self.arc,self.dest,self.digest);self.assertFalse(self.dest.exists());r.hydrate(self.arc,self.digest,self.dest);r.dehydrate(self.arc,self.dest,self.digest)
 def test_declared_empty_directory(self):
  empty=self.src/'declared-empty';empty.mkdir();arc=self.root/'with-empty.tar.gz';r.pack(self.src,arc);digest=r.sha(arc)
  r.hydrate(arc,digest,self.dest);self.assertTrue((self.dest/'declared-empty').is_dir());r.dehydrate(arc,self.dest,digest);self.assertFalse(self.dest.exists())
 def test_newer_glibc_refused(self):
  host=r.host()
  if host['libc'][0]=='glibc':host['libc'][1]='999.0';self.assertFalse(r.host_compatible(host))
 def test_wrong_digest(self):self.refuse(self.arc,'0'*64)
 def test_missing(self):
  a=self.corrupt(lambda h,d:None if h.name=='payload/a' else (h,d));self.refuse(a,r.sha(a))
 def test_tamper(self):
  a=self.corrupt(lambda h,d:(h,b'bad' if h.name=='payload/a' else d));self.refuse(a,r.sha(a))
 def test_path(self):
  def change(h,d):
   if h.name=='payload/a':h.name='payload/../leak'
   return h,d
  a=self.corrupt(change);self.refuse(a,r.sha(a));self.assertFalse((self.root/'leak').exists())
 def test_incompatible(self):
  def change(h,d):
   if h.name=='manifest.json':
    m=json.loads(d);m['host']['arch']='bogus';d=json.dumps(m).encode()
   return h,d
  a=self.corrupt(change);self.refuse(a,r.sha(a))
 def test_modified_dehydrate_refuses(self):
  r.hydrate(self.arc,self.digest,self.dest);(self.dest/'a').write_bytes(b'bad')
  with self.assertRaises(ValueError):r.dehydrate(self.arc,self.dest,self.digest)
  self.assertTrue(self.dest.exists())
 def test_mode_and_extra_dir(self):
  r.hydrate(self.arc,self.digest,self.dest);path=self.dest/'bin'/'x';path.chmod(0o644)
  with self.assertRaises(ValueError):r.dehydrate(self.arc,self.dest,self.digest)
  path.chmod(0o755);(self.dest/'extra').mkdir()
  with self.assertRaises(ValueError):r.dehydrate(self.arc,self.dest,self.digest)
  self.assertTrue(self.dest.exists())
 def test_existing_destination(self):
  self.dest.mkdir();(self.dest/'sentinel').write_text('keep')
  with self.assertRaises(ValueError):r.hydrate(self.arc,self.digest,self.dest)
  self.assertEqual((self.dest/'sentinel').read_text(),'keep')
if __name__=='__main__':unittest.main()

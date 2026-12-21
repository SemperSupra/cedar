"""Pack, hydrate and dehydrate an immutable, platform-specific Python payload.
Only regular files from an explicitly selected generic runtime tree. No hooks.
Bundle digest must come from an independently trusted release record.
"""
import argparse, hashlib, json, os, platform, shutil, stat, sys, tarfile, tempfile
from pathlib import Path, PurePosixPath

MAX_BYTES = 2 * 1024**3
MAX_FILES = 40000
MARKER = '.cedar-runtime.json'
MANIFEST = 'manifest.json'

def sha(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def host():
    return {'system': sys.platform, 'arch': platform.machine(), 'python': f'{sys.version_info.major}.{sys.version_info.minor}', 'implementation': platform.python_implementation(), 'libc': list(platform.libc_ver())}

def name_ok(name):
    p = PurePosixPath(name)
    return bool(p.parts) and name == p.as_posix() and not p.is_absolute() and all(x not in ('', '.', '..') for x in p.parts) and '\\' not in name and not any(ord(c) < 32 for c in name)

def files(root):
    records = {}
    for p in sorted(root.rglob('*')):
        if p.is_symlink(): raise ValueError(f'link refused: {p.name}')
        if p.is_dir(): continue
        if not p.is_file(): raise ValueError(f'special file refused: {p.name}')
        rel = p.relative_to(root).as_posix()
        if not name_ok(rel) or rel == MARKER: raise ValueError('invalid path')
        records[rel] = {'size': p.stat().st_size, 'sha256': sha(p), 'mode': 0o755 if p.stat().st_mode & 0o111 else 0o644}
    if not records or len(records)>MAX_FILES or sum(r['size'] for r in records.values())>MAX_BYTES: raise ValueError('payload bounds')
    return records

def unique_object(pairs):
    obj={}
    for key,value in pairs:
        if key in obj: raise ValueError('duplicate JSON key')
        obj[key]=value
    return obj

def parse(raw):return json.loads(raw,object_pairs_hook=unique_object)

def parents(records):
    return {p.as_posix() for n in records for p in PurePosixPath(n).parents if p.as_posix()!='.'}

def host_compatible(built):
    current=host()
    if not isinstance(built,dict) or set(built)!=set(current):return False
    if any(built[k]!=current[k] for k in current if k!='libc'):return False
    if built['libc']==current['libc']:return True
    try:
        name,version=built['libc'];now_name,now_version=current['libc']
        return name==now_name=='glibc' and tuple(map(int,now_version.split('.')))>=tuple(map(int,version.split('.')))
    except (ValueError,TypeError):return False

def check_manifest(manifest):
    if manifest.get('schema') != 2 or not host_compatible(manifest.get('host')): raise ValueError('incompatible platform/ABI/libc')
    records=manifest.get('files')
    if not isinstance(records,dict) or not records or len(records)>MAX_FILES: raise ValueError('record count')
    total=0
    for n,r in records.items():
        if not name_ok(n) or n == MARKER or not isinstance(r,dict) or set(r)!={'size','sha256','mode'}: raise ValueError('record shape')
        if type(r['size']) is not int or r['size']<0 or r['mode'] not in (0o644,0o755) or len(r['sha256'])!=64 or any(c not in '0123456789abcdef' for c in r['sha256']): raise ValueError('record value')
        total+=r['size']
    dirs=manifest.get('directories');
    if not isinstance(dirs,list) or len(dirs)>MAX_FILES or any(not isinstance(d,str) or not name_ok(d) for d in dirs) or len(set(dirs))!=len(dirs):raise ValueError('directory manifest')
    if total>MAX_BYTES or set(records)&set(dirs) or not parents(records).issubset(set(dirs)) or not parents(dirs).issubset(set(dirs)):raise ValueError('payload bounds or prefix conflict')
    return records

def pack(root, archive):
    root=root.resolve(); archive=archive.resolve()
    if not root.is_dir() or archive.exists() or archive.is_relative_to(root): raise ValueError('source/destination invalid')
    records=files(root); manifest={'schema':2,'host':host(),'files':records,'directories':sorted(p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_dir())}
    raw=json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()
    import io
    fd,tmp=tempfile.mkstemp(prefix='.cedar-pack-',dir=archive.parent);os.close(fd);tmp=Path(tmp)
    try:
        with tarfile.open(tmp,'w:gz',compresslevel=3) as t:
            h=tarfile.TarInfo(MANIFEST);h.size=len(raw);h.mode=0o644;t.addfile(h,io.BytesIO(raw))
            for name,r in records.items():
                h=tarfile.TarInfo('payload/'+name);h.size=r['size'];h.mode=r['mode']
                with open(root/name,'rb') as f:t.addfile(h,f)
        os.link(tmp,archive)  # Atomic no-overwrite publication on the same filesystem.
    finally:
        tmp.unlink(missing_ok=True)
    print(json.dumps({'operation':'pack','archiveSha256':sha(archive),'files':len(records),'bytes':sum(r['size'] for r in records.values()),'host':host()}))

def hydrate(archive,digest,dest):
    if sha(archive)!=digest: raise ValueError('archive digest mismatch')
    if dest.exists() or dest.is_symlink() or not dest.parent.is_dir(): raise ValueError('destination must be absent with existing parent')
    # Stage in a new sibling directory; no partial destination is admitted.
    stage=Path(tempfile.mkdtemp(prefix='.cedar-hydrate-',dir=dest.parent))
    try:
        with tarfile.open(archive,'r:gz') as t:
            h=t.next()
            if not h or h.name!=MANIFEST or not h.isfile() or h.size>16*1024**2: raise ValueError('manifest absent or invalid')
            manifest=parse(t.extractfile(h).read());records=check_manifest(manifest);seen=set()
            for d in manifest['directories']:(stage/d).mkdir(parents=True,exist_ok=True)
            while (h:=t.next()) is not None:
                if not h.isfile() or not h.name.startswith('payload/') or not name_ok(h.name): raise ValueError('unsafe archive member')
                name=h.name[len('payload/'):]
                if name in seen or name not in records: raise ValueError('duplicate or unexpected file')
                r=records[name]
                if h.size!=r['size'] or h.mode!=r['mode']: raise ValueError('size/mode mismatch')
                target=stage/name;target.parent.mkdir(parents=True,exist_ok=True)
                with t.extractfile(h) as src, open(target,'xb') as f:shutil.copyfileobj(src,f)
                if sha(target)!=r['sha256']: raise ValueError('payload digest mismatch')
                target.chmod(r['mode']);seen.add(name)
            if seen!=set(records): raise ValueError('missing files')
        (stage/MARKER).write_text(json.dumps({'archiveSha256':digest,'manifest':manifest},sort_keys=True))
        if dest.exists() or dest.is_symlink(): raise ValueError('destination appeared')
        stage.rename(dest)
    finally:
        if stage.exists():shutil.rmtree(stage)
    print(json.dumps({'operation':'hydrate','archiveSha256':digest,'files':len(records),'host':host()}))

def dehydrate(archive,dest,digest):
    if sha(archive)!=digest: raise ValueError('archive digest mismatch')
    with tarfile.open(archive,'r:gz') as t:
        h=t.next()
        if not h or h.name!=MANIFEST or not h.isfile() or h.size>16*1024**2: raise ValueError('manifest absent or invalid')
        expected=parse(t.extractfile(h).read())
    check_manifest(expected)
    if not dest.is_dir() or dest.is_symlink(): raise ValueError('not an owned runtime')
    m=dest/MARKER
    if not m.is_file() or m.is_symlink(): raise ValueError('ownership marker missing')
    marker=parse(m.read_text());records=check_manifest(marker['manifest'])
    if digest!=marker['archiveSha256'] or expected!=marker['manifest']: raise ValueError('wrong owned runtime digest or manifest')
    actual={};actual_dirs=set()
    for p in dest.rglob('*'):
        if p.is_symlink(): raise ValueError('unexpected link')
        n=p.relative_to(dest).as_posix()
        if p.is_dir():actual_dirs.add(n);continue
        if n==MARKER:continue
        if not p.is_file() or n not in records:raise ValueError('unexpected runtime content')
        r=records[n]
        if p.stat().st_size!=r['size'] or sha(p)!=r['sha256'] or stat.S_IMODE(p.stat().st_mode)!=r['mode']:raise ValueError('modified runtime')
        actual[n]=r
    if actual!=records or actual_dirs!=set(expected['directories']):raise ValueError('incomplete or unexpected runtime content')
    shutil.rmtree(dest)
    print(json.dumps({'operation':'dehydrate','archiveSha256':digest,'files':len(records),'removed':not dest.exists()}))

def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='operation',required=True)
    a=sub.add_parser('pack');a.add_argument('source',type=Path);a.add_argument('archive',type=Path)
    a=sub.add_parser('hydrate');a.add_argument('archive',type=Path);a.add_argument('sha256');a.add_argument('destination',type=Path)
    a=sub.add_parser('dehydrate');a.add_argument('archive',type=Path);a.add_argument('sha256');a.add_argument('destination',type=Path)
    a=p.parse_args()
    if a.operation=='pack':pack(a.source,a.archive)
    elif a.operation=='hydrate':hydrate(a.archive,a.sha256,a.destination)
    else:dehydrate(a.archive,a.destination,a.sha256)
if __name__=='__main__':main()

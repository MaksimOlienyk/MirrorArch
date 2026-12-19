import tarfile,hashlib,subprocess,concurrent.futures,shutil
from pathlib import Path
files={s.split('|')[-1].split('/')[-1]:s.split('|')[0] for s in Path('build/list').read_text().splitlines()}
hashes={}
for repo in set(files.values()):
 db=Path('build/db/sync',repo+'.db')
 shutil.copy(db,'media/packages')
 with tarfile.open(db) as t:
  for m in t:
   if m.name.endswith('/desc'):
    d=t.extractfile(m).read().decode()
    name=d.split('%FILENAME%\n')[1].splitlines()[0]
    if name in files:
     assert '%PGPSIG%' in d
     import base64
     Path("media/packages",name+".sig").write_bytes(base64.b64decode(d.split("%PGPSIG%\n")[1].splitlines()[0]))
     hashes[name]=d.split('%SHA256SUM%\n')[1].splitlines()[0]
assert hashes.keys()==files.keys(),len(hashes)
def fetch(f):
 dest=Path('media/packages',f)
 def valid(p):
  if not p.is_file():return False
  with p.open('rb') as fp:return hashlib.file_digest(fp,'sha256').hexdigest()==hashes[f]
 if valid(dest):return
 cache=Path('/var/cache/pacman/pkg',f)
 if valid(cache):shutil.copyfile(cache,dest);return
 print('download',f,flush=True)
 for url in [f'https://geo.mirror.pkgbuild.com/{files[f]}/os/x86_64/{f}',f'https://archive.archlinux.org/packages/{f[0]}/{f.rsplit("-",3)[0]}/{f}']:
  if subprocess.run(['curl','-fsSL','--retry','2',url,'-o',str(dest)]).returncode==0 and valid(dest):return
 raise ValueError(f)
with concurrent.futures.ThreadPoolExecutor(5) as pool:list(pool.map(fetch,files))
print('Verified',len(files))

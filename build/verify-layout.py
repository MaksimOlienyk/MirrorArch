import tempfile, subprocess,os,json
from pathlib import Path
import layout as l,install as m
from unittest.mock import patch
from types import SimpleNamespace
with tempfile.TemporaryDirectory(dir='build') as tmp:
    disk=str(Path(tmp,'mock.img').resolve())
    with open(disk,'wb') as f:f.truncate(477*l.Gi)
    tool='sgdisk'
    def issue(args):
        assert args[-1]==disk and Path(disk).is_file()
        subprocess.run([tool,*args],check=True,stdout=subprocess.DEVNULL)
    issue(['--clear','-n1:2048:+100M','-t1:ef00','-n2:0:+16M','-t2:0c01','-n3:0:+127G','-t3:0700','-n4:0:+820M','-t4:2700','-n5:0:+139G','-t5:0700','-n6:0:0','-t6:8300',disk])
    def fetch():return json.loads(subprocess.check_output(['sfdisk','--json',disk]))['partitiontable']
    def inventory():
        t=fetch()
        return [dict(name=disk,pttype='gpt',serial='test',children=[dict(name=p['node'],size=p['size']*512,parttype=p['type'].lower(),partuuid=p['uuid'].lower(),ro=False,fstype='vfat' if i==0 else 'ext4') for i,p in enumerate(t['partitions'])])]
    def run(cmd,*args,**kw):
        if cmd=='sgdisk':
            issue([a.replace('/run/mirror-before.gpt',tmp+'/old.gpt') for a in args])
        elif cmd=='sfdisk':return SimpleNamespace(stdout=json.dumps(dict(partitiontable=fetch())))
        else:assert cmd in ('udevadm','partprobe')
    with patch.object(m,'run',run),patch.object(m,'inventory',inventory):
        d=inventory()[0];t=l.table(d)
        before=t['partitions'][:5]
        r,=l.regions(d,t)
        p=l.plan(d,t,r,50,True)
        names=l.partition(d,t,p)
        after=fetch()['partitions']
        assert before==after[:5] and after[5]['size']*512==50*l.Gi and after[6]['type'].lower()==l.HOME
        print('Original 5 partitions unchanged. New extents in GiB:',[round(x['size']*512/l.Gi,3) for x in after[5:]])

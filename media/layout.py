"""Partition planning and installation for the MirrorArch USB."""
import json, os, re, shutil, uuid
from pathlib import Path
import install as m

Mi=1024**2
Gi=1024**3
HOME='933ac7e1-2eb4-4f13-b844-0e14e2aef915'
BIOS='21686148-6449-6e6f-744e-656564454649'

def check(condition,reason):
    if not condition:raise ValueError(reason)

def table(d):
    if not d['pttype'] and not d.get('children') and not d.get('fstype'):
        sector=int(m.output('blockdev','--getss',d['name']))
        return dict(sectorsize=sector,lastlba=d['size']//sector-1-Mi//sector,partitions=[],blank=True)
    check(d['pttype']=='gpt','A GPT partition table is required.')
    t=json.loads(m.output('sfdisk','--json',d['name']))['partitiontable']
    check(t['label']=='gpt' and t['unit']=='sectors','Unknown disk layout')
    t.setdefault('partitions',[])
    check({p['node'] for p in t['partitions']}=={p['name'] for p in d.get('children',[])},'Refresh the partition list')
    return t

def regions(d,t):
    unit=Mi//t['sectorsize']
    start=unit
    areas=[]
    linux=[]
    for p in sorted(t['partitions'],key=lambda x:x['start']):
        if p['start']>start:areas.append((start,p['start']-start,None))
        start=max(start,p['start']+p['size'])
        if p['type'].lower()==m.LINUX:
            old=next(v for v in d['children'] if v['name']==p['node'])
            if old['fstype'] in ('ext4',None) and not old['ro']:
                linux.append((p['start'],p['size'],p['node']))
    areas.append((start,t['lastlba']+1-start,None))
    result=[]
    for a,n,old in sorted(areas,key=lambda v:-v[1])+linux:
        begin=(a+unit-1)//unit*unit
        count=(a+n-begin)//unit*unit
        if count>=22*Gi//t['sectorsize']:result.append((begin,count,old))
    return result

def plan(d,t,region,size,uefi):
    check(region in regions(d,t),'The selected disk region has changed.')
    start,count,old=region
    sector=t['sectorsize']
    boot_type=m.ESP if uefi else BIOS
    existing=[p for p in d.get('children',[]) if p['parttype']==boot_type]
    if existing:
        check(len(existing)==1 and not existing[0]['ro'],'Check the boot partition.')
        if uefi:check(existing[0]['fstype']=='vfat' and existing[0]['size']>=64*Mi,'An existing FAT32 EFI partition is required.')
    boot=0 if existing else (100 if uefi else 2)*Mi//sector
    root=int(size)*Gi//sector
    home=count-boot-root
    check(root>=20*Gi//sector and home>=Gi//sector,'Allow at least 20 GiB for / and 1 GiB for /home.')
    return dict(start=start,boot=boot,root=root,home=home,old=old,efi=uefi,sector=sector,
                esp=existing[0]['name'] if existing else None,token=('ERASE '+old if old else 'INSTALL '+d['name']))

def partition(d,t,q):
    dev=d['name']
    args=['sgdisk','--set-alignment=1']
    if t.get('blank'):args.append('--clear')
    current=t['partitions']
    kept=[v for v in current if v['node']!=q['old']]
    number=lambda node:int(re.search(r'(\d+)$',node).group(1))
    used={number(v['node']) for v in kept}
    if q['old']:args.append('--delete='+str(number(q['old'])))
    cursor=q['start']
    new={}
    for part,code in [('boot','ef00' if q['efi'] else 'ef02'),('root','8300'),('home','8302')]:
        length=q[part]
        if not length:continue
        idx=next(i for i in range(1,129) if i not in used)
        used.add(idx)
        uid=str(uuid.uuid4())
        new[part]=(uid,cursor,length)
        args.extend([f'--new={idx}:{cursor}:{cursor+length-1}',f'--typecode={idx}:{code}',f'--partition-guid={idx}:{uid}',f'--change-name={idx}:Mirror-{part}'])
        cursor+=length
    m.run(*args,'--pretend',dev)
    if not t.get('blank'):m.run('sgdisk','--backup=/run/mirror-before.gpt',dev)
    check(d in m.inventory() and table(d)==t,'Disk changed. Operation canceled.')
    m.run(*args,dev)
    m.run('partprobe',dev)
    m.run('udevadm','settle')
    now=next((v for v in m.inventory() if v['name']==dev and v['serial']==d['serial']),None)
    check(now,'Disk unavailable after partitioning')
    after=table(now)['partitions']
    check(all(p in after for p in kept),'Check partitions before formatting')
    parts={}
    for key,(uid,begin,n) in new.items():
        p=next((p for p in after if p['uuid'].lower()==uid and p['start']==begin and p['size']==n),None)
        check(p and any(v['name']==p['node'] and v['partuuid']==uid and v['size']==n*q['sector'] for v in now['children']),'Could not verify the new partition')
        parts[key]=p['node']
    return parts

def install(d,t,region,size,user,opts,token):
    check(m.BASE==Path('/run/archiso/bootmnt/mirror') and m.BASE.parent.is_mount() and os.getuid()==0,'Run from USB only')
    check(user and not m.TARGET.is_mount() and not any(m.TARGET.iterdir()),'Check the user account and /mnt')
    q=plan(d,t,region,size,Path('/sys/firmware/efi').is_dir())
    check(q['token']==token,'Incorrect confirmation')
    check(d in m.inventory() and table(d)==t,'The partition list has changed')
    if q['esp'] and q['efi']:
        m.run('mount','-t','vfat','-o','ro',q['esp'],m.TARGET)
        try:check(shutil.disk_usage(m.TARGET).free>=16*Mi,'The EFI partition needs 16 MiB of free space')
        finally:m.run('umount',m.TARGET)
    if not q['efi']:check(token==q['token'],'BIOS boot code will change')
    m.run('pacman-key','--init')
    m.run('pacman-key','--populate','archlinux')
    parts=partition(d,t,q)
    for key in ('root','home'):
        m.run('mkfs.ext4','-F','-L','mirror-'+key,parts[key])
    m.run('mount','-t','ext4',parts['root'],m.TARGET)
    try:
        (m.TARGET/'home').mkdir()
        m.run('mount','-t','ext4',parts['home'],m.TARGET/'home')
        if q['efi']:
            if q['boot']:m.run('mkfs.fat','-F','32',parts['boot'])
            (m.TARGET/'efi').mkdir()
            m.run('mount','-t','vfat',q['esp'] or parts['boot'],m.TARGET/'efi')
            prev=m.TARGET/'efi/EFI/MirrorArch'
            if prev.exists():shutil.copytree(prev,m.TARGET/'previous-mirror-efi')
        m.provision(*user,q['efi'],d,opts)
        check(any(line.split()[1:2]==['/home'] for line in (m.TARGET/'etc/fstab').read_text().splitlines()),'Check /etc/fstab')
    finally:m.run('umount','-R',m.TARGET)
    print('Installed. Reboot and remove USB.')

def interactive(user):
    check(user,'Create an administrator first')
    d=m.disk()
    t=table(d)
    choices=regions(d,t)
    region=choices[m.choose('Install / select space',[(('ERASE '+v[2]) if v[2] else 'Free space')+f'  {v[1]*t["sectorsize"]/Gi:.2f} GiB' for v in choices])]
    size=int(input('Root GiB [50]: ') or 50)
    q=plan(d,t,region,size,Path('/sys/firmware/efi').is_dir())
    opts=m.power_mode()
    print(d['name'],'Root',size,'GiB. Home',round(q['home']*q['sector']/Gi,2),'GiB. ZRAM 4 GiB.')
    print('Keep boot partition' if q['esp'] else 'Create boot partition',q['esp'] or ('EFI 100 MiB' if q['efi'] else 'BIOS'))
    if q['old']:print('All contents of',q['old'],'will be erased!')
    install(d,t,region,size,user,opts,input('Type '+q['token']+' to confirm: '))

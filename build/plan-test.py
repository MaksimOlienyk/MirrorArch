import layout as l, install as m
mib=l.Mi//512
d={'name':'/dev/nvme0n1','children':[dict(name='/dev/nvme0n1p1',parttype=m.ESP,size=100*l.Mi,fstype='vfat',ro=False),dict(name='/dev/nvme0n1p6',parttype=m.LINUX,fstype='ext4',ro=False)]}
t={'sectorsize':512,'lastlba':477*1024*mib-1,'partitions':[dict(node='/dev/nvme0n1p1',start=mib,size=100*mib,type=m.ESP),dict(node='/dev/nvme0n1p3',start=101*mib,size=(267*1024-101)*mib,type='windows')]}
free,=l.regions(d,t)
for n in (20,50,60,100):
 p=l.plan(d,t,free,n,True)
 assert p['esp']=='/dev/nvme0n1p1' and p['home']*512==(210-n)*l.Gi
t['partitions'].append(dict(node='/dev/nvme0n1p6',start=free[0],size=free[1],type=m.LINUX))
old,=l.regions(d,t)
assert old[2]=='/dev/nvme0n1p6'
assert l.plan(d,t,old,50,True)['token']=='ERASE /dev/nvme0n1p6'
for n in (-1,19,210,500):
 try:l.plan(d,t,old,n,True)
 except ValueError:continue
 raise AssertionError
print('Layout checks OK')

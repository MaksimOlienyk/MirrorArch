import sys,json,os,re,subprocess as sp,time,select,pty
from pathlib import Path
import install as m
import layout as l

def scan():
    devs=[p.name for p in Path('/sys/class/net').iterdir() if (p/'phy80211').exists() or (p/'wireless').exists()]
    if not devs:return None,[]
    dev=devs[0]
    m.run('systemctl','start','iwd')
    sp.run(['iwctl','device',dev,'set-property','Powered','on'],capture_output=True,timeout=8)
    args=['iwctl','station',dev]
    sp.run(args+['scan'],capture_output=True,timeout=8)
    time.sleep(3)
    raw=sp.check_output(args+['get-networks'],text=True,timeout=8)
    nets=[]
    for line in re.sub(r'\x1b\[[0-9;]*[a-zA-Z]','',raw).splitlines():
        found=re.match(r'^\s*(?:>\s*)?(.+?)\s{2,}(open|psk|8021x|owe|wep)\s+',line,re.I)
        if found:nets.append(found.groups())
    return dev,nets

def connect(dev,ssid,password):
    l.check(dev and ssid and not ssid.startswith('-') and ssid.isprintable(),'Select an access point.')
    master,slave=pty.openpty()
    p=sp.Popen(['iwctl','station',dev,'connect',ssid],stdin=slave,stdout=slave,stderr=slave,start_new_session=True)
    os.close(slave)
    try:
        until=time.monotonic()+35
        data=b''
        while p.poll() is None and time.monotonic()<until:
            if select.select([master],[],[],.3)[0]:
                try:data+=os.read(master,4096)
                except OSError:break
                if re.search(b'passphrase|password',data.lower()):
                    os.write(master,password.encode()+b'\n')
                    data=b''
        l.check(p.wait(timeout=2)==0,'Check the password and network availability.')
    finally:
        if p.poll() is None:p.kill();p.wait()
        os.close(master)

def main():
    l.check(m.BASE==Path('/run/archiso/bootmnt/mirror') and m.BASE.parent.is_mount() and os.getuid()==0,'Run from USB only')
    req=json.load(sys.stdin)
    if req['mode']=='repair':
        m.repair(req['disk'],req['part'],req['opts'],req['token'])
    else:
        l.install(req['disk'],req['table'],tuple(req['region']),req['size'],req['user'],req['opts'],req['token'])
if __name__=='__main__':
    try:main()
    except Exception as error:
        print('ERROR',m.clean(str(error))[:300],flush=True)
        sys.exit(1)

#!/usr/bin/env python3
import tempfile, curses, getpass, json, os, re, shutil, subprocess as sp, sys, time
from pathlib import Path
BASE=Path(__file__).resolve().parent
TARGET=Path('/mnt')
ESP='c12a7328-f81f-11d2-ba4b-00a0c93ec93b'
LINUX='0fc63daf-8483-4772-8e79-3d69d8477de4'
def run(*args, **kw):
    return sp.run(args,check=True,text=True,**kw)
def output(*args):
    return run(*args,stdout=sp.PIPE).stdout.strip()
def clean(s):
    return ''.join(c if c.isprintable() else '?' for c in str(s))
def choose(title, rows):
    if not rows: raise ValueError('No matching devices or partitions.')
    def draw(w):
        curses.curs_set(0)
        curses.init_pair(1,curses.COLOR_CYAN,curses.COLOR_BLACK)
        n=0
        while True:
            w.erase()
            h,b=w.getmaxyx()
            if h<9 or b<40:raise ValueError('Console too small')
            w.addnstr(1,2,'MIRROR  /  '+title,b-4,curses.color_pair(1)|curses.A_BOLD)
            page=h-6
            start=n//page*page
            for j,row in enumerate(rows[start:start+page]):
                w.addnstr(3+j,2,(' > ' if n==start+j else '   ')+clean(row),b-4,curses.A_REVERSE if n==start+j else 0)
            w.addnstr(h-2,2,'Up/Down  Select     Enter  Open     Esc  Back',b-4,curses.color_pair(1))
            key=w.getch()
            if key==27:return None
            if key in (10,13,curses.KEY_ENTER):return n
            if key in (curses.KEY_UP,ord('k')):n=(n-1)%len(rows)
            if key in (curses.KEY_DOWN,ord('j')):n=(n+1)%len(rows)
    i=curses.wrapper(draw)
    if i is None:raise Cancel
    return i
class Cancel(Exception):pass
def wifi():
    devices=[p.name for p in Path('/sys/class/net').iterdir() if (p/'phy80211').exists() or (p/'wireless').exists()]
    dev=devices[choose('Wi-Fi adapter',devices)]
    run('systemctl','start','iwd')
    run('iwctl','device',dev,'set-property','Powered','on')
    station=['iwctl','station',dev]
    while True:
        sp.run(station+['scan'])
        time.sleep(3)
        raw=output(*station,'get-networks')
        nets=[]
        for line in re.sub(r'\x1b\[[0-9;]*[a-zA-Z]','',raw).splitlines():
            m=re.match(r'^\s*(?:>\s*)?(.+?)\s{2,}(open|psk|8021x|owe|wep)\s+',line,re.I)
            if m:nets.append(m.groups())
        i=choose('Wi-Fi  /  '+dev,['Refresh','Enter network name']+[a+'   ['+b+']' for a,b in nets])
        if i==0:continue
        ssid=input('Network name: ') if i==1 else nets[i-2][0]
        if not ssid or ssid.startswith('-'):raise ValueError('Invalid network name')
        run(*station,'connect',ssid)
        run(*station,'show')
        return
def inventory():
    run('udevadm','settle')
    data=json.loads(output('lsblk','-bJpo','NAME,MODEL,TYPE,TRAN,RM,RO,SIZE,FSTYPE,LABEL,PARTTYPE,PARTUUID,MOUNTPOINTS,PTTYPE,SERIAL'))
    def busy(d):
        return any(d['mountpoints'] or []) or any(c['type']!='part' or busy(c) for c in d.get('children',[]))
    live=output('findmnt','-nro','SOURCE','-T',str(BASE)).split('[')[0]
    parents=output('lsblk','-snrpo','NAME',live).splitlines()
    return [d for d in data['blockdevices'] if d['type']=='disk' and not d['rm'] and not d['ro'] and d['tran']!='usb' and d['name'] not in parents and not busy(d)]
def label(p):
    return '%s   %.2f GiB   %s   %s   %s'%(p['name'],p['size']/2**30,p.get('model') or '',p.get('fstype') or '',p.get('label') or '')
def disk():
    ds=inventory()
    return ds[choose('Internal disk',list(map(label,ds)))]
def pick(d,kind,size,desc):
    choices=[p for p in d.get('children',[]) if p['parttype']==kind and p['size']>=size and p['partuuid'] and not p['ro']]
    return choices[choose(desc,list(map(label,choices)))]
def account():
    name=input('New administrator login (lowercase ASCII): ').strip()
    if not re.fullmatch('[a-z][a-z0-9_-]{0,30}',name) or sp.run(['id',name],capture_output=True).returncode==0:
        raise ValueError('Invalid or reserved login.')
    pw=getpass.getpass('Password: ')
    if not pw or pw!=getpass.getpass('Repeat password: '):raise ValueError('Passwords empty or different.')
    return name,run('openssl','passwd','-6','-stdin',input=pw+'\n',stdout=sp.PIPE).stdout.strip()
def ch(*args,**kw):
    return run('arch-chroot',TARGET,*args,**kw)
def configure(name):
    user_units='/home/'+name+'/.config/systemd/user'
    wants=user_units+'/pipewire.service.wants'
    ch('runuser','-u',name,'--','mkdir','-p',wants)
    ch('runuser','-u',name,'--','ln','-sfnT','../mirror-gate.service',wants+'/mirror-gate.service')
    icons=TARGET/'usr/share/icons'
    icons.mkdir(parents=True,exist_ok=True)
    run('cp','-a',BASE/'home/.local/share/icons/CrosshairColors',icons)

    for item in (BASE/'system').rglob('*'):
        if item.is_file() or item.is_symlink():
            mode='755' if item.name in ('mirror-performance','mirror-wallpaper','mirrorgallery') else '644'
            src=BASE/'system/usr/local/sbin/mirror-performance' if item.is_symlink() else item
            run('install','-Dm'+mode,src,TARGET/item.relative_to(BASE/'system'))
    ch('update-desktop-database','/usr/share/applications')
    ch('systemctl','mask',*'sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target'.split())
    ch('systemctl','enable','mirror-performance.service')
    theme=TARGET/'usr/share/sddm/themes/mirror-glass/theme.conf'
    theme.write_text('[General]\nLoginName='+name+'\n')
    ch('systemctl','enable','sddm.service')
    ch('systemctl','set-default','graphical.target')

def power_mode():
    i=choose('CPU idle / faulty VRM can overheat',[
        'Keep HLT / recommended until power hardware is repaired',
        'C0 polling / all cores active, high heat. Use only after repair'])
    if i==1:return 'cpuidle.off=1 idle=poll consoleblank=0'
    return 'cpuidle.off=1 idle=halt consoleblank=0'

def mirror_user():
    for rel in ('etc/hostname','etc/default/grub','boot/grub/grub.cfg','usr/local/bin/cliprecord','etc/passwd'):
        path=TARGET/rel
        if not path.is_file() or path.resolve()!=path:raise ValueError('Expected a MirrorArch root with local /boot')
    if (TARGET/'etc/hostname').read_text().strip()!='mirror':raise ValueError('Not the MirrorArch installation')
    users=[r.split(':')[0] for r in (TARGET/'etc/passwd').read_text().splitlines() if r.split(':')[2]=='1000']
    if len(users)!=1 or not re.fullmatch('[a-z][a-z0-9_-]{0,30}',users[0]):raise ValueError('Missing MirrorArch user')
    home=TARGET/'home'/users[0]
    if not home.is_dir() or home.resolve()!=home:raise ValueError('Unexpected home directory')
    return users[0]

def attach_home(d,readonly):
    f=TARGET/'etc/fstab'
    if not f.is_file() or f.resolve()!=f:raise ValueError('Missing fstab')
    for line in f.read_text().splitlines():
        cols=line.split()
        if len(cols)<3 or cols[1]!='/home':continue
        if cols[2]!='ext4' or not cols[0].startswith('UUID='):raise ValueError('Unsupported home partition')
        home=TARGET/'home'
        if home.resolve()!=home or not home.is_dir():raise ValueError('Invalid home mount')
        dev=output('blkid','-U',cols[0][5:])
        if not any(p['name']==dev and p['fstype']=='ext4' and p['parttype'] in (LINUX,'933ac7e1-2eb4-4f13-b844-0e14e2aef915') for p in d.get('children',[])):raise ValueError('Unexpected home partition')
        run('mount','-t','ext4','-o','ro,noload' if readonly else 'rw',dev,home)
        break

def repair(d=None,root=None,opts=None,token=None):
    if TARGET.is_mount() or any(TARGET.iterdir()):raise ValueError('/mnt is busy')
    d=d or disk()
    parts=[p for p in d.get('children',[]) if p['parttype']==LINUX and p['fstype']=='ext4' and p['partuuid'] and not p['ro']]
    root=root or parts[choose('Existing MirrorArch ext4 / no formatting',list(map(label,parts)))]
    if root not in parts or d not in inventory():raise ValueError('Disk changed')
    dev=root['name']
    run('mount','-t','ext4','-o','ro,noload',dev,TARGET)
    try:
        attach_home(d,True)
        name=mirror_user()
    finally:run('umount','-R',TARGET)
    opts=opts or power_mode()
    print('Update SDDM, terminal, GRUB and power settings for',name,'on',dev)
    print('Sleep disabled even with lid closed. No partition changes.')
    if (token if token is not None else input('Type REPAIR '+dev+' to continue: '))!='REPAIR '+dev:raise Cancel
    if d not in inventory():raise ValueError('Disk changed')
    run('mount','-t','ext4',dev,TARGET)
    try:
        attach_home(d,False)
        if mirror_user()!=name:raise ValueError('User changed')
        home=TARGET/'home'/name
        rels=['.bash_profile','.config/hypr/hyprland.lua','.config/kitty/kitty.conf','.config/starship.toml','.config/fish/config.fish','.config/fastfetch/config.jsonc']
        desktop=['.config/mirror-gate/run.py','.config/systemd/user/mirror-gate.service',
                 '.config/hypr/shortcuts.py','.config/mirrorgallery/style.css','.config/waybar','.config/hypr/window-strip','.config/mako/config',
                 '.local/share/icons/CrosshairColors','.config/gtk-3.0/settings.ini','.config/gtk-4.0/settings.ini']
        if not (home/'.config/mirror-gate/threshold').exists():
            desktop.append('.config/mirror-gate/threshold')
        css=home/'.config/gtk-3.0/gtk.css'
        if not css.exists():
            desktop.append('.config/gtk-3.0/gtk.css')
        elif css.resolve()!=css or not css.is_file():
            raise ValueError('Unexpected GTK stylesheet path')
        if not (home/'.config/mimeapps.list').exists():
            desktop.append('.config/mimeapps.list')
        for rel in rels+desktop:
            if (home/rel).resolve()!=home/rel:raise ValueError('Symlink in terminal settings')
        backup=Path(tempfile.mkdtemp(prefix='mirror-backup-',dir=TARGET/'root'))
        for p in [css,TARGET/'etc/locale.conf',TARGET/'etc/default/grub',TARGET/'boot/grub/grub.cfg',TARGET/'etc/systemd',TARGET/'etc/sddm.conf.d']+[home/r for r in rels+desktop]:
            if p.exists():
                dest=backup/p.relative_to(TARGET)
                dest.parent.mkdir(parents=True,exist_ok=True)
                run('cp','-a',p,dest)
        print('Saved backup in /root/'+backup.name)
        installed=dict(line.split() for line in output('arch-chroot',TARGET,'pacman','-Q').splitlines())
        required=set((BASE/'repair-packages.txt').read_text().split()) | {'waybar','hyprland','hyprgraphics','hyprutils'}
        repo=json.loads((BASE/'offline.json').read_text())
        if required-repo.keys(): raise ValueError('Offline package list incomplete')
        with tempfile.TemporaryDirectory(dir=TARGET/'var/tmp') as tmp:
            packages=[]
            for pkg,(version,filename) in repo.items():
                if pkg not in installed and pkg not in required: continue
                if pkg in installed:
                    if installed[pkg]==version: continue
                    if int(output('vercmp',installed[pkg],version))>0:
                        if pkg in ('hyprland','hyprgraphics','hyprutils','hyprlang','hyprcursor','aquamarine'):
                            raise ValueError('Installed '+pkg+' is newer than the USB plugin. Update the ISO first.')
                        continue
                source=BASE/'packages'/filename
                for f in (source,Path(str(source)+'.sig')):
                    shutil.copyfile(f,Path(tmp)/f.name)
                packages.append('/'+str((Path(tmp)/filename).relative_to(TARGET)))
            if packages:ch('pacman','-U','--needed','--noconfirm',*packages)
        for rel in desktop:
            dst=home/rel
            if dst.exists() and dst.is_dir():
                dst.rename(dst.with_name(dst.name+'.'+backup.name))
            ch('runuser','-u',name,'--','mkdir','-p',str((Path('/home')/name/rel).parent))
            if dst.resolve()!=dst: raise ValueError('Unexpected symlink in desktop settings')
            if dst.exists(): dst.unlink()
            run('cp','-a',BASE/'home'/rel,dst)
            ch('chown','-hR',name+':'+name,'/home/'+name+'/'+rel)
        for rel in rels[2:]:
            ch('runuser','-u',name,'--','mkdir','-p',str((Path('/home')/name/rel).parent))
            run('install','-o','1000','-g',str(home.stat().st_gid),'-m644',BASE/'home'/rel,home/rel)
        hypr=home/'.config/hypr/hyprland.lua'
        if hypr.is_file():
            ch('runuser','-u',name,'--','sed','-i','s|hl.exec_cmd("awww-daemon")|hl.exec_cmd("/usr/local/bin/mirror-wallpaper")|','/'+str(hypr.relative_to(TARGET)))
            edits=['-e',r's|wl-paste --type text --watch cliphist store|~/.config/waybar/scripts/cliphist.sh watch|g']
            current=hypr.read_text()
            if any(f'history-strip-1.{version}.so' in current for version in (10,11,12)):
                edits.extend(['-e',r's/history-strip-1\.1[012]\.so/history-strip-1.13.so/g'])
            edits.extend(['-e',r'/^hl\.bind(mainMod \.\. " + P", hl\.dsp\.window\.pseudo())$/d',
                          '-e',r'/^ *historyStripAction("remember_" \.\. direction)$/d'])
            # Disable only the original vertical focus shortcuts in the horizontal layout.
            for direction in ('up', 'down'):
                edits.extend(['-e',rf'/^hl\.bind(mainMod \.\. " + {direction}", *hl\.dsp\.focus({{ direction = "{direction}" }}))$/s/^/-- /'])
            custom_p = any(' + P"' in line and 'hl.bind(' in line and 'hl.dsp.window.pseudo()' not in line for line in current.splitlines())
            if not custom_p and 'shortcuts.py' not in current:
                edits.extend(['-e',r'/^hl\.bind(mainMod \.\. " + R", hl\.dsp\.exec_cmd(menu))$/a\hl.bind(mainMod .. " + P", hl.dsp.exec_cmd("python3 ~/.config/hypr/shortcuts.py"), { description = "Show keyboard shortcuts" })'])
            if '"windowsMove"' not in current:
                edits.extend(['-e',r'/leaf *= *"windowsIn"/i\hl.animation({ leaf = "windowsMove", enabled = true, speed = 3, bezier = "easeOutQuint" })'])
            if 'hl.bind(mainMod .. " + M", hl.dsp.exec_cmd("command -v hyprshutdown >/dev/null 2>&1 && hyprshutdown || hyprctl dispatch \'hl.dsp.exit()\'"))' in current:
                edits.extend(['-e',r'/^hl.bind(mainMod .* + M".*hyprshutdown/c\hl.bind(mainMod .. " + M", hl.dsp.exit())'])
            if 'no_hardware_cursors' not in current:
                edits.extend(['-e',r'/^hl.on("hyprland.start", function()/i\hl.config({ cursor = { no_hardware_cursors = 1 } })'])
            if 'hyprctl setcursor' not in current:
                edits.extend(['-e',r'/^hl.on("hyprland.start", function()/a\hl.exec_cmd("hyprctl setcursor CrosshairColors 24")'])
            if edits:
                ch('runuser','-u',name,'--','sed','-i',*edits,'/'+str(hypr.relative_to(TARGET)))
        marker='/* Wofi draws its rounded surface on #outer-box. */'
        if marker not in css.read_text():
            rule=(BASE/'home/.config/gtk-3.0/gtk.css').read_text().split(marker,1)[1].split('}',1)[0]
            ch('runuser','-u',name,'--','tee','-a','/home/'+name+'/.config/gtk-3.0/gtk.css',
               input='\n'+marker+rule+'}\n',stdout=sp.DEVNULL)
        profile=home/'.bash_profile'
        if profile.is_file():
            ch('runuser','-u',name,'--','sed','-i','/tty1.*exec start-hyprland/d','/home/'+name+'/.bash_profile')
        configure(name)
        (TARGET/'etc/locale.conf').write_text('LANG=en_US.UTF-8\n')
        defaults=TARGET/'etc/default/grub'
        try:
            with defaults.open('a') as f:f.write('\nGRUB_CMDLINE_LINUX_DEFAULT="'+opts+'"\n')
            ch('grub-mkconfig','-o','/boot/grub/grub.cfg.mirror')
            ch('grub-script-check','/boot/grub/grub.cfg.mirror')
            staged=TARGET/'boot/grub/grub.cfg.mirror'
            if opts not in staged.read_text():raise ValueError('GRUB parameters missing')
            staged.replace(TARGET/'boot/grub/grub.cfg')
        except BaseException:
            shutil.copyfile(backup/'etc/default/grub',defaults)
            raise
        run('sync')
    finally:run('umount','-R',TARGET)
    print('Repair complete. Reboot and remove USB. Sign in through SDDM.')

def provision(name,hashed,efi,d,opts):
    cfg=Path('/run/mirror-pacman.conf')
    cfg.write_text('[options]\nArchitecture = auto\nSigLevel = Required DatabaseOptional\n'+''.join(f'[{r}]\nServer = file://{BASE}/packages\n' for r in ['core','extra']))
    run('pacstrap','-K','-C',cfg,TARGET,*(BASE/'packages.txt').read_text().split())
    if not (TARGET/'boot/initramfs-linux.img').is_file():
        ch('mkinitcpio','-P')
    (TARGET/'etc/fstab').write_text(output('genfstab','-U',TARGET)+'\n')
    (TARGET/'etc/hostname').write_text('mirror\n')
    (TARGET/'etc/locale.gen').write_text('en_US.UTF-8 UTF-8\nuk_UA.UTF-8 UTF-8\n')
    (TARGET/'etc/locale.conf').write_text('LANG=en_US.UTF-8\n')
    ch('locale-gen')
    ch('ln','-sf','/usr/share/zoneinfo/Europe/Kyiv','/etc/localtime')
    ch('useradd','-m','-G','wheel','-s','/bin/bash',name)
    ch('chpasswd','-e',input=f'{name}:{hashed}\n')
    ch('passwd','-l','root')
    sudo=TARGET/'etc/sudoers.d/10-wheel'
    sudo.write_text('%wheel ALL=(ALL:ALL) ALL\n')
    sudo.chmod(0o440)
    ch('visudo','-c')
    home=TARGET/'home'/name
    run('cp','-a',str(BASE/'home')+'/.',home)
    home.chmod(0o700)
    run('install','-Dm755',BASE/'cliprecord',TARGET/'usr/local/bin/cliprecord')
    profile=home/'.config/obs-studio/basic/profiles/ClipRecord/basic.ini'
    profile.write_text(profile.read_text().replace('@UID@',output('arch-chroot',TARGET,'id','-u',name)))
    for folder in ('Documents','Pictures'):
        (home/folder).mkdir(exist_ok=True)
    (home/'Videos/Clips').mkdir(parents=True,exist_ok=True)
    (home/'Videos/Recordings').mkdir(parents=True,exist_ok=True)
    (home/'.bash_profile').write_text('[[ -f ~/.bashrc ]] && . ~/.bashrc\n')
    ch('chown','-R',name+':'+name,'/home/'+name)
    configure(name)
    ch('systemctl','enable','NetworkManager','bluetooth')
    with (TARGET/'etc/default/grub').open('a') as f:
        f.write('\nGRUB_CMDLINE_LINUX_DEFAULT="'+opts+'"\n')
    if efi:
        ch('grub-install','--target=x86_64-efi','--efi-directory=/efi','--bootloader-id=MirrorArch')
    else:ch('grub-install','--target=i386-pc',d['name'])
    ch('grub-mkconfig','-o','/boot/grub/grub.cfg')
    if opts not in (TARGET/'boot/grub/grub.cfg').read_text():
        raise ValueError('Missing idle parameters in GRUB')
    run('sync')
def install(user):
    from layout import interactive
    interactive(user)
def main():
    if os.getuid()!=0 or BASE!=Path('/run/archiso/bootmnt/mirror') or not Path('/run/archiso/bootmnt').is_mount():
        sys.exit('Run from Mirror USB only')
    user=None
    while True:
        try:
            i=choose('Arch Linux   /   offline installer',[
                'Wi-Fi   /   optional, live session only',
                'Disk map   /   partitions and unused space',
                'Edit partitions   /   cfdisk (Write applies changes!)',
                'Administrator   /   '+(user[0] if user else 'create login and password'),
                'Install   /   separate root and home',
                'Repair   /   existing MirrorArch, no formatting',
                'Exit to live shell'])
            if i==0:wifi()
            if i==1:
                selected=disk()
                dev=selected['name']
                print('Disk layout (numbers are partitions, dots are gaps)')
                width=min(90,shutil.get_terminal_size().columns-3)
                bar=['.']*width
                for part in selected.get('children',[]):
                    offset=int((Path('/sys/class/block')/Path(part['name']).name/'start').read_text())*512
                    start=offset*width//selected['size']
                    end=(offset+part['size'])*width//selected['size']
                    for col in range(start,min(width,max(start+1,end))):bar[col]=part['name'][-1]
                print('['+''.join(bar)+']')
                run('lsblk','-o','NAME,SIZE,FSTYPE,LABEL,PARTTYPENAME',dev)
                run('parted','-s',dev,'unit','GiB','print','free')
            if i==2:
                d=disk()
                print('Preserve other OS partitions. Use unallocated space. Write saves immediately.')
                print('GPT: Linux filesystem >=20 GiB. UEFI: reuse EFI System or create 512 MiB.')
                print('Legacy BIOS: add 2 MiB BIOS boot. Do not convert an existing disk.')
                if input('Type EDIT '+d['name']+' to launch cfdisk: ')!='EDIT '+d['name']:continue
                if d not in inventory():raise ValueError('Disk changed')
                run('cfdisk',d['name'])
                run('partprobe',d['name'])
            if i==3:user=account()
            if i==4:
                install(user)
                return
            if i==5:repair()
            if i==6:return
        except Cancel:continue
        except (OSError,ValueError,sp.CalledProcessError,KeyboardInterrupt) as ex:print('Stopped:',clean(ex))
        input('Enter to return ')
if __name__=='__main__':main()

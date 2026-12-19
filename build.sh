#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
iso="$PWD/out/MirrorArch.iso"
temp="$PWD/build/test.iso"
export LD_LIBRARY_PATH="$PWD/build/tools/usr/lib"
export PATH="$PWD/build/tools/usr/bin:$PATH"
cd build
chmod -R u+w loader boot
bsdtar -xOf archlinux-x86_64.iso loader/entries/01-archiso-linux.conf > loader/entries/01-archiso-linux.conf
bsdtar -xOf archlinux-x86_64.iso boot/syslinux/archiso_sys-linux.cfg > boot/syslinux/archiso_sys-linux.cfg
python - <<'PY'
from pathlib import Path
import json
packages={}
for line in Path('list').read_text().splitlines():
 _,name,version,uri=line.split('|')
 filename=uri.rsplit('/',1)[1]
 assert (Path('../media/packages')/filename).is_file()
 packages[name]=[version,filename]
Path('../media/offline.json').write_text(json.dumps(packages,sort_keys=True))
s=Path('boot/syslinux/archiso_sys-linux.cfg')
a,b=s.read_text().split('\n\n',1)
opts=' copytoram=n script=/run/archiso/bootmnt/mirror/start cpuidle.off=1 idle='
poll='MirrorArch CPU polling (higher power)'
halt='MirrorArch HLT (lower power)'
s.write_text(a.replace('Arch Linux install medium',poll)+opts+'poll maxcpus=1\n\n'+a.replace('LABEL arch\n','LABEL mirrorhalt\n').replace('Arch Linux install medium',halt)+opts+'halt\n\n'+b)
f=Path('loader/entries/01-archiso-linux.conf')
orig=f.read_text().rstrip()
f.write_text(orig.replace('Arch Linux install medium',poll)+opts+'poll maxcpus=1\n')
(f.parent/'01-poll.conf').unlink(missing_ok=True)
(f.parent/'01-halt.conf').write_text(orig.replace('Arch Linux install medium',halt).replace('sort-key 01','sort-key 01b')+opts+'halt\n')
Path('loader/loader.conf').write_text('timeout 15\ndefault 01-archiso-linux.conf\nbeep on\n')
PY
test ! -e "$temp"
xorriso -indev archlinux-x86_64.iso -outdev "$temp" -map ../media /mirror -map loader /loader -map boot/syslinux/archiso_sys-linux.cfg /boot/syslinux/archiso_sys-linux.cfg -boot_image any replay -volume_date uuid 2026120116102400 -commit >make.log 2>&1
xorriso -indev "$temp" -report_el_torito plain -report_system_area plain >newreport 2>&1
start=$(awk '/^MBR partition .*0xef/{print $(NF-1)}' newreport)
test "$start" -gt 0
fat="$temp@@$((start*512))"
mcopy -o -i "$fat" loader/loader.conf ::/loader/loader.conf
mtype -i "$fat" ::/loader/loader.conf | cmp loader/loader.conf -
for f in loader/entries/01*.conf; do
 mcopy -o -i "$fat" "$f" ::/loader/entries/
 mtype -i "$fat" ::/"$f" | cmp "$f" -
done
test "$(blkid -p -s UUID -o value "$temp")" = 2026-12-01-16-10-24-00
grep 'El Torito boot img' newreport
mv "$temp" "$iso"
cd ../out
sha256sum MirrorArch.iso > MirrorArch.iso.sha256

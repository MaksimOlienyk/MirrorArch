from pathlib import Path
import subprocess as s
live={line.split()[0] for line in Path('build/live-list').read_text().splitlines()}
want=set(Path('build/gui-list').read_text().split())-live
root=Path('build/desktop')
root.mkdir(exist_ok=True)
for row in Path('build/list').read_text().splitlines():
 repo,name,version,url=row.split('|')
 if name not in want and not name.startswith('gsettings-'):continue
 pkg=Path('media/packages')/url.split('/')[-1]
 s.run(['bsdtar','-xf',pkg,'-C',root,'--exclude=*.a','--exclude=usr/include','--exclude=usr/share/doc','--exclude=usr/share/man','--exclude=usr/share/locale','--exclude=.*'],check=True)
print(len(want))
s.run(['glib-compile-schemas',root/'usr/share/glib-2.0/schemas'],check=True)
s.run(['update-mime-database',root/'usr/share/mime'],check=True)
s.run(['gtk-update-icon-cache','-f',root/'usr/share/icons/Adwaita'],check=True)
s.run(['build/tools/usr/bin/mksquashfs',root,'media/desktop.sfs','-noappend','-comp','zstd','-all-root','-no-progress'],check=True)

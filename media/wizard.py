import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk as G, Gdk, GLib, Pango
from pathlib import Path
import subprocess as sp, threading, json, re, os, sys, time
import install as m, layout as l, actions
BASE=m.BASE
preview='--preview' in sys.argv
H=G.Orientation.HORIZONTAL
V=G.Orientation.VERTICAL
def box(vertical=True,gap=10,style=None):
    b=G.Box(orientation=V if vertical else H,spacing=gap)
    if style:b.set_name(style)
    return b
def put(b,w,grow=False):
    b.pack_start(w,grow,True,0)
    return w
def label(text,style='',wrap=False):
    w=G.Label(label=text,xalign=0)
    if style:w.set_name(style)
    if wrap:
        w.set_line_wrap(True)
        w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        w.set_max_width_chars(49)
    return w
def btn(text,call,style=''):
    w=G.Button(label=text)
    if style:w.set_name(style)
    w.connect('clicked',lambda *_:call())
    return w
def entry(placeholder,secret=False):
    e=G.Entry()
    e.set_placeholder_text(placeholder)
    e.set_visibility(not secret)
    e.set_max_length(128)
    return e
def combo(items):
    c=G.ComboBoxText()
    for x in items:c.append_text(x)
    if items:c.set_active(0)
    return c
def clear(b):
    for w in b.get_children():b.remove(w)
def hint(w,t):
    w.set_text(t)
    return False
def ff(w):
    w.grab_focus()
    return False

class Wizard:
    def __init__(self):
        theme=G.CssProvider()
        css=(BASE/'ui.css').read_text()
        wall=(BASE/'system/usr/share/backgrounds/mirrorarch/Glitch.jpg').as_uri()
        css+='\n#back {background-image:url("'+wall+'"); background-position:center; background-size:cover;}'
        theme.load_from_data(css.encode())
        G.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),theme,900)
        self.win=G.Window()
        self.win.set_name('back')
        self.win.set_decorated(False)
        self.win.set_title('MirrorArch')
        self.win.connect('delete-event',lambda *_:True)
        self.win.connect('key-press-event',self.key)
        self.screen=Gdk.Screen.get_default()
        self.width,self.height=self.screen.get_width(),self.screen.get_height()
        if preview:self.width,self.height=1180,780
        self.win.set_default_size(self.width,self.height)
        if not preview:self.win.move(0,0);self.win.fullscreen()
        bg=box(True,0,'shade')
        self.current=self.editing=None
        if preview:self.win.add(bg)
        else:self.cursor_overlay(bg)
        shell=put(bg,box(False,0,'outer'),True)
        shell.set_halign(G.Align.CENTER)
        shell.set_valign(G.Align.CENTER)
        shell.set_size_request(min(1010,self.width-32),min(680,self.height-26))
        rail=put(shell,box(True,9,'rail'))
        rail.set_size_request(212,-1)
        top=put(rail,box(False,10))
        self.shell=put(top,G.EventBox())
        self.shell.set_can_focus(False)
        self.shell.set_name('dismiss')
        self.shell.add(label('×','cross'))
        self.shell.connect('button-press-event',self.close_click)
        put(top,label('◈  MirrorArch','logo'))
        put(rail,label('    ARCH LINUX   /   64 BIT','small'))
        spacer=put(rail,box());spacer.set_size_request(-1,20)
        self.steps=[]
        for i,t in enumerate(['Welcome','Network','Disk','Settings','Review','Install']):
            self.steps.append(put(rail,label(f'{i+1:02}    {t}','step')))
        put(rail,box(),True)
        self.guide='Arrows   ·   Move     Enter   ·   Select or edit'
        put(rail,label('Click × to exit','small'))
        body=put(shell,box(True,11,'body'),True)
        self.tag=put(body,label('','kicker'))
        self.title=put(body,label('','title'))
        self.desc=put(body,label('','sub',True))
        scroll=put(body,G.ScrolledWindow(),True)
        scroll.set_policy(G.PolicyType.NEVER,G.PolicyType.AUTOMATIC)
        scroll.set_name('scroll')
        self.content=box(True,12)
        scroll.add(self.content)
        self.scroll=scroll
        self.warn=put(body,label('','warning',True))
        put(body,G.Separator(orientation=H)).set_name('rule')
        self.nav=put(body,box(False))
        self.help=label(self.guide,'controls')
        self.win.connect('set-focus',self.focus_changed)
        self.page=0
        self.repair=True
        self.busy=False
        self.size=50
        self.login=''
        self.user=None
        self.power=0
        self.selected_disk=0
        self.selected_region=0
        self.network='Offline'
        self.show(0)
    def close_click(self,w,event):
        if not self.busy and event.button==1 and event.type==Gdk.EventType.BUTTON_PRESS:
            G.main_quit()
        return True
    def cursor_overlay(self,bg):
        # Draw inside the live wizard, independently of the GPU cursor plane.
        overlay=G.Overlay()
        self.win.add(overlay)
        overlay.add(bg)
        canvas=G.DrawingArea()
        canvas.set_has_window(False)
        canvas.set_halign(G.Align.FILL)
        canvas.set_valign(G.Align.FILL)
        overlay.add_overlay(canvas)
        overlay.set_overlay_pass_through(canvas,True)
        point=[-64,-64]
        def paint(_,cr):
            cr.save()
            cr.translate(*point)
            cr.move_to(1,1)
            for x,y in [(3,31),(10,24),(16,37),(22,34),(16,21),(27,21)]:
                cr.line_to(x,y)
            cr.close_path()
            cr.set_source_rgb(.95,.99,1)
            cr.fill_preserve()
            cr.set_line_join(1)
            cr.set_line_width(2.5)
            cr.set_source_rgb(.03,.09,.18)
            cr.stroke()
            cr.restore()
        canvas.connect('draw',paint)
        def update():
            window=self.win.get_window()
            if not window:return True
            pointer=window.get_display().get_default_seat().get_pointer()
            _,x,y,_=window.get_device_position(pointer)
            if point!=[x,y]:
                for a,b in (point,(x,y)):
                    canvas.queue_draw_area(a-2,b-2,34,44)
                point[:]=[x,y]
            return True
        def hide_native(w):
            w.get_window().set_cursor(Gdk.Cursor.new_for_display(w.get_display(),Gdk.CursorType.BLANK_CURSOR))
        self.win.connect('realize',hide_native)
        GLib.timeout_add(16,update)
    def controls(self):
        def visit(w):
            if not w.get_visible() or not w.is_sensitive():return
            if isinstance(w,(G.Button,G.Entry,G.ComboBox)):
                yield w
            elif isinstance(w,G.Container):
                for child in w.get_children():yield from visit(child)
        return [*visit(self.content),*visit(self.nav)]
    def focus_changed(self,win,child):
        while child and child not in self.controls():
            child=child.get_parent()
        if child==self.current:return
        if self.editing:self.finish()
        if self.current:self.current.get_style_context().remove_class('picked')
        self.current=child
        if child:child.get_style_context().add_class('picked')
    def focus(self,w):
        w.grab_focus()
        self.focus_changed(self.win,w)
        if w.is_ancestor(self.content):
            self.content.set_focus_vadjustment(self.scroll.get_vadjustment())
    def edit(self,w):
        if self.editing==w:return
        self.focus(w)
        self.editing=w
        self.saved=w.get_active() if isinstance(w,G.ComboBox) else w.get_text()
        w.get_style_context().add_class('editing')
        if isinstance(w,G.Entry):
            w.set_editable(True)
            w.select_region(0,-1)
        self.help.set_text('Editing   ·   Enter to save   ·   Esc to cancel')
    def finish(self,cancel=False):
        w=self.editing
        if not w:return
        self.editing=None
        if cancel:
            if isinstance(w,G.ComboBox):w.set_active(self.saved)
            else:w.set_text(self.saved)
        self.saved=None
        if isinstance(w,G.SpinButton):w.update()
        if isinstance(w,G.Entry):
            w.set_editable(False)
            w.select_region(0,0)
        w.get_style_context().remove_class('editing')
        self.help.set_text(self.guide)
    def key(self,w,e):
        key=e.keyval
        if self.busy:return True
        if key==Gdk.KEY_Escape:
            self.finish(True)
            return True
        enter=key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter)
        field=self.editing
        if field:
            if enter:
                self.finish()
                return True
            if isinstance(field,G.ComboBox) and key in (Gdk.KEY_Up,Gdk.KEY_Down,Gdk.KEY_Left,Gdk.KEY_Right):
                step=1 if key in (Gdk.KEY_Down,Gdk.KEY_Right) else -1
                field.set_active(max(0,min(len(field.get_model())-1,field.get_active()+step)))
                return True
            if key not in (Gdk.KEY_Tab,Gdk.KEY_ISO_Left_Tab):return False
            self.finish()
        items=self.controls()
        if not items:return False
        if key in (Gdk.KEY_Left,Gdk.KEY_Up,Gdk.KEY_Right,Gdk.KEY_Down,Gdk.KEY_Tab,Gdk.KEY_ISO_Left_Tab):
            step=-1 if key in (Gdk.KEY_Left,Gdk.KEY_Up,Gdk.KEY_ISO_Left_Tab) else 1
            pos=items.index(self.current) if self.current in items else -1
            self.focus(items[(pos+step)%len(items)])
            return True
        if enter or key==Gdk.KEY_space:
            if self.current in items:
                if isinstance(self.current,G.Button):self.current.clicked()
                else:self.edit(self.current)
            return True
        if e.state & Gdk.ModifierType.MOD1_MASK and key==Gdk.KEY_n and self.page<4:
            self.next()
            return True
        return isinstance(self.current,(G.ComboBox,G.SpinButton))
    def show(self,n):
        self.finish()
        self.win.set_focus(None)
        self.page=n
        clear(self.content);clear(self.nav)
        self.scroll.get_vadjustment().set_value(0)
        self.warn.set_text('')
        for i,w in enumerate(self.steps):w.set_name('active' if i==n else 'step')
        self.tag.set_text(f'STEP  {n+1}  /  6')
        self.title.set_text(['Welcome to MirrorArch','Network connection','Disk layout','System settings','Review your choices','Preparing your system'][n])
        self.desc.set_text(['Choose an option. All packages are on the USB drive.','Wi-Fi is only used during installation. You can skip this step.',
            'Select the MirrorArch partition. Your files and disk layout will be preserved.' if self.repair else 'The existing FAT32 EFI partition will be kept. Space left after / goes to /home.',
            'Sign in through SDDM. ZRAM uses system memory.' if self.repair else 'Create an administrator with sudo access. Use Latin characters for the password.',
            'Check the disk and selected action before continuing.','Keep the USB drive connected until the process finishes.'][n])
        if n and n<5:put(self.nav,btn('Back',lambda:self.show(n-1)))
        if n<5:put(self.nav,self.help,True)
        else:put(self.nav,box(),True)
        self.go=put(self.nav,btn(['Next','Continue','Next','Review','Update' if self.repair else 'Install','Please wait…'][n],self.next,'danger' if n==4 and not self.repair else 'go'))
        try:[self.start,self.wifi,self.disk,self.settings,self.review,self.execute][n]()
        except Exception as ex:self.warn.set_text(str(ex));self.go.set_sensitive(False)
        self.win.show_all()
        items=self.controls()
        for item in items:
            if isinstance(item,G.Entry) and not isinstance(item,G.SpinButton):
                item.set_editable(False)
                item.connect('button-press-event',lambda w,e:self.edit(w) if e.button==1 else False)
        if items:self.focus(items[int(n==0 and not self.repair)])
    def start(self):
        for repair,title,desc in [(True,'Update MirrorArch','Update Waybar, MirrorGallery, animations and SDDM. Keep your files, password and disk layout.'),(False,'New installation','Create separate / and /home partitions. Use free space or erase a selected Linux partition.')]:
            card=G.Button()
            card.set_name('chosen' if self.repair==repair else 'choice')
            row=box(False,16)
            put(row,label('◉' if self.repair==repair else '○','accent'))
            col=put(row,box(True,6),True)
            put(col,label(title,'choiceTitle'));put(col,label(desc,'sub',True))
            card.add(row)
            card.connect('clicked',lambda _,r=repair:self.select(r))
            put(self.content,card)
        put(self.content,label('MirrorGallery    ·    Hyprland    ·    Waybar    ·    Kitty    ·    Fish    ·    SDDM','small'))
    def select(self,r):
        self.repair=r;self.selected_region=0;self.show(0);self.focus(self.go)
    def wifi(self):
        put(self.content,label('Wi-Fi','choiceTitle'))
        row=put(self.content,box(False))
        ssids=put(row,combo([]),True)
        password=put(self.content,entry('Wi-Fi password',True))
        state=put(self.content,label(self.network,'sub',True))
        def task(fn,done):
            scan.set_sensitive(False);join.set_sensitive(False)
            def worker():
                try:GLib.idle_add(finish,fn(),None)
                except Exception as ex:GLib.idle_add(finish,None,str(ex))
            def finish(result,error):
                scan.set_sensitive(True)
                if error:state.set_text(error)
                else:done(result)
                join.set_sensitive(ssids.get_active()>=0)
                return False
            threading.Thread(target=worker,daemon=True).start()
        def refresh():
            def done(res):
                self.adapter,nets=res
                ssids.remove_all()
                for name,_ in nets:ssids.append_text(name)
                if nets:ssids.set_active(0)
                state.set_text('Select a network or continue offline.' if nets else 'No networks found. You can continue offline.')
            state.set_text('Scanning for networks…')
            task(actions.scan,done)
        def connect():
            name=ssids.get_active_text()
            secret=password.get_text();password.set_text('')
            def done(_):
                self.network='Connected to '+name
                state.set_text(self.network)
            state.set_text('Connecting…')
            task(lambda:actions.connect(self.adapter,name,secret),done)
        scan=put(row,btn('Scan for networks',refresh))
        join=put(self.content,btn('Connect',connect));join.set_sensitive(False)
        if not preview:refresh()
    def disk(self):
        devices=m.inventory() if not preview else []
        if not devices:raise ValueError('No internal disks available. Check that their partitions are unmounted.')
        pick=put(self.content,combo([m.label(d) for d in devices]))
        pick.set_active(min(self.selected_disk,len(devices)-1))
        inner=put(self.content,box(True,10))
        def change(*args):
            clear(inner);self.go.set_sensitive(False);self.warn.set_text('')
            self.selected_disk=pick.get_active()
            self.d=d=devices[self.selected_disk]
            try:
                existing=d.get('children',[])
                put(inner,label('   ·   '.join(f"{Path(p['name']).name}   {p['fstype'] or '—'}   {p['size']/l.Gi:.2f} GiB" for p in existing) or 'Empty disk','small',True))
                if self.repair:
                    self.parts=[p for p in existing if p['parttype']==m.LINUX and p['fstype']=='ext4' and p['partuuid'] and not p['ro']]
                    l.check(self.parts,'No MirrorArch ext4 partition found. Choose a new installation for an empty disk.')
                    self.area=put(inner,combo(list(map(m.label,self.parts))))
                    put(inner,label('Settings will be backed up in /root. The size of / will stay the same.','accent',True))
                    self.go.set_sensitive(True)
                else:
                    self.t=t=l.table(d);self.parts=l.regions(d,t)
                    l.check(self.parts,'No continuous region of at least 22 GiB. Windows is unchanged.')
                    self.area=put(inner,combo([('Erase '+p[2] if p[2] else 'Free space')+f"    ·    {p[1]*t['sectorsize']/l.Gi:.2f} GiB" for p in self.parts]))
                    row=put(inner,box(False))
                    put(row,label('Root partition /  (GiB)'),True)
                    self.spin=put(row,G.SpinButton.new_with_range(20,99999,1))
                    self.spin.set_numeric(True)
                    self.spin.set_editable(False)
                    self.spin.connect('button-press-event',lambda w,e:self.edit(w) if e.button==1 else False)
                    self.spin.set_value(self.size)
                    card=put(inner,box(True,9,'card'))
                    self.summary=put(card,label('','accent',True))
                    self.bar=put(card,G.DrawingArea());self.bar.set_size_request(-1,12)
                    self.bar.connect('draw',self.drawbar)
                    self.note=put(card,label('','small',True))
                    self.spin.connect('value-changed',self.recalc)
                    self.area.connect('changed',self.recalc)
                    self.recalc()
                self.area.set_active(min(len(self.parts)-1,self.selected_region))
            except Exception as ex:self.warn.set_text(str(ex))
            inner.show_all()
        pick.connect('changed',change)
        change()
    def drawbar(self,w,cr):
        width=w.get_allocated_width()
        cut=width*getattr(self,'fraction',0)
        for x,y,color in [(0,cut,(.42,.68,1)),(cut+2,width-cut-2,(.34,.81,.7))]:
            cr.set_source_rgb(*color);cr.rectangle(x,0,max(0,y),12);cr.fill()
    def recalc(self,*args):
        self.size=self.spin.get_value_as_int()
        i=self.area.get_active()
        self.go.set_sensitive(False)
        self.fraction=0
        try:
            region=self.parts[i]
            self.q=q=l.plan(self.d,self.t,region,self.size,Path('/sys/firmware/efi').is_dir())
            self.fraction=q['root']/(q['root']+q['home'])
            self.summary.set_text(self.sizes())
            self.note.set_text(self.bootinfo()+'     ·     ZRAM  4 GiB')
            self.warn.set_text('All files on '+q['old']+' will be erased. Choose Update to keep your files.' if q['old'] else '')
            self.go.set_sensitive(True)
        except ValueError as ex:
            self.warn.set_text(str(ex));self.summary.set_text('Reduce the size of /');self.note.set_text('')
        self.bar.queue_draw()
    def sizes(self):
        return f"/   {self.size} GiB     ·     /home   {self.q['home']*self.q['sector']/l.Gi:.2f} GiB"
    def bootinfo(self):
        q=self.q
        return ('EFI  '+q['esp']+'  •  keep' if q['esp'] else 'EFI  100 MiB  •  create') if q['efi'] else 'BIOS  •  replace bootloader'
    def settings(self):
        if not self.repair:
            self.name=put(self.content,entry('Username'))
            self.name.set_text(self.login)
            row=put(self.content,box(False))
            self.p1=put(row,entry('Password',True),True)
            self.p2=put(row,entry('Confirm password',True),True)

        put(self.content,label('CPU mode','choiceTitle'))
        self.cpu=put(self.content,combo(['HLT   ·   no deep C-states','C0 polling   ·   all cores active']))
        self.cpu.set_active(self.power)
        put(self.content,label('Performance profile  ·  4 GiB ZRAM  ·  Sleep disabled','accent',True))
        put(self.content,label('Closing the lid keeps the laptop running. C0 increases heat. Avoid it with a faulty VRM.','warning',True))
    def review(self):
        card=put(self.content,box(True,9,'card'))
        put(card,label('Update without formatting' if self.repair else 'New installation','choiceTitle'))
        put(card,label(m.label(self.d),'small',True))
        if self.repair:
            self.token='REPAIR '+self.part['name']
            put(card,label('Existing system   '+self.part['name'],'accent'))
        else:
            self.token=self.q['token']
            put(card,label(self.sizes(),'accent'))
            put(card,label(self.bootinfo(),'sub'))
            if self.q['old']:put(card,label('All data will be erased on '+self.q['old'],'warning'))
            put(card,label('Administrator   '+self.user[0],'sub'))
        put(card,label(('C0 polling' if self.power else 'HLT')+'   ·   ZRAM 4 GiB   ·   SDDM','sub'))
        put(self.content,label('Type the phrase to confirm','sub'))
        put(self.content,label(self.token,'code'))
        self.confirm=put(self.content,entry('Enter the full phrase'))

    def next(self):
        if self.busy or not self.go.get_sensitive():return
        try:
            if self.page==2:
                self.selected_region=self.area.get_active()
                l.check(self.selected_region>=0,'Select a region.')
                self.part=self.parts[self.selected_region]
            if self.page==3:
                self.power=self.cpu.get_active()
                if not self.repair:
                    self.login=self.name.get_text().strip()
                    l.check(re.fullmatch('[a-z][a-z0-9_-]{0,30}',self.login) and sp.run(['id',self.login],capture_output=True).returncode!=0 and self.login not in ('sddm','avahi','git','polkitd','nm-openvpn','colord','rtkit','usbmux','geoclue'),'Choose an available username in lowercase Latin letters.')
                    secret=self.p1.get_text()
                    l.check(secret and secret==self.p2.get_text(),'Passwords are empty or do not match.')
                    self.user=[self.login,m.run('openssl','passwd','-6','-stdin',input=secret+'\n',stdout=sp.PIPE).stdout.strip()]
                    self.p1.set_text('');self.p2.set_text('')
            if self.page==4:
                l.check(self.confirm.get_text()==self.token and not preview,'Check the confirmation phrase.')
            if self.page==5:
                sp.Popen(['systemctl','reboot']);return
            self.show(self.page+1)
        except Exception as ex:self.warn.set_text(str(ex))
    def execute(self):
        self.busy=True;self.shell.set_sensitive(False);self.go.set_sensitive(False)
        card=put(self.content,box(True,15,'card'))
        msg=put(card,label('Checking disk…','choiceTitle',True))
        bar=put(card,G.ProgressBar())
        detail=put(card,label('','small',True))
        bar.set_pulse_step(.04)
        def tick():
            if self.busy:bar.pulse()
            return self.busy
        GLib.timeout_add(110,tick)
        req=dict(mode='repair' if self.repair else 'install',disk=self.d,token=self.token,opts='cpuidle.off=1 idle='+('poll' if self.power else 'halt')+' consoleblank=0')
        if self.repair:req.update(part=self.part)
        else:req.update(region=self.part,table=self.t,user=self.user,size=self.size)
        def done(success,last):
            self.busy=False;self.shell.set_sensitive(True)
            bar.set_fraction(1 if success else 0)
            self.title.set_text('Done' if success else 'Operation stopped')
            self.desc.set_text('Remove the USB drive when the screen turns off.' if success else 'Log saved to /run/mirror-install.log')
            msg.set_text('You can now restart your computer.' if success else 'Check the message')
            detail.set_text('Sign in through SDDM with your password.' if success else last)
            if success:self.go.set_label('Restart');self.go.set_sensitive(True)
            else:
                clear(self.nav);put(self.nav,btn('Go back',lambda:self.show(0)));self.nav.show_all()
            self.focus(self.controls()[-1])
            return False
        def worker():
            try:
                with open('/run/mirror-install.log','w') as log:
                    os.fchmod(log.fileno(),0o600)
                    p=sp.Popen([sys.executable,'-Bu',str(BASE/'actions.py')],text=True,stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.STDOUT,errors='replace')
                    json.dump(req,p.stdin);p.stdin.close()
                    last='';stamp=0
                    for line in p.stdout:
                        log.write(line)
                        if not line.strip():continue
                        last=m.clean(line)[-200:]
                        if time.monotonic()-stamp>.2:
                            GLib.idle_add(hint,detail,last[:98]);stamp=time.monotonic()
                        for key,status in [('Creating','Creating the system'),('Installing','Installing'),('installing','Installing packages'),('grub','Bootloader'),('Generating locales','System languages')]:
                            if key in last:GLib.idle_add(hint,msg,status)
                    GLib.idle_add(done,p.wait()==0,last)
            except Exception as ex:GLib.idle_add(done,False,str(ex))
        threading.Thread(target=worker,daemon=False).start()

if __name__=='__main__':
    if not preview and (BASE!=Path('/run/archiso/bootmnt/mirror') or not BASE.parent.is_mount()):sys.exit(1)
    w=Wizard()
    if preview:
        def shot():
            win=w.win.get_window()
            Gdk.pixbuf_get_from_window(win,0,0,win.get_width(),win.get_height()).savev(str(BASE.parent/'build/wizard-preview.png'),'png',[],[])
            G.main_quit()
            return False
        GLib.timeout_add(900,shot)
    G.main()

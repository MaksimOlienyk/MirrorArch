"""Waybar device controls. Blocking operations run outside GTK's main loop."""
import json
from pathlib import Path
import os
import re
import subprocess
from dataclasses import dataclass
from time import monotonic

from gi.repository import Gio, GLib, Gtk, Pango

NM = 'org.freedesktop.NetworkManager'
ROOT = '/org/freedesktop/NetworkManager'
BLUEZ = 'org.bluez'
V = GLib.Variant


def command(*args, timeout=5):
    result = subprocess.run(args, text=True, capture_output=True, check=True,
                            timeout=timeout, env=dict(os.environ, LC_ALL='C'))
    return result.stdout.strip()


def call(bus, service, path, interface, method, args=None, timeout=5):
    return bus.call_sync(service, path, interface, method, args, None,
                         Gio.DBusCallFlags.NONE, timeout * 1000, None).unpack()


@dataclass(frozen=True)
class Network:
    name: str
    ssid: bytes
    security: str
    active: bool
    signal: int
    device: str
    access_point: str
    profile: str


def wifi_state(bus):
    if command('nmcli', 'radio', 'wifi') != 'enabled':
        return False, []
    profiles = {}
    settings = NM + '.Settings'
    paths, = call(bus, NM, ROOT+'/Settings', settings, 'ListConnections')
    for path in paths:
        try:
            config, = call(bus, NM, path, settings+'.Connection', 'GetSettings')
        except GLib.Error:
            continue
        radio = config.get('802-11-wireless')
        if radio:
            key = config.get('802-11-wireless-security', {}).get('key-mgmt', '')
            profiles[bytes(radio['ssid']), key] = path
    fields = 'ACTIVE,SIGNAL,SECURITY,DEVICE,DBUS-PATH,SSID-HEX'
    data = command('nmcli', '-t', '-e', 'no', '-f', fields,
                   'device', 'wifi', 'list', '--rescan', 'no')
    best = {}
    for line in data.splitlines():
        active, strength, security, device, ap, raw = line.split(':', 5)
        if not raw or raw == '--':
            continue
        ssid = bytes.fromhex(raw)
        name = ssid.decode(errors='replace').replace('\0', '').strip()
        if not name:
            continue
        security = security.replace('--', '')
        keys = wifi_keys(security)
        profile = next((profiles[ssid,k] for k in keys if (ssid,k) in profiles), '')
        net = Network(name, ssid, security, active == 'yes', int(strength), device, ap, profile)
        key = (ssid, security)
        old = best.get(key)
        if not old or (net.active, net.signal) > (old.active, old.signal):
            best[key] = net
    return True, sorted(best.values(), key=lambda n: (not n.active, -n.signal, n.name))


def wifi_keys(security):
    if '802.1X' in security: return ['wpa-eap', 'ieee8021x']
    if 'OWE' in security: return ['owe']
    if 'WEP' in security: return ['none']
    if 'WPA3' in security: return ['sae', 'wpa-psk'] if 'WPA2' in security else ['sae']
    return ['wpa-psk'] if security else ['']


def wifi_connect(bus, net, secret):
    if net.active:
        command('nmcli', '-w', '10', 'device', 'disconnect', net.device, timeout=13)
        return
    device, = call(bus, NM, ROOT, NM, 'GetDeviceByIpIface', V('(s)', (net.device,)))
    if net.profile:
        args = V('(ooo)', (net.profile, device, net.access_point))
        active, = call(bus, NM, ROOT, NM, 'ActivateConnection', args, 15)
    else:
        config = {'802-11-wireless': {'ssid': V('ay', net.ssid)},
                  'connection': {'permissions': V('as', ['user:'+GLib.get_user_name()+':'])}}
        key = wifi_keys(net.security)[0]
        if key:
            props = {'key-mgmt': V('s', key)}
            if key != 'owe':
                props['psk'] = V('s', secret)
            config['802-11-wireless-security'] = props
        args = V('(a{sa{sv}}oo)', (config, device, net.access_point))
        _, active = call(bus, NM, ROOT, NM, 'AddAndActivateConnection', args, 15)
    # Activation is asynchronous. Report success only after NetworkManager confirms it.
    until = monotonic()+35
    while monotonic() < until:
        state, = call(bus, NM, active, 'org.freedesktop.DBus.Properties', 'Get',
                      V('(ss)', (NM+'.Connection.Active', 'State')))
        if state == 2: return
        if state in (3, 4): break
        GLib.usleep(400000)
    raise RuntimeError('activation failed')


@dataclass(frozen=True)
class Peripheral:
    path: str
    name: str
    paired: bool
    connected: bool
    icon: str
    battery: int | None


def bluetooth_state(bus):
    objects, = call(bus, BLUEZ, '/', 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')
    adapters = [(path, obj['org.bluez.Adapter1']) for path,obj in objects.items()
                if 'org.bluez.Adapter1' in obj]
    if not adapters:
        raise RuntimeError('no adapter')
    path, adapter = max(adapters, key=lambda a: a[1].get('Powered', False))
    devices = []
    for key, obj in objects.items():
        info = obj.get('org.bluez.Device1')
        if not info or info.get('Adapter') != path: continue
        if not (info.get('Connected') or info.get('Paired') or 'RSSI' in info): continue
        devices.append(Peripheral(key, info.get('Alias') or info['Address'],
            info.get('Paired', False), info.get('Connected', False),
            info.get('Icon','bluetooth'), obj.get('org.bluez.Battery1',{}).get('Percentage')))
    return path, adapter['Powered'], sorted(devices, key=lambda x:(not x.connected,not x.paired,x.name))


def set_bluetooth_power(bus, adapter, enabled):
    call(bus, BLUEZ, adapter, 'org.freedesktop.DBus.Properties', 'Set',
         V('(ssv)', ('org.bluez.Adapter1','Powered',V('b',enabled))))


def dock_bluetooth(toggle=False):
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    adapter, powered, _ = bluetooth_state(bus)
    if toggle:
        set_bluetooth_power(bus, adapter, not powered)
        _, powered, _ = bluetooth_state(bus)
    return powered


def bluetooth_link(bus, device):
    if not device.connected and not device.paired:
        call(bus, BLUEZ, device.path, 'org.bluez.Device1', 'Pair', timeout=70)
        props, = call(bus, BLUEZ, device.path,'org.freedesktop.DBus.Properties',
                      'GetAll',V('(s)',('org.bluez.Device1',)))
        if props.get('Connected'): return
    call(bus, BLUEZ, device.path, 'org.bluez.Device1',
         'Disconnect' if device.connected else 'Connect', timeout=35)


@dataclass(frozen=True)
class Audio:
    name: str
    description: str
    port: str
    active: bool
    muted: bool
    volume: int
    unplugged: bool


GATE_FILE = Path.home()/'.config/mirror-gate/threshold'


def gate_id():
    nodes = json.loads(command('pw-dump','mirror.gate.input') or '[]')
    return next((n['id'] for n in nodes if n['info']['props'].get('node.name') == 'mirror.gate.input'),None)


def set_gate(db):
    if db == -81:
        command('systemctl','--user','disable','--now','mirror-gate.service')
        return
    if not -80 <= db <= -1:
        raise ValueError('Invalid gate threshold')
    level = f'{10**(db/20):.9f}'
    node = gate_id()
    if node is not None:
        command('pw-cli','set-param',str(node),'Props',
                '{ params = [ "gate:Open Threshold" '+level+' "gate:Close Threshold" '+level+' ] }')
    tmp = GATE_FILE.with_suffix('.new')
    tmp.write_text(f'{db}\n')
    tmp.replace(GATE_FILE)
    if node is None:
        command('systemctl','--user','enable','--now','mirror-gate.service')


def audio_state():
    result = {}
    for kind in ('sink','source'):
        data = json.loads(command('pactl','-f','json','list',kind+'s'))
        default = command('pactl','get-default-'+kind) if data else ''
        choices = []
        for device in data:
            name = device['name']
            if name == 'mirror.gate':
                continue
            if kind == 'source' and (name.endswith('.monitor') or device['properties'].get('device.class')=='monitor'):
                continue
            volume = max((round(v['value']*100/65536) for v in device['volume'].values()),default=0)
            ports = device.get('ports') or [{}]
            for port in ports:
                desc = device['description']
                product = device['properties'].get('device.product.name','')
                if product and desc.startswith(product+' '):
                    short = desc[len(product)+1:]
                    desc = {'Digital Microphone':'Digital microphone',
                            'Stereo Microphone':'Stereo microphone',
                            'Speaker':'Speakers'}.get(short,short)
                    desc += ' · '+product.removesuffix(' Audio Controller')
                if len(ports)>1: desc = port['description']+' · '+desc
                choices.append(Audio(name,desc,port.get('name',''),name==default and
                    (len(ports)==1 or device.get('active_port')==port.get('name')),device['mute'],
                    volume,port.get('availability')=='not available'))
        result[kind] = choices
    return result


def select_audio(kind, device):
    if device.port:
        command('pactl','set-'+kind+'-port',device.name,device.port)
    command('pactl','set-default-'+kind,device.name)


def style(widget, name):
    widget.get_style_context().add_class(name)
    return widget


def box(vertical=False, spacing=6):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                   spacing=spacing)


def add(parent, child, expand=False):
    parent.pack_start(child, expand, expand, 0)
    return child


def label(text, css='device-name'):
    w = style(Gtk.Label(label=text, xalign=0), css)
    w.set_ellipsize(Pango.EllipsizeMode.END)
    w.set_max_width_chars(34)
    return w


def button(text, callback, css='device-action'):
    b = style(Gtk.Button(label=text), css)
    b.connect('clicked', lambda _: callback())
    return b


def icon(name, size=18):
    image = Gtk.Image.new_from_icon_name(name+'-symbolic', Gtk.IconSize.BUTTON)
    image.set_pixel_size(size)
    return image


def symbol(name, title, callback, css='device-action'):
    w = button('', callback, css)
    w.set_image(icon(name))
    w.set_always_show_image(True)
    w.get_accessible().set_name(title)
    w.set_tooltip_text(title)
    return w


def empty(container):
    for item in container.get_children():
        item.destroy()


def scrolled(parent, height):
    window = add(parent, style(Gtk.ScrolledWindow(), 'device-scroll'), height is None)
    window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    if height is not None:
        window.set_propagate_natural_height(True)
        window.set_max_content_height(height)
    rows = box(True, 3)
    window.add(rows)
    return rows


def choice(parent, name, detail, glyph, active, action, callback):
    b = add(parent, style(Gtk.Button(), 'device-row'))
    row = box(False, 9)
    b.add(row)
    if active: style(b, 'selected')
    add(row, icon(glyph))
    stack = add(row, box(True, 1), True)
    add(stack, label(name))
    b.get_accessible().set_name(name)
    if detail: add(stack, label(detail, 'device-meta'))
    if action:
        add(row, style(Gtk.Label(label=action), 'device-tag'))
    elif active:
        add(row, icon('object-select', 17))
    b.connect('clicked', lambda _: callback())
    return b


class Controls:
    """Mixin for the existing GTK layer-shell window and pointer tracking."""
    def setup(self, executor, settings):
        self.worker = executor
        self.settings = settings
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM) if self.kind != 'audio' else None
        self.busy = self.reading = self.editing = False
        self.scanning = None
        self.scan_end = 0
        self.seen = {}
        self.previous = None
        self.revision = 0
        self.level_timers = {}
        self.agent = None
        self.dialog = None
        self.rebuild = False
        self.powered = False
        title = self.card.get_children()[0]
        self.card.remove(title)
        header = add(self.card, box(False, 8))
        add(header, title, True)
        if self.kind != 'audio':
            self.scan = add(header, button('Scan', self.scan_now))
            self.scan.set_sensitive(False)
            self.switch = add(header, Gtk.Switch(valign=Gtk.Align.CENTER, sensitive=False))
            self.switch.get_accessible().set_name(title.get_text())
            self.switch.connect('state-set', self.power)
        else:
            add(header, symbol('view-refresh', 'Refresh devices', self.refresh_devices))
        self.notice = add(self.card, label('Checking status…','device-meta'))
        self.notice.set_no_show_all(True)
        self.notice.set_line_wrap(True)
        self.notice.set_ellipsize(Pango.EllipsizeMode.NONE)
        self.notice.show()
        self.body = add(self.card, box(True, 6), hasattr(self, "dock"))
        self.form = add(self.card, box(True))
        self.form.set_no_show_all(True)
        add(self.card, button('Advanced settings',self.open_preferences,'device-footer'))
        self.connect('destroy', self.dispose_controls)
        self.poll = GLib.timeout_add(1500, self.refresh_devices)
        self.refresh_devices()

    def message(self, text):
        self.notice.set_text(text)
        self.notice.set_visible(bool(text))

    def background(self, fn, done):
        future = self.worker.submit(fn)
        def deliver():
            if not self.closed:
                done(future)
            return False
        future.add_done_callback(lambda _: GLib.idle_add(deliver))

    def refresh_devices(self):
        if self.closed: return False
        if self.reading or self.busy or self.editing or self.level_timers: return True
        rev = self.revision
        self.reading = True
        def receive(future):
            self.reading = False
            if self.busy or self.editing or rev != self.revision: return
            if future.exception():
                self.message('Devices unavailable. Check settings.')
                self.rebuild = True
                return
            data = future.result()
            if data != self.previous or self.rebuild:
                if self.previous is None or self.rebuild: self.message('')
                self.rebuild = False
                self.previous = data
                self.render(data)
        read = {'wifi':lambda: wifi_state(self.bus), 'bluetooth':lambda: bluetooth_state(self.bus),
                'audio':audio_state}[self.kind]
        self.background(read, receive)
        return True

    def perform(self, fn, progress, failure, after=None):
        if self.busy: return
        self.revision += 1
        self.busy = True
        self.message(progress)
        self.body.set_sensitive(False)
        if self.kind != 'audio':
            self.switch.set_sensitive(False)
            self.scan.set_sensitive(False)
        def finish(job):
            self.busy = False
            self.body.set_sensitive(True)
            if self.kind != 'audio':
                self.switch.set_sensitive(True)
                self.scan.set_sensitive(self.powered and not self.scanning)
            error = job.exception()
            self.message(failure if error else '')
            if after: after(error)
            self.refresh_devices()
        self.background(fn,finish)

    def power(self, switch, enabled):
        if enabled == self.powered: return False
        if self.busy: return True
        self.clear_form()
        if not enabled: self.end_scan()
        def change():
            if self.kind=='wifi':
                command('nmcli','radio','wifi','on' if enabled else 'off')
            else:
                set_bluetooth_power(self.bus, self.adapter, enabled)
        self.perform(change, 'Switching…','Could not switch the adapter.')
        return True

    def scan_now(self):
        if self.busy or self.scanning: return
        self.clear_form()
        self.seen.clear()
        self.scan.set_label('Scanning…')
        def finished(error):
            if error or self.kind=='wifi':
                self.scan.set_label('Scan')
                return
            self.scanning = self.adapter
            self.scan.set_sensitive(False)
            self.scan_end = GLib.timeout_add_seconds(12,self.end_scan)
        def start():
            if self.kind=='wifi':
                command('nmcli','-w','12','device','wifi','rescan', timeout=15)
                GLib.usleep(1800000)
            else:
                call(self.bus,BLUEZ,self.adapter,'org.bluez.Adapter1','StartDiscovery')
                if self.closed:
                    call(self.bus,BLUEZ,self.adapter,'org.bluez.Adapter1','StopDiscovery')
        self.perform(start,'Scanning…','Could not start a scan. Try again.',finished)

    def end_scan(self):
        if self.scan_end:
            GLib.source_remove(self.scan_end)
            self.scan_end = 0
        if self.scanning:
            self.bus.call(BLUEZ,self.scanning,'org.bluez.Adapter1','StopDiscovery',
                          None,None,Gio.DBusCallFlags.NONE,3000,None,None,None)
            self.scanning = None
            if not self.closed:
                self.scan.set_label('Scan')
                self.scan.set_sensitive(self.powered)
        return False

    def render(self, data):
        if self.kind=='audio':
            self.render_audio(data)
            return
        if self.kind=='bluetooth':
            self.adapter, self.powered, entries = data
            if hasattr(self, 'dock') and not self.dock.bt_pending:
                self.dock.show_bluetooth_power(self.powered)
            if not self.powered: self.seen.clear()
            for d in entries:
                if d.paired or d.connected: self.seen.pop(d.path,None)
                else: self.seen[d.path]=d
            entries=[d for d in entries if d.paired or d.connected]+list(self.seen.values())
        else:
            self.powered, entries = data
        self.switch.set_active(self.powered)
        self.switch.set_state(self.powered)
        self.switch.set_sensitive(True)
        self.scan.set_sensitive(self.powered and not self.scanning)
        old = getattr(self,'rows',None)
        pos = old.get_parent().get_vadjustment().get_value() if old is not None else 0
        empty(self.body)
        self.rows = None
        if not self.powered:
            text = 'Turn on the adapter to scan.'
            add(self.body, label(text,'device-meta'),hasattr(self,"dock"))
        elif not entries:
            add(self.body, label('Select Scan to find devices.','device-meta'),hasattr(self,"dock"))
        else:
            self.rows = scrolled(self.body, None if hasattr(self,"dock") else 292)
            for d in entries:
                if self.kind=='wifi':
                    detail = f'{d.signal}%  ·  {d.security or "Open"}'
                    if d.profile and not d.active: detail += '  ·  Saved'
                    bars = ('weak','ok','good','excellent')[min(3,d.signal//25)]
                    choice(self.rows,d.name,detail,'network-wireless-signal-'+bars,d.active,
                           'Disconnect' if d.active else 'Connect',lambda n=d:self.join(n))
                else:
                    detail = 'Connected' if d.connected else 'Saved' if d.paired else 'New device'
                    if d.battery is not None: detail += f'  ·  {d.battery}%'
                    glyph = d.icon if Gtk.IconTheme.get_default().has_icon(d.icon+'-symbolic') else 'bluetooth'
                    choice(self.rows,d.name,detail,glyph,d.connected,
                           'Disconnect' if d.connected else 'Connect' if d.paired else 'Pair',
                           lambda device=d:self.link(device))
        self.body.show_all()
        if self.rows and pos:
            adj = self.rows.get_parent().get_vadjustment()
            GLib.idle_add(adj.set_value,pos)

    def clear_form(self):
        self.editing = False
        empty(self.form)
        self.form.hide()
        self.body.show()

    def prompt(self, title, hint, accept, cancel, secret=False):
        self.editing = True
        self.body.hide()
        empty(self.form)
        add(self.form,label('Wi-Fi password  ·  '+title if secret else title))
        entry = None
        if hint:
            entry = add(self.form,Gtk.Entry(placeholder_text=hint,visibility=not secret))
            if secret:
                entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
                entry.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY,'view-reveal-symbolic')
                entry.connect('icon-release', lambda w,*_:w.set_visibility(not w.get_visibility()))
        def submit():
            value = entry.get_text() if entry else ''
            if entry and not value: return
            if entry: entry.set_text('')
            self.clear_form()
            accept(value)
        def reject():
            self.clear_form()
            cancel()
        buttons = add(self.form,box())
        add(buttons,button('Cancel',reject),True)
        add(buttons,button('Confirm',submit,'device-primary'),True)
        self.form.set_no_show_all(False)
        self.form.show_all()
        self.form.set_no_show_all(True)
        if entry:
            entry.connect('activate',lambda _:submit())
            entry.grab_focus()

    def join(self, net):
        self.message('')
        def connect(password):
            if password and not (8<=len(password.encode())<=63 or re.fullmatch('[0-9a-fA-F]{64}',password)
                                 or ('WPA3' in net.security and len(password.encode())<=63)):
                self.message('Use 8–63 bytes or 64 hex digits for WPA2.')
                self.prompt(net.name,'Wi-Fi password',connect,lambda:self.message(''),True)
                return
            self.perform(lambda:wifi_connect(self.bus,net,password),
                         'Disconnecting…' if net.active else 'Connecting…',
                         'Connection failed. Check your password or profile in settings.')
        if net.active or net.profile or wifi_keys(net.security)[0] in ('','owe'):
            connect('')
        elif '802.1X' in net.security or 'WEP' in net.security:
            self.message('Set up a profile in advanced settings for this network.')
        else:
            self.prompt(net.name,'Wi-Fi password',connect,lambda:None,True)

    def open_preferences(self):
        try:
            subprocess.Popen([self.settings],start_new_session=True)
        except OSError:
            self.message('Could not open settings.')
            return
        self.destroy()

    def dispose_controls(self,*_):
        GLib.source_remove(self.poll)
        self.end_scan()
        self.release_agent()
        for timer in self.level_timers.values():
            GLib.source_remove(timer)
        if getattr(self,'gate_timer',0):
            GLib.source_remove(self.gate_timer)
            self.flush_gate()
        self.worker.shutdown(wait=False)

    def add_gate(self, section):
        row = add(section,box())
        add(row,label('Noise gate'),True)
        self.gate_label = add(row,label('…','device-meta'))
        self.gate = add(section,Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,-81,-1,1))
        self.gate.set_draw_value(False)
        self.gate.get_accessible().set_name('Noise gate threshold in dBFS, far left disables')
        self.gate.set_sensitive(False)
        self.gate_timer = 0
        def ready(job):
            if job.exception():
                self.gate_label.set_text('Unavailable')
                return
            db = job.result()
            self.gate.set_value(db)
            self.gate_label.set_text('Off' if db == -81 else f'{db} dBFS')
            self.gate.connect('value-changed',self.gate_changed)
            self.gate.set_sensitive(True)
        self.background(lambda:int(GATE_FILE.read_text()) if gate_id() else -81,ready)

    def gate_changed(self, scale):
        db = round(scale.get_value())
        self.gate_label.set_text('Off' if db == -81 else f'{db} dBFS')
        if self.gate_timer:
            GLib.source_remove(self.gate_timer)
        self.gate_timer = GLib.timeout_add(120,self.flush_gate)

    def flush_gate(self):
        self.gate_timer = 0
        db = round(self.gate.get_value())
        def done(job):
            if job.exception():
                self.message('Noise gate unavailable.')
        self.background(lambda:set_gate(db),done)
        return False

    def render_audio(self,data):
        if not hasattr(self,'sections'):
            self.sections = {}
            for kind,title,glyph in [('sink','Audio output','audio-volume-high'),
                                     ('source','Microphone','audio-input-microphone')]:
                section = add(self.body,style(box(True,3),'device-section'))
                header = add(section,box())
                add(header,icon(glyph))
                add(header,label(title),True)
                value = add(header,label('','device-meta'))
                mute = add(header,button('',lambda k=kind:self.mute(k)))
                slider = add(section,Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,0,100,1))
                slider.set_draw_value(False)
                slider.get_accessible().set_name(title)
                slider.connect('value-changed',self.level,kind)
                if kind == 'source' and GATE_FILE.is_file():
                    self.add_gate(section)
                rows = scrolled(section,116)
                self.sections[kind]=(slider,value,mute,rows)
        self.rendering = True
        try:
            for kind,devices in data.items():
                slider,value,mute,rows=self.sections[kind]
                current=next((d for d in devices if d.active),None)
                slider.set_sensitive(bool(current))
                mute.set_sensitive(bool(current))
                mute.set_label('Unmute' if current and current.muted else 'Mute')
                value.set_text(f'{current.volume}%' if current else '—')
                slider.set_value(min(100,current.volume) if current else 0)
                empty(rows)
                if not devices: add(rows,label('No devices','device-meta'))
                for d in devices:
                    cb=lambda k=kind,item=d:self.perform(lambda:select_audio(k,item),
                        'Switching…','Audio device unavailable.')
                    choice(rows,d.description,'Unplugged' if d.unplugged else '',
                        'audio-card' if kind=='sink' else 'audio-input-microphone',d.active,'',cb)
            self.body.show_all()
        finally:
            self.rendering=False

    def mute(self,kind):
        d=next((d for d in self.previous[kind] if d.active),None)
        if d:
            self.perform(lambda:command('pactl','set-'+kind+'-mute',d.name,'toggle'),
                         '', 'Could not change the mute setting.')

    def level(self,slider,kind):
        if self.rendering or self.closed: return
        d=next((d for d in self.previous[kind] if d.active),None)
        if not d:return
        self.revision+=1
        self.sections[kind][1].set_text(f'{round(slider.get_value())}%')
        if kind in self.level_timers: return
        def flush():
            self.level_timers.pop(kind,None)
            percent=f'{round(slider.get_value())}%'
            def done(job):
                if job.exception():
                    self.message('Could not adjust the volume.')
                    self.rebuild=True
            self.background(lambda:command('pactl','set-'+kind+'-volume',d.name,percent),done)
            return False
        self.level_timers[kind]=GLib.timeout_add(65,flush)

    def link(self,device):
        self.end_scan()
        if not device.paired and not device.connected:
            self.register_agent(device)
        self.perform(lambda:bluetooth_link(self.bus,device),
                     'Disconnecting…' if device.connected else 'Connecting…',
                     'Connection failed. Check that the device is in pairing mode.',
                     lambda error:self.release_agent())

    def register_agent(self,device):
        # This agent handles only our own pairing attempt. Never become the default agent.
        path='/ua/local/WaybarQuickPanel/Agent'
        manager='org.bluez.AgentManager1'
        def handle(bus,sender,obj,interface,method,args,reply):
            values=args.unpack()
            if method in ('Cancel','Release'):
                self.reject_pair()
                reply.return_value(None)
                return
            if self.closed or not values or values[0]!=device.path:
                reply.return_dbus_error('org.bluez.Error.Rejected','Wrong device')
                return
            if method in ('DisplayPinCode','DisplayPasskey'):
                code = str(values[1]).zfill(6) if method=='DisplayPasskey' else values[1]
                self.message('Enter this code on the device: '+code)
                reply.return_value(None)
                return
            self.dialog=reply
            title=device.name
            hint=None
            if method=='RequestConfirmation':title=f'Confirm code {values[1]:06d}?'
            elif method in ('RequestPasskey','RequestPinCode'):hint='Enter the device code'
            else:title='Allow connection?'
            def approve(text):
                self.dialog=None
                if method=='RequestPasskey':
                    if not re.fullmatch('[0-9]{1,6}',text):
                        reply.return_dbus_error('org.bluez.Error.Rejected','Invalid passkey')
                        return
                    reply.return_value(V('(u)',(int(text),)))
                elif method=='RequestPinCode':reply.return_value(V('(s)',(text,)))
                else:reply.return_value(None)
            self.prompt(title,hint,approve,self.reject_pair)
        uid=self.bus.register_object(path,AGENT_INFO,handle,None,None)
        try:
            call(self.bus,BLUEZ,'/org/bluez',manager,'RegisterAgent',
                 V('(os)',(path,'KeyboardDisplay')),2)
        except GLib.Error:
            self.bus.unregister_object(uid)
            return
        self.agent=(uid,path)

    def reject_pair(self):
        if self.dialog:
            self.dialog.return_dbus_error('org.bluez.Error.Rejected','Cancelled')
            self.dialog=None
        if not self.closed and self.editing:self.clear_form()

    def release_agent(self):
        self.reject_pair()
        if self.agent:
            uid,path=self.agent
            self.agent=None
            self.bus.call(BLUEZ,'/org/bluez','org.bluez.AgentManager1','UnregisterAgent',
                          V('(o)',(path,)),None,Gio.DBusCallFlags.NONE,3000,None,None,None)
            self.bus.unregister_object(uid)


AGENT_INFO=Gio.DBusNodeInfo.new_for_xml("""<node><interface name="org.bluez.Agent1">
<method name="Release"/><method name="Cancel"/>
<method name="RequestPinCode"><arg type="o"/><arg type="s" direction="out"/></method>
<method name="DisplayPinCode"><arg type="o"/><arg type="s"/></method>
<method name="RequestPasskey"><arg type="o"/><arg type="u" direction="out"/></method>
<method name="DisplayPasskey"><arg type="o"/><arg type="u"/><arg type="q"/></method>
<method name="RequestConfirmation"><arg type="o"/><arg type="u"/></method>
<method name="RequestAuthorization"><arg type="o"/></method>
<method name="AuthorizeService"><arg type="o"/><arg type="s"/></method>
</interface></node>""").interfaces[0]

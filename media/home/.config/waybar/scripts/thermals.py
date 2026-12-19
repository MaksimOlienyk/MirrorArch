"""Live temperatures for the Control Center. Read only while the panel is visible."""
from pathlib import Path
import shutil
import subprocess

SYS = Path('/sys')

def read(file):
    try:
        return file.read_text().strip()
    except OSError:
        return ''

def temperature(sensor):
    try:
        value = int(read(sensor)) / 1000
        if -20 < value < 135:
            return value
    except ValueError:
        pass
    return None

def hottest(values):
    return max((t for t in values if t is not None), default=None)

def readings(directory, labels):
    sources = list(directory.glob('temp*_input'))
    preferred = [s for s in sources if read(s.with_name(s.name.replace('_input','_label'))).lower().startswith(labels)]
    return hottest(temperature(f) for f in preferred or sources[:1])

def cpu_temperature():
    hw = SYS/'class/hwmon'
    temps = [readings(d, ('tctl','package id','tdie','cpu')) for d in hw.glob('hwmon*')
             if read(d/'name') in ('k10temp','zenpower','coretemp','cpu_thermal','cpu_therm','k8temp')]
    cpu = hottest(temps)
    if cpu is not None:
        return cpu
    return hottest(temperature(d/'temp') for d in (SYS/'class/thermal').glob('thermal_zone*')
                   if read(d/'type') in ('x86_pkg_temp','cpu-thermal','cpu_thermal'))

def amd_integrated(pci):
    # KFD reports zero dedicated local memory for integrated AMD GPUs.
    bus,dev = pci.name.split(':')[-2:]
    location = (int(bus,16)<<8) + (int(dev.split('.')[0],16)<<3) + int(dev[-1])
    for path in (SYS/'class/kfd/kfd/topology/nodes').glob('*/properties'):
        data = dict(line.split()[:2] for line in read(path).splitlines() if len(line.split()) >= 2)
        if data.get('location_id') == str(location) and data.get('simd_count','0') != '0':
            return data.get('local_mem_size') == '0'
    return None

def gpus():
    for dev in sorted((SYS/'bus/pci/devices').glob('*')):
        if not read(dev/'class').startswith('0x03'):
            continue
        vendor = read(dev/'vendor')
        if vendor == '0x1002':
            integrated = amd_integrated(dev)
            brand = 'Radeon'
        elif vendor == '0x8086':
            integrated = dev.name.endswith('00:02.0')
            brand = 'Intel'
        elif vendor == '0x10de':
            integrated = False
            brand = 'NVIDIA'
        else:
            integrated, brand = None, 'Graphics'
        title = 'GPU' if integrated is None else ('iGPU' if integrated else 'dGPU')
        yield title, brand, dev

def gpu_temperature(dev, brand):
    if read(dev/'power/runtime_status') == 'suspended':
        return 'Asleep'
    temp = hottest(readings(d, ('edge','gpu','gt')) for d in (dev/'hwmon').glob('hwmon*'))
    if temp is None and brand == 'NVIDIA' and shutil.which('nvidia-smi'):
        try:
            result = subprocess.check_output(['nvidia-smi','-i',dev.name,'--query-gpu=temperature.gpu',
                       '--format=csv,noheader,nounits'],text=True,stderr=subprocess.DEVNULL,timeout=1)
            temp = float(result.strip())
        except (OSError,ValueError,subprocess.SubprocessError):
            pass
    return temp

def temperatures():
    rows = [('CPU',cpu_temperature())]
    for title,brand,dev in gpus():
        rows.append((title,gpu_temperature(dev,brand)))
    return sorted(rows,key=lambda row: {'CPU':0,'iGPU':1}.get(row[0],2))

from concurrent.futures import ThreadPoolExecutor
from gi.repository import GLib, Gtk

def label(text,name):
    widget=Gtk.Label(label=text,xalign=0)
    widget.set_name(name)
    return widget

def box(name,vertical=False,gap=6):
    widget=Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,spacing=gap)
    widget.set_name(name)
    return widget

class ThermalPanel:
    def __init__(self,window,accessory=None,secondary=None):
        self.window=window
        self.worker=ThreadPoolExecutor(max_workers=1)
        self.busy=False
        self.values=[]
        grid=box('control-tiles',gap=8)
        grid.set_homogeneous(True)
        window.card.pack_start(grid,False,False,0)
        actions=box('dock-actions',True,8)
        actions.set_homogeneous(True)
        for widget in (accessory,secondary):
            if widget is not None:
                actions.pack_start(widget,True,True,0)
        if actions.get_children():
            grid.pack_start(actions,True,True,0)
        self.tiles=box('temperature-column',True,8)
        self.tiles.set_homogeneous(True)
        grid.pack_start(self.tiles,True,True,0)
        fan=box('fan-control',True)
        window.card.pack_start(fan,False,False,0)
        row=box('fan-head')
        fan.add(row)
        row.pack_start(label('Fan speed','fan-name'),True,True,0)
        # Manual NBFC control on Aspire A515-48M repeatedly limited the CPU to 400 MHz.
        row.add(label('Auto','fan-percent'))
        self.note=label('Managed by firmware','fan-note')
        fan.add(self.note)
        self.timer=GLib.timeout_add_seconds(1,self.refresh)
        window.connect('destroy',self.stop)
        self.refresh()

    def refresh(self):
        if not self.busy and not self.window.closed:
            self.busy=True
            task=self.worker.submit(temperatures)
            task.add_done_callback(lambda t:GLib.idle_add(self.received,t))
        return True

    def received(self,task):
        self.busy=False
        if self.window.closed:return False
        try:
            rows=task.result()
            self.note.set_text('Managed by firmware')
        except Exception:
            self.note.set_text('Sensor unavailable')
            return False
        if len(rows)!=len(self.values):
            for child in self.tiles.get_children():child.destroy()
            self.values=[]
            for name,temp in rows:
                tile=box('thermal-tile',True,3)
                title=label(name,'thermal-name')
                title.set_xalign(0.5)
                tile.add(title)
                value=label('—','thermal-value')
                value.set_xalign(0.5)
                tile.add(value)
                self.values.append(value)
                self.tiles.pack_start(tile,True,True,0)
            self.tiles.show_all()
        for widget,(_,temp) in zip(self.values,rows):
            widget.set_text(f'{temp:.0f} °C' if isinstance(temp,(float,int)) else temp or '—')
        return False

    def stop(self,*args):
        GLib.source_remove(self.timer)
        self.worker.shutdown(wait=False)

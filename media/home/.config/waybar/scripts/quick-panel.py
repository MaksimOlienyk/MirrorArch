import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from typing import NamedTuple

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, Gio, GLib, Gtk, GtkLayerShell, Pango

import notifications
from devices import Controls, icon, dock_bluetooth
from panel_geometry import BAR_HEIGHT, BAR_TOP, GAP, compositor_path, hypr_json, left_long_enough, panel_position


PANELS = {
    "battery": ("Battery", None, None),
    "wifi": ("Wi-Fi", None, "nm-connection-editor"),
    "bluetooth": ("Bluetooth", None, "blueman-manager"),
    "audio": ("Sound", None, "pavucontrol"),
    "brightness": ("Brightness", None, None),
}
HISTORIES = {
    "notifications": ("Notifications", 400),
    "clipboard": ("Clipboard", 360),
}
LAYOUT_NAMES = {
    "us": "English (US)",
    "ru": "Russian",
    "ua": "Ukrainian",
}
import os
BACKLIGHT = next(iter(sorted(os.listdir("/sys/class/backlight"))), "*")
WIDTH = 265
STYLESHEET = Path(__file__).resolve().parents[1] / "style.css"
COMMAND_ENV = {**os.environ, "LC_ALL": "C"}


class State(NamedTuple):
    detail: str
    active: bool | None
    level: int | None = None


def run(*args):
    result = subprocess.run(
        args, text=True, errors="replace", capture_output=True, check=True,
        timeout=2, env=COMMAND_ENV,
    )
    return result.stdout.strip()


def read_state(kind):
    if kind == "battery":
        labels = {"Charging": "Charging", "Discharging": "Discharging",
                  "Full": "Fully charged", "Not charging": "Not charging"}
        for device in sorted(Path("/sys/class/power_supply").iterdir()):
            if (device / "type").read_text().strip() != "Battery" or not (device / "capacity").exists():
                continue
            level = int((device / "capacity").read_text())
            status = (device / "status").read_text().strip()
            return State(labels.get(status, "Unknown status"), None, level)
        return State("Battery unavailable", None)

    if kind == "brightness":
        output = run("brightnessctl", "-m", "-d", BACKLIGHT)
        level = int(output.split(",")[3].removesuffix("%"))
        return State(f"Brightness · {level}%", None, level)

def update_state(kind, action):
    failed = False
    if action:
        try:
            run(*action)
        except (OSError, subprocess.SubprocessError):
            failed = True
    try:
        state = read_state(kind)
    except (IndexError, OSError, ValueError, subprocess.SubprocessError):
        return State("Service unavailable", None)
    if failed:
        return state._replace(detail="Could not change settings")
    return state


def configure_layer(window, preferred_width):
    screen = window.get_screen()
    display = screen.get_display()
    visual = screen.get_rgba_visual()
    if visual is not None:
        window.set_visual(visual)
    socket_path = None
    placement = None
    try:
        socket_path = compositor_path()
        cursor = hypr_json("cursorpos", socket_path)
        monitors = hypr_json("monitors", socket_path)
        try:
            layers = hypr_json("layers", socket_path)
        except (OSError, ValueError):
            layers = {}
        placement = panel_position(cursor, monitors, layers, preferred_width)
    except (OSError, KeyError, ValueError):
        pass

    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_namespace(window, "waybar-quick-panel")
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
    GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.ON_DEMAND)
    GtkLayerShell.set_exclusive_zone(window, -1)
    if placement:
        for index in range(display.get_n_monitors()):
            if screen.get_monitor_plug_name(index) == placement.name:
                GtkLayerShell.set_monitor(window, display.get_monitor(index))
                break
    edge = GtkLayerShell.Edge.LEFT if placement else GtkLayerShell.Edge.RIGHT
    GtkLayerShell.set_anchor(window, edge, True)
    GtkLayerShell.set_margin(window, edge, placement.left if placement else GAP)
    GtkLayerShell.set_anchor(window, GtkLayerShell.Edge.TOP, True)
    GtkLayerShell.set_margin(
        window, GtkLayerShell.Edge.TOP, placement.top if placement else BAR_TOP + BAR_HEIGHT + 4
    )
    return socket_path, placement


class PanelWindow(Gtk.ApplicationWindow):
    __gtype_name__ = "WaybarPanelWindow"

    def __init__(self, app, kind, title, preferred_width):
        super().__init__(application=app, title=title, decorated=False, resizable=False)
        self.kind = kind
        self.closed = False
        self.flyout = None
        self.set_name("quick-panel")
        self.socket_path, self.placement = configure_layer(self, preferred_width)
        width = self.placement.width if self.placement else preferred_width
        self.outside_since = None
        self.pointer_source = GLib.timeout_add(80, self.check_pointer) if self.placement else 0

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.set_name("quick-card")
        card.set_size_request(width, -1)
        self.add(card)
        self.card = card

        title_label = Gtk.Label(label=title, xalign=0)
        title_label.get_style_context().add_class("quick-title")
        if kind != "controls":
            card.pack_start(title_label, False, False, 0)
        self.connect("key-press-event", self.key_pressed)
        self.connect("destroy", self.stop_pointer_check)

    def check_pointer(self):
        try:
            cursor = hypr_json("cursorpos", self.socket_path)
            inside = self.contains_pointer(cursor)
        except (OSError, KeyError, ValueError):
            self.outside_since = None
            return GLib.SOURCE_CONTINUE
        self.outside_since, close = left_long_enough(inside, self.outside_since, monotonic())
        if close:
            self.pointer_source = 0
            self.destroy()
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def contains_pointer(self, cursor):
        if self.placement.contains(cursor, *self.get_size()):
            return True
        child = self.flyout
        if child is None or not child.placement:
            return False
        # Include the narrow bridge between both islands.
        return child.placement.contains(cursor, child.get_size()[0] + GAP, child.get_size()[1])

    def stop_pointer_check(self, _window):
        self.closed = True
        if self.pointer_source:
            GLib.source_remove(self.pointer_source)
            self.pointer_source = 0

    def key_pressed(self, _window, event):
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        return False


class DevicePanel(Controls, PanelWindow):
    __gtype_name__ = "WaybarDevicePanel"

    def __init__(self, app, kind, dock=None):
        title, _, settings = PANELS[kind]
        super().__init__(app, kind, title, dock.get_size()[0] if dock else 376)
        if dock is not None:
            self.dock = dock
            self.card.set_size_request(*dock.get_size())
        self.setup(ThreadPoolExecutor(max_workers=1), settings)


class QuickPanel(PanelWindow):
    __gtype_name__ = "WaybarQuickPanelWindow"

    def __init__(self, app, kind):
        title = PANELS[kind][0]
        super().__init__(app, kind, title, WIDTH)
        self.status = StatusSection(self, self.card, kind)


class StatusSection:
    def __init__(self, window, card, kind):
        self.window = window
        self.kind = kind
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.pending = 0
        self.revision = 0
        self.slider_source = 0
        self.rendering = False
        self.detail = Gtk.Label(label="Checking status…", xalign=0)
        self.detail.set_ellipsize(Pango.EllipsizeMode.END)
        self.detail.get_style_context().add_class("quick-detail")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        card.pack_start(row, False, False, 0)
        self.symbol = icon("battery-missing" if kind == "battery" else "display-brightness", 20)
        row.pack_start(self.symbol, False, False, 0)
        row.pack_start(Gtk.Label(label=kind.title(), xalign=0), True, True, 0)
        self.percent = Gtk.Label(label="—")
        self.percent.set_name("charge-percent" if kind=="battery" else "fan-percent")
        if kind == "battery":
            row.pack_start(self.detail, False, False, 0)
            self.meter = Gtk.ProgressBar()
            self.meter.get_accessible().set_name("Battery charge")
            card.pack_start(self.meter, False, False, 0)
        row.pack_start(self.percent, False, False, 0)
        self.slider = None
        if kind == "brightness":
            minimum = 1
            self.slider_label = "Brightness"
            self.slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, minimum, 100, 1)
            self.slider.set_draw_value(False)
            self.slider.set_sensitive(False)
            self.slider.get_accessible().set_name(self.slider_label)
            self.slider.connect("value-changed", self.slider_changed)
            card.pack_start(self.slider, False, False, 0)

        window.connect("destroy", self.cleanup)
        self.poll_source = GLib.timeout_add_seconds(2, self.refresh)
        self.submit()

    def submit(self, action=None):
        self.pending += 1
        self.revision += 1
        revision = self.revision
        future = self.worker.submit(update_state, self.kind, action)
        future.add_done_callback(lambda job: GLib.idle_add(self.finish, job, revision))

    def finish(self, job, revision):
        self.pending -= 1
        if self.window.closed or revision != self.revision or self.slider_source:
            return GLib.SOURCE_REMOVE
        state = job.result()
        self.rendering = True
        try:
            self.percent.set_text(f"{state.level}%" if state.level is not None else "—")
            if self.kind == "battery":
                self.detail.set_text(state.detail)
                level = max(0, min(100, state.level or 0))
                self.meter.set_fraction(level / 100)
                glyph = "battery-missing" if state.level is None else f"battery-level-{level//10*10}"
                if state.detail == "Charging" and level < 100:
                    glyph += "-charging"
                self.symbol.set_from_icon_name(glyph+"-symbolic", Gtk.IconSize.BUTTON)
                self.meter.set_name("low-charge" if state.level is not None and state.level <= 15 else "charge")
            elif state.level is None:
                self.percent.set_text(state.detail)
            if self.slider is not None:
                self.slider.set_sensitive(state.level is not None)
                if state.level is not None:
                    self.slider.set_value(min(100, state.level))
        finally:
            self.rendering = False
        return GLib.SOURCE_REMOVE

    def refresh(self):
        if not self.pending and not self.slider_source:
            self.submit()
        return GLib.SOURCE_CONTINUE

    def slider_changed(self, slider):
        if self.rendering:
            return
        self.percent.set_text(f"{round(slider.get_value())}%")
        if not self.slider_source:
            self.slider_source = GLib.timeout_add(75, self.flush_slider)

    def flush_slider(self):
        self.slider_source = 0
        percentage = f"{round(self.slider.get_value())}%"
        action = ("brightnessctl", "-q", "-d", BACKLIGHT, "set", percentage)
        self.submit(action)
        return GLib.SOURCE_REMOVE

    def cleanup(self, _window):
        GLib.source_remove(self.poll_source)
        if self.slider_source:
            GLib.source_remove(self.slider_source)
            self.flush_slider()
        self.worker.shutdown(wait=False)


class ControlCenter(PanelWindow):
    __gtype_name__ = "WaybarControlCenter"

    def __init__(self, app):
        super().__init__(app, "controls", "Control Center", 376)
        from thermals import ThermalPanel
        self.bluetooth = Gtk.Button()
        self.bluetooth.set_name("bluetooth-tile")
        self.bluetooth.set_size_request(74, 74)
        self.bluetooth.get_accessible().set_name("Bluetooth")
        self.bluetooth.add(icon("bluetooth", 36))
        self.bluetooth.connect("clicked", self.toggle_bluetooth)
        self.hover_timer = 0
        self.clipboard_tile = Gtk.Button()
        self.clipboard_tile.set_size_request(74, 74)
        self.clipboard_tile.add(icon("edit-paste", 36))
        for tile, kind in ((self.bluetooth, "bluetooth"), (self.clipboard_tile, "clipboard")):
            tile.connect("enter-notify-event", self.hover_tile, kind)
            tile.connect("leave-notify-event", self.cancel_hover)
        self.clipboard_tile.connect("clicked", lambda *_: self.open_flyout("clipboard"))
        self.clipboard_tile.set_name("clipboard-tile")
        self.clipboard_tile.get_accessible().set_name("Clipboard history")
        self.bt_worker = ThreadPoolExecutor(max_workers=1)
        self.bt_pending = False
        self.bt_poll = GLib.timeout_add(1500, self.refresh_bluetooth)
        self.connect("destroy", self.stop_bluetooth)
        self.refresh_bluetooth()
        self.connect("size-allocate", self.sync_flyout_size)
        self.thermal_panel = ThermalPanel(self, self.bluetooth, self.clipboard_tile)
        for index, kind in enumerate(("brightness", "battery"), start=1):
            block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            block.set_name(kind+"-card")
            self.card.pack_start(block, False, False, 0)
            self.card.reorder_child(block, index)
            setattr(self, kind, StatusSection(self, block, kind))

    def sync_flyout_size(self, _, allocation):
        if self.flyout is not None:
            self.flyout.card.set_size_request(allocation.width, allocation.height)

    def close_flyout(self, *_):
        if self.flyout is not None:
            self.flyout.destroy()

    def stop_bluetooth(self, *_):
        self.cancel_hover()
        GLib.source_remove(self.bt_poll)
        self.close_flyout()
        self.bt_worker.shutdown(wait=False)

    def flyout_closed(self, *_):
        self.flyout = None

    def cancel_hover(self, *_):
        if self.hover_timer:
            GLib.source_remove(self.hover_timer)
            self.hover_timer = 0
        return False

    def hover_tile(self, tile, event, kind):
        self.cancel_hover()
        def reveal():
            self.hover_timer = 0
            if not self.closed:
                self.open_flyout(kind)
            return False
        self.hover_timer = GLib.timeout_add(150, reveal)
        return False

    def toggle_bluetooth(self, *_):
        self.bluetooth.set_sensitive(False)
        self.refresh_bluetooth(True)

    def refresh_bluetooth(self, toggle=False):
        if self.bt_pending and not toggle:
            return True
        self.bt_pending = True
        job = self.bt_worker.submit(dock_bluetooth, toggle)
        self.bt_latest = job
        job.add_done_callback(lambda result: GLib.idle_add(self.bluetooth_result, result, toggle))
        return True

    def bluetooth_result(self, job, toggle):
        if self.closed or job is not self.bt_latest:
            return False
        self.bt_pending = False
        self.bluetooth.set_sensitive(True)
        if job.exception():
            if toggle:
                self.open_flyout("bluetooth")
                self.flyout.message("Could not switch Bluetooth.")
            return False
        self.show_bluetooth_power(job.result())
        if toggle and self.flyout and self.flyout.kind == "bluetooth":
            self.flyout.refresh_devices()
        return False

    def show_bluetooth_power(self, powered):
        self.bluetooth.set_name("bluetooth-open" if powered else "bluetooth-tile")
        self.bluetooth.get_accessible().set_name("Bluetooth on" if powered else "Bluetooth off")

    def open_flyout(self, kind):
        if self.flyout and self.flyout.kind == kind:
            if kind == "bluetooth":
                self.flyout.refresh_devices()
            return
        self.close_flyout()
        panel = HistoryPanel if kind == "clipboard" else DevicePanel
        child = panel(self.get_application(), kind, dock=self)
        self.flyout = child
        child.connect("destroy", self.flyout_closed)
        # Only the dock checks the pointer, so crossing the gap keeps both alive.
        if child.pointer_source:
            GLib.source_remove(child.pointer_source)
            child.pointer_source = 0
        if self.placement and child.placement:
            pos = self.placement
            left = pos.left - GAP - child.placement.width
            if left < GAP:
                # A narrow display cannot fit both panels side by side.
                left = GAP
            child.placement = pos._replace(left=left, width=child.placement.width)
            GtkLayerShell.set_margin(child, GtkLayerShell.Edge.LEFT, left)
            GtkLayerShell.set_margin(child, GtkLayerShell.Edge.TOP, pos.top)
        else:
            GtkLayerShell.set_margin(child, GtkLayerShell.Edge.RIGHT, self.get_size()[0]+2*GAP)
        child.show_all()


def clipboard_rows():
    entries = []
    for line in run("cliphist", "list").splitlines():
        identifier, separator, preview = line.partition("\t")
        if separator and identifier.isascii() and identifier.isdecimal():
            entries.append((identifier, preview))
        if len(entries) == notifications.LIMIT:
            break
    return entries


def copy_entry(identifier):
    decoded = subprocess.run(
        ["cliphist", "decode"], input=identifier.encode(), capture_output=True,
        check=True, timeout=3,
    ).stdout
    subprocess.run(
        ["wl-copy"], input=decoded, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=True, timeout=3,
    )


def history_label(text, style):
    label = Gtk.Label(label=text, xalign=0)
    label.get_style_context().add_class(style)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(42)
    return label


class HistoryPanel(PanelWindow):
    __gtype_name__ = "WaybarHistoryPanelWindow"

    def __init__(self, app, kind, dock=None):
        title, width = HISTORIES[kind]
        super().__init__(app, kind, title, dock.get_size()[0] if dock else width)
        if dock is not None:
            self.dock = dock
            self.card.set_size_request(*dock.get_size())
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.status = history_label("Loading…", "quick-detail")
        self.status.set_no_show_all(True)
        self.status.show()
        self.card.pack_start(self.status, False, False, 0)

        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        if dock is None:
            self.scroll.set_propagate_natural_height(True)
            self.scroll.set_max_content_height(348)
        self.scroll.set_overlay_scrolling(True)
        self.scroll.get_style_context().add_class("quick-history")
        self.scroll.set_no_show_all(True)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.scroll.add(self.rows)
        self.card.pack_start(self.scroll, dock is not None, dock is not None, 0)
        self.connect("destroy", lambda *_: self.worker.shutdown(wait=False))
        load = notifications.snapshot if kind == "notifications" else clipboard_rows
        self.worker.submit(load).add_done_callback(lambda job: GLib.idle_add(self.loaded, job))

    def set_status(self, text):
        self.status.set_text(text)
        self.status.set_visible(bool(text))

    def loaded(self, job):
        if self.closed:
            return GLib.SOURCE_REMOVE
        try:
            result = job.result()
        except (OSError, ValueError, subprocess.SubprocessError):
            self.set_status("History unavailable")
            return GLib.SOURCE_REMOVE

        if self.kind == "notifications":
            owner, rows = result
            if not rows:
                self.set_status("No notifications yet" if owner else "Notification history unavailable")
                return GLib.SOURCE_REMOVE
            for row in rows:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                card.get_style_context().add_class("quick-history-row")
                card.pack_start(history_label(row.get("app-name") or "System", "quick-detail"), False, False, 0)
                summary = row.get("summary", "").strip()
                if summary:
                    card.pack_start(history_label(summary, "history-title"), False, False, 0)
                body = notifications.plain_body(row.get("body", ""))
                if body:
                    card.pack_start(history_label(body, "history-body"), False, False, 0)
                self.rows.pack_start(card, False, False, 0)
            try:
                notifications.mark_read(owner, rows)
            except GLib.Error:
                pass
        else:
            if not result:
                self.set_status("Clipboard is empty")
                return GLib.SOURCE_REMOVE
            for identifier, preview in result:
                button = Gtk.Button()
                button.get_style_context().add_class("clipboard-item")
                button.add(history_label(preview or "Clipboard entry", "history-body"))
                button.connect("clicked", self.copy_clicked, identifier)
                self.rows.pack_start(button, False, False, 0)

        self.set_status("")
        self.scroll.set_no_show_all(False)
        self.scroll.show_all()
        return GLib.SOURCE_REMOVE

    def copy_clicked(self, _button, identifier):
        self.rows.set_sensitive(False)
        self.worker.submit(copy_entry, identifier).add_done_callback(
            lambda job: GLib.idle_add(self.copy_finished, job)
        )

    def copy_finished(self, job):
        if self.closed:
            return GLib.SOURCE_REMOVE
        try:
            job.result()
        except (OSError, subprocess.SubprocessError):
            self.set_status("Could not copy this entry")
            self.rows.set_sensitive(True)
        else:
            self.destroy()
        return GLib.SOURCE_REMOVE


def read_layouts(socket_path):
    devices = hypr_json("devices", socket_path)["keyboards"]
    keyboards = [device for device in devices if device.get("name") and device.get("layout")]
    if not keyboards:
        raise ValueError("No keyboard available")
    keyboard = next((device for device in keyboards if device.get("main")), keyboards[0])
    variants = keyboard.get("variant", "").split(",")
    labels = []
    for index, code in enumerate(keyboard["layout"].split(",")):
        code = code.strip()
        name = LAYOUT_NAMES.get(code, code.upper())
        variant = variants[index].strip() if index < len(variants) else ""
        labels.append(f"{name} · {variant}" if variant else name)
    return keyboard["name"], tuple(labels), keyboard.get("active_layout_index", -1)


def select_layout(socket_path, keyboard, index):
    if run("hyprctl", "switchxkblayout", keyboard, str(index)) != "ok":
        raise ValueError("Could not switch keyboard layout")
    return read_layouts(socket_path)


class LayoutPanel(PanelWindow):
    __gtype_name__ = "WaybarLayoutPanelWindow"

    def __init__(self, app, kind):
        super().__init__(app, kind, "Keyboard layout", WIDTH)
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.pending = False
        self.layouts = None
        self.status = history_label("Loading…", "quick-detail")
        self.status.set_no_show_all(True)
        self.status.show()
        self.card.pack_start(self.status, False, False, 0)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.card.pack_start(self.rows, False, False, 0)
        self.poll_source = GLib.timeout_add_seconds(1, self.refresh)
        self.connect("destroy", self.cleanup)
        self.refresh()

    def submit(self, operation, *args):
        if not self.pending:
            self.pending = True
            future = self.worker.submit(operation, self.socket_path, *args)
            future.add_done_callback(lambda job: GLib.idle_add(self.loaded, job))

    def refresh(self):
        self.submit(read_layouts)
        return GLib.SOURCE_CONTINUE

    def loaded(self, job):
        self.pending = False
        if self.closed:
            return GLib.SOURCE_REMOVE
        self.rows.set_sensitive(True)
        try:
            layouts = job.result()
        except (KeyError, OSError, ValueError, subprocess.SubprocessError):
            self.status.set_text("Keyboard layout unavailable")
            self.status.show()
            return GLib.SOURCE_REMOVE
        self.status.hide()
        if layouts != self.layouts:
            self.layouts = layouts
            for child in self.rows.get_children():
                child.destroy()
            keyboard, names, active = layouts
            for index, name in enumerate(names):
                button = Gtk.Button()
                style = button.get_style_context()
                style.add_class("layout-item")
                row = Gtk.Box(spacing=12)
                row.pack_start(history_label(name, "history-body"), True, True, 0)
                if index == active:
                    style.add_class("layout-active")
                    check = Gtk.Image.new_from_icon_name("object-select-symbolic", Gtk.IconSize.MENU)
                    row.pack_end(check, False, False, 0)
                    button.get_accessible().set_name(f"{name}, active")
                button.add(row)
                button.connect("clicked", self.choose, keyboard, index)
                self.rows.pack_start(button, False, False, 0)
            self.rows.show_all()
        return GLib.SOURCE_REMOVE

    def choose(self, _button, keyboard, index):
        if not self.pending:
            self.rows.set_sensitive(False)
            self.submit(select_layout, keyboard, index)

    def cleanup(self, _window):
        GLib.source_remove(self.poll_source)
        self.worker.shutdown(wait=False)


def command_line(app, invocation):
    args = invocation.get_arguments()[1:]
    show = len(args) == 2 and args[0] == "show"
    if show:
        args = args[1:]
    kinds = (*PANELS, *HISTORIES, "layout", "controls")
    if len(args) != 1 or args[0] not in kinds:
        print(f"Usage: quick-panel.py [show] {'|'.join(kinds)}", file=sys.stderr)
        return 2
    kind = args[0]
    for window in app.get_windows():
        if hasattr(window, "dock"):
            continue
        same_panel = window.kind == kind
        if same_panel:
            if not show:
                window.destroy()
            return 0
        window.destroy()
    if not GtkLayerShell.is_supported():
        print("Wayland layer shell is unavailable.", file=sys.stderr)
        return 1
    if kind == "controls":
        window = ControlCenter(app)
    elif kind in ("audio", "wifi", "bluetooth"):
        window = DevicePanel(app, kind)
    elif kind == "layout":
        window = LayoutPanel(app, kind)
    elif kind in HISTORIES:
        window = HistoryPanel(app, kind)
    else:
        window = QuickPanel(app, kind)
    window.show_all()
    return 0


def load_style(_app):
    provider = Gtk.CssProvider()
    provider.load_from_path(str(STYLESHEET))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
    )


if __name__ == "__main__":
    app = Gtk.Application(
        application_id="ua.local.WaybarQuickPanel",
        flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
    )
    app.connect("startup", load_style)
    app.connect("command-line", command_line)
    sys.exit(app.run(sys.argv))

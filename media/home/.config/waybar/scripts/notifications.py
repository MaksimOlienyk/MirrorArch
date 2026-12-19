import json
import os
import sys
from html.parser import HTMLParser
from pathlib import Path

from gi.repository import Gio, GLib

SERVICE = "org.freedesktop.Notifications"
MAKO_PATH = "/fr/emersion/Mako"
MAKO_IFACE = "fr.emersion.Mako"
LIMIT = 50
MARKER = Path(GLib.get_user_runtime_dir()) / "waybar-notifications-read"


def latest(history, live):
    by_id = {item["id"]: item for item in [*history, *live]}
    return [by_id[key] for key in sorted(by_id, reverse=True)[:LIMIT]]


def read_rows(bus, owner):
    def fetch(method):
        result = bus.call_sync(
            owner, MAKO_PATH, MAKO_IFACE, method, None,
            GLib.VariantType.new("(aa{sv})"), Gio.DBusCallFlags.NONE, 1000, None,
        )
        return result.unpack()[0]

    # Read active notifications first so an expiry between calls loses no entry.
    live = fetch("ListNotifications")
    return latest(fetch("ListHistory"), live)


class MakoHistory:
    """Read the daemon's session buffer whenever its notification list changes."""

    def __init__(self, render):
        self.render = render
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.owner = None
        self.scheduled = False
        self.subscription = self.bus.signal_subscribe(
            SERVICE, "org.freedesktop.DBus.Properties", "PropertiesChanged",
            MAKO_PATH, MAKO_IFACE, Gio.DBusSignalFlags.NONE,
            lambda *_: self.refresh_soon(),
        )
        self.watch = Gio.bus_watch_name_on_connection(
            self.bus, SERVICE, Gio.BusNameWatcherFlags.NONE, self.appeared, self.vanished
        )

    def appeared(self, bus, name, owner):
        self.owner = owner
        self.refresh_soon()

    def vanished(self, bus, name):
        self.owner = None
        self.render(None, [])

    def refresh_soon(self):
        if not self.scheduled:
            self.scheduled = True
            GLib.idle_add(self.refresh)

    def refresh(self):
        self.scheduled = False
        if self.owner:
            try:
                rows = read_rows(self.bus, self.owner)
            except GLib.Error:
                self.render(None, [])
            else:
                self.render(self.bus.get_guid() + self.owner, rows)
        return GLib.SOURCE_REMOVE


def last_read(owner):
    try:
        stored_owner, serial = MARKER.read_text().split()
        return int(serial) if stored_owner == owner else 0
    except (OSError, ValueError):
        return 0


def status():
    def render(owner, rows):
        unread = bool(rows and rows[0]["id"] > last_read(owner))
        dot = '<span foreground="#A5D4FF" size="7000" rise="6500">●</span>' if unread else ""
        tooltip = "New notifications" if unread else "Notification history"
        print(json.dumps({"text": "" + dot, "tooltip": tooltip}), flush=True)

    history = MakoHistory(render)
    watch = Gio.File.new_for_path(str(MARKER)).monitor_file(Gio.FileMonitorFlags.NONE, None)
    watch.connect("changed", lambda *_: history.refresh_soon())
    GLib.MainLoop().run()


class BodyText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, text):
        self.parts.append(text)

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.parts.append("\n")
        elif tag == "img":
            self.parts.append(dict(attrs).get("alt") or "")


def plain_body(text):
    parser = BodyText()
    parser.feed(text)
    parser.close()
    return "".join(parser.parts).strip()


def snapshot():
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        proxy = Gio.DBusProxy.new_sync(
            bus, Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES
            | Gio.DBusProxyFlags.DO_NOT_CONNECT_SIGNALS
            | Gio.DBusProxyFlags.DO_NOT_AUTO_START,
            None, SERVICE, MAKO_PATH, MAKO_IFACE, None,
        )
        owner = proxy.get_name_owner()
        if owner:
            return bus.get_guid() + owner, read_rows(bus, owner)
    except GLib.Error:
        pass
    return None, []


def mark_read(owner, rows):
    if owner and rows and rows[0]["id"] > last_read(owner):
        GLib.file_set_contents(str(MARKER), f"{owner} {rows[0]['id']}\n".encode())


def toggle():
    panel = Path(__file__).with_name("quick-panel.py")
    os.execv(sys.executable, [sys.executable, str(panel), "notifications"])


if __name__ == "__main__":
    if sys.argv[1:] == ["status"]:
        status()
    elif sys.argv[1:] == ["toggle"]:
        sys.exit(toggle())
    else:
        sys.exit("Usage: notifications.py status|toggle")

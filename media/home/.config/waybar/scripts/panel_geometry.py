import json
import os
import socket
from pathlib import Path
from typing import NamedTuple


GAP = 8
BAR_TOP = 8
BAR_HEIGHT = 48
LEAVE_DELAY = 0.24


class Rect(NamedTuple):
    x: int
    y: int
    width: int
    height: int

    @property
    def bottom(self):
        return self.y + self.height

    def contains(self, x, y):
        return self.x <= x < self.x + self.width and self.y <= y < self.bottom


class Placement(NamedTuple):
    name: str
    x: int
    y: int
    left: int
    top: int
    width: int
    bar: Rect

    def contains(self, cursor, panel_width, panel_height):
        x, y = cursor["x"], cursor["y"]
        panel = Rect(self.x + self.left, self.y + self.top, panel_width, panel_height)
        return self.bar.contains(x, y) or panel.contains(x, y)


def compositor_path():
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    return runtime / "hypr" / os.environ["HYPRLAND_INSTANCE_SIGNATURE"] / ".socket.sock"


def hypr_json(command, path=None):
    if path is None:
        path = compositor_path()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
        stream.settimeout(0.04)
        stream.connect(str(path))
        stream.sendall(f"j/{command}".encode())
        chunks = []
        while data := stream.recv(16384):
            chunks.append(data)
    return json.loads(b"".join(chunks))


def waybar_rect(screen, layers):
    fallback = Rect(screen.x + GAP, screen.y + BAR_TOP,
                    max(1, screen.width - 2 * GAP), BAR_HEIGHT)
    candidates = []
    for surfaces in layers.get("levels", {}).values():
        for surface in surfaces:
            if surface.get("namespace") != "waybar":
                continue
            x, y, w, h = (surface.get(key) for key in ("x", "y", "w", "h"))
            if not all(isinstance(value, int) for value in (x, y, w, h)) or w <= 0 or h <= 0:
                continue
            # The fallback also identifies the upper bar when more than one exists.
            candidates.extend((Rect(x, y, w, h), Rect(screen.x + x, screen.y + y, w, h)))
    if not candidates:
        return fallback
    return min(candidates, key=lambda rect: abs(rect.x - fallback.x) + abs(rect.y - fallback.y))


def panel_position(cursor, monitors, layers, preferred_width):
    for monitor in monitors:
        width, height = monitor["width"], monitor["height"]
        if monitor["transform"] % 2:
            width, height = height, width
        width, height = round(width / monitor["scale"]), round(height / monitor["scale"])
        screen = Rect(monitor["x"], monitor["y"], width, height)
        if not screen.contains(cursor["x"], cursor["y"]):
            continue
        name = monitor["name"]
        bar = waybar_rect(screen, layers.get(name, {}))
        width = min(preferred_width, screen.width - 2 * GAP)
        cursor_x = cursor["x"] - screen.x
        left = max(GAP, min(round(cursor_x - width / 2), screen.width - width - GAP))
        top = max(bar.bottom - screen.y, monitor["reserved"][1]) + 4
        return Placement(name, screen.x, screen.y, left, top, width, bar)
    return None


def left_long_enough(inside, outside_since, now):
    if inside:
        return None, False
    if outside_since is None:
        return now, False
    return outside_since, now - outside_since >= LEAVE_DELAY

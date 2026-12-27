"""What the model sees: grim, scaled down, with blocklisted apps refused (or blurred) and the
overlay's protected rects painted over.

Shared mode: the focused monitor, the active window or a slurp region of the user's desktop.
Sandbox mode: the nested sway's whole output.
"""
import asyncio
import io
import json
import re
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import proc
from .geometry import Frame, fit, fit_pixels, logical_size

PAINT = (24, 24, 24)  # what covers the overlay's rects in a screenshot
GRIM = ["grim", "-t", "ppm"]  # uncompressed: 25 ms a frame, where grim's PNG takes 390 ms


class Blocked(Exception):
    """A blocklisted app is on screen and the policy is to refuse."""


@dataclass
class Shot:
    png: bytes
    frame: Frame
    path: str | None = None
    img: Image.Image | None = None      # what png holds: the next frame is compared with it
    native: Image.Image | None = None   # the same area at the screen's own resolution: closer looks

    @property
    def size(self):
        return (self.frame.img_w, self.frame.img_h)


async def hypr(what):
    return json.loads(await proc.run(["hyprctl", "-j", what], timeout=5))


def hypr_windows(clients, monitors):
    """Hyprland's clients that are on screen now, as {"name", "rect"} (layout coordinates)."""
    # by name: on 0.57 a special workspace has no id (and its windows say visible even while hidden)
    shown = {m["activeWorkspace"]["name"] for m in monitors}
    shown |= {m["specialWorkspace"]["name"] for m in monitors if m["specialWorkspace"].get("name")}
    out = []
    for c in clients:
        if not c.get("mapped", True) or c.get("hidden") or not c.get("visible", True):
            continue
        if c["workspace"]["name"] not in shown:
            continue
        out.append({"name": f"{c['class']} {c['initialClass']} {c['title']}", "rect": (*c["at"], *c["size"])})
    return out


def sway_windows(tree):
    """The nested sway's windows that are on screen, the same shape as hypr_windows."""
    out = []

    def walk(node, visible):
        visible = visible and node.get("visible", True) is not False
        if node.get("app_id") or node.get("window_properties"):
            if visible:
                app = node.get("app_id") or node["window_properties"].get("class", "")
                r = node["rect"]
                out.append({"name": f"{app} {node.get('name') or ''}".strip(), "rect": (r["x"], r["y"], r["width"], r["height"])})
        for child in node.get("nodes", []) + node.get("floating_nodes", []):
            walk(child, visible)
    walk(tree, True)
    return out


def _overlaps(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _image_box(frame, rect):
    x0, y0 = frame.from_layout(rect[0], rect[1])
    x1, y1 = frame.from_layout(rect[0] + rect[2], rect[1] + rect[3])
    return tuple(int(round(v)) for v in (max(0, x0), max(0, y0), min(frame.img_w, x1), min(frame.img_h, y1)))


def censor(img, frame, windows, blocklist, action, protected):
    """Refuses or blurs blocklisted windows in the captured area; paints over protected rects."""
    area = (frame.ox, frame.oy, frame.lw, frame.lh)
    patterns = [re.compile(p) for p in blocklist]
    for w in windows:
        if not _overlaps(w["rect"], area) or not any(p.search(w["name"]) for p in patterns):
            continue
        if action != "blur":
            raise Blocked(f"a blocklisted app is on screen ({w['name'].split()[0]}): not capturing")
        box = _image_box(frame, w["rect"])
        if box[2] > box[0] and box[3] > box[1]:
            region = img.crop(box).resize((max(1, (box[2] - box[0]) // 24), max(1, (box[3] - box[1]) // 24)))
            img.paste(region.resize((box[2] - box[0], box[3] - box[1])).filter(ImageFilter.GaussianBlur(8)), box[:2])
    draw = ImageDraw.Draw(img)
    for rect in protected:
        if _overlaps(rect, area):
            x0, y0, x1, y1 = _image_box(frame, rect)
            draw.rectangle((x0, y0, x1 - 1, y1 - 1), fill=PAINT)
    return img


def _shot(img, frame, native=None):
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=1)  # fast: the model reads it at once
    return Shot(buf.getvalue(), frame, img=img, native=native)


async def grab(cfg, mode="monitor", *, sandbox_env=None, protected=(), pixels=None) -> Shot:
    """One screenshot as the model will see it: its long edge at most maxEdge or, given pixels
    (ACT), at most that many pixels. sandbox_env (Sandbox.env(): its WAYLAND_DISPLAY and SWAYSOCK)
    captures the sandbox instead of the user's desktop."""
    if sandbox_env:  # the sandbox: its one output, at scale 1
        env = sandbox_env
        raw = await proc.run([*GRIM, "-"], env=env, timeout=10)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        ox, oy, lw, lh = 0, 0, img.width, img.height
        tree = json.loads(await proc.run(["swaymsg", "-t", "get_tree", "-r"], env=env, timeout=5))
        windows = sway_windows(tree)
    else:
        monitors, clients = await asyncio.gather(hypr("monitors"), hypr("clients"))
        windows = hypr_windows(clients, monitors)
        if mode == "window":
            active = await hypr("activewindow")
            if not active:
                raise RuntimeError("no active window to capture")
            (ox, oy), (lw, lh) = active["at"], active["size"]
            # only what is on its screen: the infinite canvas and the scrolling layout leave windows
            # half out of view, and grim would fill the rest with black
            mon = next((m for m in monitors if m.get("id") == active.get("monitor")), None)
            if mon:
                mw, mh = logical_size(mon)
                x0, y0 = max(ox, mon["x"]), max(oy, mon["y"])
                x1, y1 = min(ox + lw, mon["x"] + mw), min(oy + lh, mon["y"] + mh)
                if x1 <= x0 or y1 <= y0:
                    raise RuntimeError("the active window is off screen: bring it into view first")
                ox, oy, lw, lh = round(x0), round(y0), round(x1 - x0), round(y1 - y0)
            raw = await proc.run([*GRIM, "-g", f"{ox},{oy} {lw}x{lh}", "-"], timeout=10)
        elif mode == "region":
            sel = (await proc.run(["slurp"], timeout=120)).decode().strip()    # "x,y wxh"
            m = re.fullmatch(r"(-?\d+),(-?\d+) (\d+)x(\d+)", sel)
            if not m:
                raise RuntimeError("no region chosen")
            ox, oy, lw, lh = map(int, m.groups())
            raw = await proc.run([*GRIM, "-g", sel, "-"], timeout=10)
        else:
            mon = next((m for m in monitors if m["focused"]), monitors[0])
            ox, oy = mon["x"], mon["y"]
            lw, lh = logical_size(mon)
            raw = await proc.run([*GRIM, "-o", mon["name"], "-"], timeout=10)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
    img = censor(img, Frame(ox, oy, lw, lh, img.width, img.height), windows, cfg["blocklist"], cfg["blockAction"],
                 protected)
    w, h = fit_pixels(*img.size, pixels) if pixels else fit(*img.size, cfg["maxEdge"])
    small = img.resize((w, h), Image.LANCZOS) if (w, h) != img.size else img
    return _shot(small, Frame(ox, oy, lw, lh, w, h), native=img)


async def glance(frame, *, sandbox_env=None, protected=()):
    """A small grey picture of a frame's area, only to tell whether the screen still moves
    (~30 ms; grim's own -s scaling takes 120)."""
    geometry = f"{round(frame.ox)},{round(frame.oy)} {round(frame.lw)}x{round(frame.lh)}"
    img = Image.open(io.BytesIO(await proc.run([*GRIM, "-g", geometry, "-"], env=sandbox_env, timeout=5)))
    img = img.convert("RGB").reduce(4)
    return censor(img, Frame(frame.ox, frame.oy, frame.lw, frame.lh, *img.size), [], [], "refuse", protected).convert("L")


def moved(a, b):
    """Whether two glances differ by more than a blinking caret."""
    return a.size != b.size or sum(ImageChops.difference(a, b).histogram()[24:]) > 6


def changed(before, after):
    """Where after differs from before (two frames of one area): the box in after's pixels (None
    when nothing did), and how many pixels changed."""
    diff = ImageChops.difference(before, after).convert("L").point(lambda v: 255 if v > 24 else 0)
    return diff.getbbox(), diff.histogram()[255]


def closer(shot, rect, pixels):
    """A layout rect of the frame, cut from the screen's own resolution and enlarged (up to 3x) to
    `pixels` pixels: small text readable, small targets hit."""
    f = shot.frame
    full = Frame(f.ox, f.oy, f.lw, f.lh, *shot.native.size)
    box = _image_box(full, rect)
    crop = shot.native.crop(box)
    w, h = fit_pixels(*crop.size, pixels, most=3)
    (x0, y0), (x1, y1) = full.to_layout(*box[:2]), full.to_layout(*box[2:])
    return _shot(crop.resize((w, h), Image.LANCZOS), Frame(x0, y0, x1 - x0, y1 - y0, w, h))

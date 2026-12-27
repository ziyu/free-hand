"""The text that goes with each screenshot: which windows, workspaces and monitors there are.
Trimmed to what helps the model (no addresses, pids or format details)."""
import json

from . import proc
from .geometry import logical_size


def _compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def view(c, monitors):
    """Where a window is for the screenshot. The infinite canvas and the scrolling layout keep
    windows out of view: off screen (and which side), partly on screen, or another workspace."""
    for m in monitors:
        if c["workspace"]["name"] not in (m["activeWorkspace"]["name"], (m.get("specialWorkspace") or {}).get("name")):
            continue
        mw, mh = logical_size(m)
        (x, y), (w, h) = c["at"], c["size"]
        left, top, right, bottom = m["x"], m["y"], m["x"] + mw, m["y"] + mh
        if x >= right or x + w <= left or y >= bottom or y + h <= top:
            side = "right" if x >= right else "left" if x + w <= left else "below" if y >= bottom else "above"
            return f"off screen, {side}"
        return "on screen" if left <= x and x + w <= right and top <= y and y + h <= bottom else "partly on screen"
    return "another workspace"


def trim_hypr(clients, monitors):
    windows = sorted(clients, key=lambda c: c.get("focusHistoryID", 99))
    keep = lambda c: {"class": c["class"], "title": c["title"][:120], "workspace": c["workspace"]["name"],
                      "at": c["at"], "size": c["size"], "view": view(c, monitors)}
    return _compact({
        "active": keep(windows[0]) if windows else None,
        "windows": [keep(c) for c in windows[:30]],
        "monitors": [{"name": m["name"], "at": [m["x"], m["y"]], "scale": m["scale"], "focused": m["focused"],
                      "workspace": m["activeWorkspace"]["name"]} for m in monitors],
    })


async def describe(sandbox_env=None) -> str:
    if sandbox_env:
        from .capture import sway_windows
        tree = json.loads(await proc.run(["swaymsg", "-t", "get_tree", "-r"], env=sandbox_env, timeout=5))
        return _compact({"sandbox": True, "windows": sway_windows(tree)})
    from .capture import hypr
    return trim_hypr(await hypr("clients"), await hypr("monitors"))

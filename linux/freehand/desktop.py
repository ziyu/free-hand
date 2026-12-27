"""The shell's own commands, and what the AI knows about this desktop.

The commands are the mascots' assistant's (`dotfiles tools`, scripts/parts/tools.py in the dotfiles: apps,
media, volume, settings of every shell, shortcuts, windows and rules, files, automations, the
dotfiles themselves with undo, power, status). They run as plain argument lists, never through a
shell, and always on the user's own desktop (also in sandbox mode). The knowledge is that
assistant's context.md (how these dotfiles are laid out) plus a short summary of this PC.
"""
import json
import os
import platform
import shutil
import sys
from pathlib import Path

from . import proc

_specs = {}       # tools.py path -> its commands, read once
_pc = None
_path = None


async def _session_path():
    """The session's PATH, then the service's: the unit's own lacks ~/.local/bin (omniformis)
    and the user's profile, which tools.py's commands come from."""
    global _path
    if _path is None:
        try:
            out = (await proc.run(["systemctl", "--user", "show-environment"], timeout=5)).decode()
            _path = next((line[5:] for line in out.splitlines() if line.startswith("PATH=")), "")
        except (RuntimeError, OSError, TimeoutError):
            _path = ""
    return ":".join(p for p in (_path, os.environ.get("PATH", "")) if p)


def _tools(cfg):
    return Path(os.path.expanduser(cfg["dotfiles"] or "/nonexistent")) / "scripts" / "dotfiles"


def there(cfg):
    """The dotfiles, whose commands these are: without them keys and focus go straight to Hyprland."""
    return bool(cfg["dotfiles"]) and _tools(cfg).exists()


async def specs(cfg):
    """[{name, description, parameters}] for every command; [] without the dotfiles."""
    path = _tools(cfg)
    if path not in _specs:
        if not there(cfg):
            return []
        try:
            out = await proc.run([sys.executable, path, "tools", "list"], timeout=30)
            _specs[path] = [t["function"] for t in json.loads(out)]
        except (RuntimeError, ValueError, KeyError, TimeoutError):
            return []
    return _specs[path]


async def run(cfg, name, args, confirmed=False):
    """{"kind": "ok" | "error" | "confirm", "result": ...}"""
    path = _tools(cfg)
    if not there(cfg):
        return {"kind": "error", "result": f"the shell's commands aren't there ({path})"}
    cmd = [sys.executable, path, "tools", "call", name, json.dumps(args)] + (["--yes"] if confirmed else [])
    if os.environ.get("INVOCATION_ID"):  # under the service, whose cgroup isn't the session's:
        # a scope of its own, so the apps (or shell) it opens outlive a STOP's kill of the service
        cmd = ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--"] + cmd
    try:
        out = await proc.run(cmd, env=await _env(), timeout=60, check=False)
        return json.loads(out)
    except (ValueError, TimeoutError) as e:
        return {"kind": "error", "result": f"{name} failed ({e})"}


def _pc_summary():
    def first(path, key, sep=":"):
        try:
            with open(path) as f:
                for line in f:
                    if line.startswith(key) and sep in line:
                        return line.split(sep, 1)[1].strip()
        except OSError:
            pass
        return "?"
    mem = first("/proc/meminfo", "MemTotal")
    gb = f"{int(mem.split()[0]) / 1048576:.0f} GB" if mem != "?" else "?"
    gpu = ""
    if shutil.which("nvidia-smi"):
        import subprocess
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, text=True).stdout.strip()
    os_name = first("/etc/os-release", "PRETTY_NAME", "=").strip('"')
    return (f"This computer: {platform.node()}, {os_name}, Linux {platform.release()}, Hyprland (Wayland); "
            f"CPU {first('/proc/cpuinfo', 'model name')}; {gb} RAM" + (f"; GPU {gpu}" if gpu else "") +
            f"; user {os.environ.get('USER', '?')}, home {os.path.expanduser('~')}.")


async def _env():
    """None, or under the service the session's PATH, which the desktop's commands come from."""
    return dict(os.environ, PATH=await _session_path()) if os.environ.get("INVOCATION_ID") else None


async def binds():
    """The shortcuts as the settings app lists them (omniformis), or [] without it."""
    try:
        out = await proc.run(["omniformis", "hypr", "binds", "--json"], env=await _env(), timeout=10)
        return json.loads(out)["binds"]
    except (RuntimeError, OSError, TimeoutError, ValueError, KeyError):
        return []


async def keys_of(name):
    """One shortcut's keys as bound now (FreehandResumeBind -> "CTRL + SHIFT + Escape"), or ""."""
    return next((", ".join(b["resolved"]) for b in await binds() if b.get("key") == name), "")


async def _shortcuts():
    """Every shortcut with its keys, so answers name real keys, not made-up ones."""
    lines = [", ".join(b["resolved"]) + ": " + b["description"] for b in await binds() if b.get("resolved") and b.get("description")]
    return ("\n\nThe keyboard shortcuts (keys: what they do; shortcut_run takes what one does):\n"
            + "\n".join(lines)) if lines else ""


async def locked(cfg):
    """True while a lock screen is up: the running shell's (lock.isLocked), or any other
    (hyprlock, swaylock...), which Hyprland itself knows of."""
    for cmd in ([_tools(cfg).with_name("shell"), "ipc", "call", "lock", "isLocked"], ["hyprctl", "locked"]):
        try:
            if (await proc.run(cmd, timeout=5)).decode().strip() == "true":
                return True
        except (RuntimeError, OSError, TimeoutError):
            pass  # that one doesn't answer
    return False


async def current_shell(cfg):
    """dial-e, puffy or droplet (scripts/shell current), or "" without one."""
    try:
        return (await proc.run([_tools(cfg).with_name("shell"), "current"], timeout=5)).decode().strip()
    except (RuntimeError, OSError, TimeoutError):
        return ""


async def _shell_now(cfg):
    """The shell running now and what it offers (scripts/shell), so the model needn't guess."""
    name = await current_shell(cfg)
    if not name:
        return ""
    actions = await run(cfg, "shell_actions", {})
    offers = f" What it offers through shell_action:\n{actions['result']}" if actions.get("kind") == "ok" else ""
    return f"\n\nThe shell running now: {name}.{offers}"


async def _focus_rule():
    """How a window gets the keys here (Hyprland's input:follow_mouse), so the model doesn't click
    just to focus one: that click also presses whatever is under it."""
    try:
        mode = json.loads(await proc.run(["hyprctl", "-j", "getoption", "input:follow_mouse"], timeout=5))["int"]
    except (RuntimeError, OSError, TimeoutError, ValueError, KeyError):
        return ""
    if mode == 1:
        return ("\n\nFocus follows the mouse: moving the pointer onto a window gives it the keys, no click "
                "needed (a click also presses whatever is under it). Click only the field or button you mean.")
    return "\n\nA window gets the keys when it is clicked: moving the pointer over it doesn't focus it."


async def knowledge(cfg):
    """What the AI knows before it looks: this PC, the shell running now, how the dotfiles work."""
    global _pc
    if _pc is None:
        _pc = _pc_summary()
    ctx = _tools(cfg).with_name("parts") / "context.md"
    dots = ctx.read_text() if ctx.exists() else ""
    return _pc + await _focus_rule() + await _shell_now(cfg) + await _shortcuts() + ("\n\nAbout this desktop and its dotfiles:\n" + dots if dots else "")

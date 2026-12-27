"""Settings and where things live.

The NixOS module writes a JSON file and points FREEHAND_CONFIG at it; anything missing there
takes the default below. The settings changed at runtime, the backend (each shell's switch,
`freehand backend local|magnitude`) and the mode (`freehand mode sandbox|shared`), live in
~/.local/state/freehand/settings.json and win.
Paths are computed on each call so tests can point XDG_* at a temp dir.
"""
import json
import os
from pathlib import Path

BACKENDS = ("local", "magnitude")
MODES = ("sandbox", "shared")
RUNTIME = {"backend": BACKENDS, "mode": MODES}  # `freehand backend|mode <value>` (and each shell's switch)

DEFAULTS = {
    "mode": "shared",                   # shared (your desktop) | sandbox (its own)
    "backend": "local",                 # local (Ollama) | magnitude (bigger models)
    "confirm": "risky",                 # always | risky | never
    "maxSteps": 30,
    "timeoutS": 300,
    "maxEdge": 1568,                    # long edge of what the model sees (ASK), in pixels
    "actPixels": 1050000,               # ACT: pixels the model sees (1366x768: Ollama's qwen3-vl makes any image
                                        # at least ~1034 tokens, so smaller costs the same, measured)
    "settleMs": 1500,                   # ACT: the longest wait for the screen to settle after actions
    "idleMs": 1500,                     # shared mode: quiet time before the AI carries on
    "delayMs": 60,                      # between input events
    "blockAction": "refuse",            # refuse | blur
    "blocklist": ["(?i)keepass", "(?i)bitwarden", "(?i)1password", "(?i)seahorse", "(?i)gnome-keyring"],
    "atspi": True,                      # the focused window's controls by name (controls.py)
    "stopOnUserInput": False,
    "stopOnClientDisconnect": False,
    "localModel": "qwen3-vl:8b",
    "localUrl": "http://127.0.0.1:11434/v1",
    "magnitudeModel": "",               # its exact id; empty = the first it has that can see
    "magnitudeUrl": "http://127.0.0.1:10100/inference/v1",
    "voice": "",                        # path to a piper .onnx voice; empty = no speech
    "sharedMove": "hyprctl",            # hyprctl (Hyprland moves the cursor) | virtual (absolute motion)
    "keepRuns": 0,                      # runs logged with their screenshots, to debug one; 0 = nothing is kept
    "dotfiles": "",                     # github.com/Boing-Git/Dotfiles, if used: its shells' commands
}


def runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    d = Path(base) / "freehand"
    d.mkdir(parents=True, exist_ok=True)
    return d


def socket_path() -> Path:
    return runtime_dir() / "freehand.sock"


def halt_path() -> Path:
    return runtime_dir() / "freehand.halted"


def pid_path() -> Path:
    return runtime_dir() / "freehand.pid"


def _read_json(path) -> dict:
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load() -> dict:
    cfg = dict(DEFAULTS)
    if os.environ.get("FREEHAND_CONFIG"):
        cfg.update({k: v for k, v in _read_json(os.environ["FREEHAND_CONFIG"]).items() if k in DEFAULTS})
    for key, value in _read_json(state_dir() / "settings.json").items():
        if value in RUNTIME.get(key, ()):
            cfg[key] = value
    return cfg


def set(key: str, value: str) -> None:
    """One of the settings changed at runtime (RUNTIME); it wins over the NixOS one from now on."""
    if value not in RUNTIME.get(key, ()):
        raise ValueError(f"{key} is one of {', '.join(RUNTIME.get(key, ()))}")
    path = state_dir() / "settings.json"
    data = _read_json(path)
    data[key] = value
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)

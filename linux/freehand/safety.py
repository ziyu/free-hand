"""What needs the user's OK before the AI does it, and the record of every run.

Risky: typed text or the AI's own words about an action naming something that deletes, sends,
buys or takes root; typing while a password is being asked for; keys that delete for good or
send. The policy (`confirm`): always (every action), risky (those, and the first action of each
run), never.
"""
import dataclasses
import json
import re
import shutil
import time

RISKY_WORDS = re.compile(r"\b(delete|remove|erase|wipe|format|send|submit|post|publish|buy|purchase|pay|"
                         r"checkout|transfer|sudo|su|rm|uninstall|shutdown|reboot|poweroff|kill)\b", re.I)
PASSWORD_PLACE = re.compile(r"password|passphrase|passcode|pin ?entry|pinentry|unlock|keyring|polkit|"
                            r"authenticat|sign ?in|log ?in|bitwarden|keepass|1password", re.I)
# on a button it presses by name, these are for the user to say yes to as well (Free Hand's list)
RISKY_LABELS = re.compile(r"\b(trash|discard|install|allow|approve|grant|authori[sz]e|confirm|sign ?in|log ?in|sign ?out|"
                          r"log ?out|empty|clear|reset|overwrite|replace|order|donate|share)\b|"
                          r"删除|移除|清空|发送|发布|购买|付款|转账|安装|允许|授权|确认|提交|登录", re.I)
RISKY_KEYS = {"shift+delete", "ctrl+return", "ctrl+enter", "shift+del"}
# the shell's commands that change files or rules (power asks by itself)
RISKY_TOOLS = {"dotfile_edit", "dotfile_new", "dotfile_remove", "dotfile_undo", "automation_save", "window_rule_add", "window_rule_remove", "power"}


def _active(context):
    try:
        a = json.loads(context).get("active") or {}
    except (ValueError, AttributeError):
        return ""
    return f"{a.get('class', '')} {a.get('title', '')}"


def risky(action, context) -> str | None:
    """Why this action needs a yes, or None."""
    if action.kind == "tool":
        return f"{action.target} changes your setup" if action.target in RISKY_TOOLS else None
    if action.kind == "press":
        m = RISKY_WORDS.search(action.label) or RISKY_LABELS.search(action.label)
        if m:
            return f"that button says \"{m.group(0).lower()}\""
    if action.kind in ("type", "fill") and PASSWORD_PLACE.search(_active(context)):
        return "it would type where a password is asked for"
    for words in (action.text if action.kind in ("type", "fill") else "", action.reason):
        m = RISKY_WORDS.search(words or "")
        if m:
            return f"it looks like it would {m.group(1).lower()} something"
    if action.kind == "key" and any(k.lower() in RISKY_KEYS for k in action.keys.split()):
        return f"{action.keys} can delete or send for good"
    return None


def describe(action) -> str:
    if action.kind == "tool":  # what a person reads: use workspace (name: music), not JSON
        try:
            args = json.loads(action.text or "{}")
        except ValueError:
            args = action.text
        what = ", ".join(f"{k}: {' '.join(map(str, v)) if isinstance(v, list) else v}"[:80]
                         for k, v in args.items()) if isinstance(args, dict) else str(args)[:80]
        return f"use {action.target}" + (f" ({what})" if what else "") + (f" — {action.reason}" if action.reason else "")
    if action.kind == "read":
        return "read the text" + (f": {action.text}" if action.text else "")
    if action.kind == "save":
        return f"add what it read to {action.target}"
    if action.kind in ("press", "fill"):
        name = f'"{action.label}"' if action.label else f"control {action.target}"
        return f"{action.kind} {name}" + (f" with: {action.text}" if action.kind == "fill" else "") + \
            (f" ({action.reason})" if action.reason else "")
    what = action.text or action.keys or action.target
    where = f" at ({action.x:.0f}, {action.y:.0f})" if action.x is not None and action.y is not None else ""
    return f"{action.kind.replace('_', ' ')}{where}" + (f": {what}" if what else "") + \
        (f" ({action.reason})" if action.reason else "")


def question(action, context, policy, first) -> str | None:
    """The question to ask before this action, or None to go ahead."""
    if policy == "never":
        return None
    why = risky(action, context)
    if why:
        return f"Let the AI {describe(action)}? {why[0].upper() + why[1:]}."
    if policy == "always" or first:
        return f"Let the AI start: {describe(action)}?"
    return None


class RunLog:
    """~/.local/state/freehand/runs/<time>/: goal.txt, actions.jsonl (a line per step), one PNG per step.
    With keep 0 (keepRuns, the default) nothing is written: not the task, the screen or what was typed."""

    def __init__(self, root, goal, keep=0):
        self.dir = None
        if not keep:
            return
        root.mkdir(parents=True, exist_ok=True)
        self.dir = root / (time.strftime("%Y%m%d-%H%M%S-") + f"{time.time_ns() % 10**9:09d}")
        self.dir.mkdir()
        (self.dir / "goal.txt").write_text(goal)
        self.n = 0
        runs = sorted(p for p in root.iterdir() if p.is_dir())
        for old in runs[:-keep]:
            shutil.rmtree(old, ignore_errors=True)

    def step(self, actions, shot, results, raw="", ms=None):
        """One step: the screen the model saw, its reply as it came, its actions, what each did
        (a missing one wasn't done) and how long each part of the step took."""
        if self.dir is None:
            return
        self.n += 1
        png = self.dir / f"{self.n:02d}.png"
        if shot is not None:
            png.write_bytes(shot.png)
        with open(self.dir / "actions.jsonl", "a") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "step": self.n,
                                "actions": [dataclasses.asdict(a) for a in actions], "screenshot": str(png),
                                "results": results, "raw": raw, "ms": ms or {}}) + "\n")

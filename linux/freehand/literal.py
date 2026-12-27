"""Exact commands, done without any model: "click Save", 'type "hello"', "search for Adele",
"press enter", "scroll down" (and their Chinese forms).

Ported from Free Hand's LiteralCommand and TextExtractor (Swift, MIT: see NOTICE). A command is
taken only when it says exactly one thing and the focused window has exactly one control it can
mean; anything else goes to the model. The same confirm questions, STOP and checks apply.
"""
import re
from dataclasses import dataclass

from .actions import Action

KEYS = {"press return": "Return", "press enter": "Return", "按回车": "Return", "回车": "Return",
        "press tab": "Tab", "按tab": "Tab", "press escape": "Escape", "press esc": "Escape", "按esc": "Escape"}
SCROLLS = {"scroll up": -1, "向上滚动": -1, "scroll down": 1, "向下滚动": 1}
CLICK = ("click ", "press ", "请点击", "点击")
QUOTES = (('"', '"'), ("“", "”"), ("「", "」"), ("'", "'"))
SEARCHES = ("search", "搜索", "查找")
_TYPE = [re.compile(p, re.I) for p in (
    r'^(?:type|enter)\s+"([^"]*)"$', r"^(?:type|enter)\s+[“「]([^”」]+)[”」]$",
    r'^(?:请)?(?:输入|键入|填写)[：:\s]*["“「]([^"”」]+)["”」][。.]?$')]
_SEARCH = [re.compile(p, re.I) for p in (
    r'^search for\s+"([^"]+)"$', r"^search for\s+[“「]([^”」]+)[”」]$", r'^search for\s+([^"“”「」\n]+)$',
    r'^(?:请)?(?:搜索|查找)[：:\s]*["“「]([^"”」]+)["”」][。.]?$', r'^(?:请)?(?:搜索|查找)\s*([^"“”「」\n]+)$')]
_MORE = re.compile(r"\b(and|then|into)\b|[\r\n\0]", re.I)  # more than one thing asked, or more than one line


@dataclass(frozen=True)
class Command:
    kind: str       # click | type | search | key | scroll
    text: str = ""
    dy: int = 0


def _first(patterns, text):
    for p in patterns:
        m = p.match(text)
        if m:
            return None if _MORE.search(m[1]) else m[1].strip() or None
    return None


def parse(goal: str) -> Command | None:
    text = goal.strip()
    low = text.lower()
    if low in KEYS:
        return Command("key", KEYS[low])
    if low in SCROLLS:
        return Command("scroll", dy=SCROLLS[low])
    for kind, patterns in (("type", _TYPE), ("search", _SEARCH)):
        value = _first(patterns, text)
        if value:
            return Command(kind, value)
    start = next((p for p in CLICK if low.startswith(p)), None)
    if start:
        label = text[len(start):].strip()
        for a, b in QUOTES:
            if len(label) > 2 and label.startswith(a) and label.endswith(b):
                return Command("click", label[1:-1])
        if label and not _MORE.search(label):
            return Command("click", label)
    return None


def _plain(name):
    return name.strip().rstrip(".…:").strip().casefold()


def _named(controls, label):
    """The one control with this name; else the one it means without "the" and "button"."""
    for want in (label, re.sub(r"^the\s+|\s+(button|link|tab|checkbox|switch|menu)$", "", label, flags=re.I)):
        found = [c for c in controls if c.pressable and c.enabled and _plain(c.name) == _plain(want)]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def _field(controls):
    """The field with the focus, else the only one there is."""
    fields = [c for c in controls if c.field and c.enabled]
    focused = [c for c in fields if c.focused]
    return focused[0] if len(focused) == 1 else fields[0] if len(fields) == 1 else None


def plan(command: Command, controls) -> list | None:
    """The actions a command means in this window, or None when it isn't clear."""
    if command.kind == "key":
        return [Action("key", keys=command.text)]
    if command.kind == "scroll":
        return [Action("scroll", dy=5 * command.dy)]
    if command.kind == "click":
        c = _named(controls, command.text)
        return [Action("press", target=str(c.id), label=c.name)] if c else None
    if command.kind == "type":
        c = _field(controls)
        return [Action("fill", target=str(c.id), label=c.name, text=command.text)] if c else None
    fields = [c for c in controls if c.field and c.enabled and any(w in c.name.lower() for w in SEARCHES)]
    if len(fields) != 1:
        return None
    c = fields[0]
    return [Action("fill", target=str(c.id), label=c.name, text=command.text), Action("key", keys="Return")]

"""The one action type every model produces and the executor runs, and the plan (a batch of
them) a model answers each step with."""
import json
import re
from dataclasses import dataclass, field

KINDS = ("screenshot", "move", "click", "double_click", "right_click", "middle_click", "drag",
         "scroll", "type", "key", "focus", "zoom", "wait", "done", "tool", "press", "fill", "read", "save")
MAX_BATCH = 6  # actions in one plan (a model asked for a few, not a script)


@dataclass
class Action:
    kind: str
    x: float | None = None          # screenshot pixels
    y: float | None = None
    x2: float | None = None         # drag end; zoom: the area's far corner
    y2: float | None = None
    button: str = "left"
    dx: int = 0                     # scroll notches, positive = right / down
    dy: int = 0
    text: str = ""                  # type: what to type; done: the answer; read: which text
    keys: str = ""                  # key: a combo like "ctrl+shift+t"
    target: str = ""                # focus: a window or workspace; tool: the command; press, fill: a control's
                                    # number; save: the file
    label: str = ""                 # press, fill: that control's name, for the question and the log
    reason: str = ""                # the model's own words, for the log and the overlay

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"unknown action {self.kind!r}")


@dataclass
class Plan:
    """One reply: actions done in order without looking in between, then one fresh frame."""
    actions: list
    expect: str = ""                                  # what the model expects to see after them
    raw: str = field(default="", compare=False)       # the reply as it came, for the run log


_SCROLL = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
def _number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"not a number: {v!r}")
    return v


def _object(text):
    """The reply's JSON object holding an action or a list of them (fences, prose and <think>
    around it are skipped)."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    decoder = json.JSONDecoder()
    for start in [m.start() for m in re.finditer(r"\{", text)]:
        try:
            obj, _ = decoder.raw_decode(text, start)
        except ValueError:
            continue
        if isinstance(obj, dict) and ("action" in obj or isinstance(obj.get("actions"), list)):
            return obj
    raise ValueError("no JSON object with an \"action\" in the reply")


def plan_from_json(text: str, size, commands=(), closer=None) -> Plan:
    """The local model's reply: {"reason", "actions": [...], "expect"}, or one bare action. Its x
    and y are per mille of the image it saw (0..1000, as Qwen-VL points): the screenshot of `size`,
    or a closer look at part of it, closer = (the screenshot's frame, the closer look's)."""
    obj = _object(text)
    items = obj["actions"] if isinstance(obj.get("actions"), list) else [obj]
    if not items or not all(isinstance(i, dict) for i in items):
        raise ValueError("actions is a list of action objects")
    reason = str(obj.get("reason", ""))  # the plan's why goes with its first action (the confirm check reads it)
    return Plan([_action(i, size, commands, "" if n else reason, closer) for n, i in enumerate(items[:MAX_BATCH])],
                str(obj.get("expect", "")), text)


def _action(obj, size, commands=(), reason="", closer=None):
    w, h = size
    if closer:  # a point on the closer look: the same spot on the screenshot
        m, c = closer
        px = lambda k: None if obj.get(k) is None else (c.ox + _number(obj[k]) * c.lw / 1000 - m.ox) * m.img_w / m.lw
        py = lambda k: None if obj.get(k) is None else (c.oy + _number(obj[k]) * c.lh / 1000 - m.oy) * m.img_h / m.lh
    else:
        px = lambda k: None if obj.get(k) is None else _number(obj[k]) * w / 1000
        py = lambda k: None if obj.get(k) is None else _number(obj[k]) * h / 1000
    kind, reason = obj["action"], str(obj.get("reason") or reason)
    if kind in ("click", "double_click", "right_click", "middle_click", "move"):
        return Action(kind, px("x"), py("y"), keys=str(obj.get("keys", "")), reason=reason)
    if kind in ("drag", "zoom"):
        return Action(kind, px("x"), py("y"), px("x2"), py("y2"), reason=reason)
    if kind == "scroll":
        dx, dy = _SCROLL.get(obj.get("direction", "down"), (0, 1))
        n = int(_number(obj.get("amount", 3)))
        return Action("scroll", px("x"), py("y"), dx=dx * n, dy=dy * n, reason=reason)
    if kind == "type":
        return Action("type", text=str(obj["text"]), reason=reason)
    if kind in ("press", "fill"):
        return Action(kind, target=str(obj["control"]), text=str(obj["text"]) if kind == "fill" else "", reason=reason)
    if kind == "read":
        return Action("read", text=str(obj.get("text", "")), reason=reason)
    if kind == "save":
        return Action("save", target=str(obj["file"]), reason=reason)
    if kind == "key":
        return Action("key", keys=str(obj["keys"]), reason=reason)
    if kind == "focus":
        return Action("focus", target=str(obj["window"]), reason=reason)
    if kind == "tool":
        if not isinstance(obj.get("args", {}), dict):
            raise ValueError("args is an object")
        return Action("tool", target=str(obj["name"]), text=json.dumps(obj.get("args", {})), reason=reason)
    if kind == "wait":
        return Action("wait", reason=reason)
    if kind == "done":
        return Action("done", text=str(obj.get("text", "")), reason=reason)
    if kind in commands:  # a command's name as the action, with "args" or its other keys (small models write both)
        args = obj["args"] if isinstance(obj.get("args"), dict) else {k: v for k, v in obj.items() if k not in ("action", "reason")}
        return Action("tool", target=kind, text=json.dumps(args), reason=reason)
    raise ValueError(f"unknown action {kind!r}")

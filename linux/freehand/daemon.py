"""freehandd: one asyncio process behind a Unix socket ($XDG_RUNTIME_DIR/freehand.sock).

Protocol: one JSON object per line. Requests carry "cmd"; replies and pushed events carry "type".
    {"cmd": "status"}                      -> {"type": "status", "state": ..., ...}
    {"cmd": "ask" | "act", "text": ...}    -> events while it runs, then {"type": "answer" | "error"}
    {"cmd": "stop"} / {"cmd": "resume"}    -> {"type": "ok", "state": ...}
    {"cmd": "subscribe"}                   -> status, then every event (the overlay)
    {"cmd": "backend", "name"?: ...}       -> {"type": "ok", "backend": ...}
    {"cmd": "controls"}                    -> {"type": "ok", "text": the focused window's controls}

States: idle, thinking, acting, paused, halted. Only `resume` leaves halted.
"""
import asyncio
import dataclasses
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import agent, config, proc
from .sandbox import Sandbox

LINE_LIMIT = 64 * 1024
CAPTURE_MODES = ("monitor", "window", "region")
GLIDE_MS = 220  # how long the AI cursor takes to reach a target before the AI acts there
# settling after actions: a glance this often; still this long after a change is settled, and
# nothing changed this long means nothing will
SETTLE_POLL_S, STILL_S, UNCHANGED_S = 0.08, 0.2, 0.6
INPUT_GRACE_S = 0.75  # a run's first moments: the keys that started it are being let go
# commands that open a window (shortcuts that do say "Open..."): the AI waits for it
OPENERS = ("app_open", "open_path", "settings_open", "automation_run")


def log(*args):
    print("freehandd:", *args, file=sys.stderr, flush=True)


def overlay_dir() -> Path:
    """The overlay's Quickshell config: the package's share dir, or the source tree's."""
    return Path(os.environ.get("FREEHAND_OVERLAY") or Path(__file__).resolve().parent.parent / "overlay")


class Daemon:
    OPEN_WAIT_S = 6   # how long a command's new window is waited for

    def __init__(self, cfg, *, input=None, tts=None):
        self.cfg = cfg
        self.input = input
        self.tts = tts
        self.task = None
        self.subscribers = set()   # the client following a run
        self.listeners = set()     # the overlay: every event, and the confirm questions
        self.confirms = {}
        self.confirm_id = 0
        self.allow_all = False     # "Allow all": no more questions until this run ends
        self.protected_rects = []
        self.reason = ""
        self.state = "halted" if config.halt_path().exists() else "idle"
        self.run_kind = None
        self.capture_mode = "monitor"
        self.sandbox = Sandbox()
        self.overlay = None
        self.overlay_cmd = ["qs", "-p", str(overlay_dir())]
        self.overlay_restart_s = 2
        self.overlay_starts = 0
        self.cursor_shown = False
        self.watcher = None
        self.idle_task = None
        self.last_user_input = 0.0
        self.run_started = 0.0
        self.resume_state = "thinking"
        self.resume_keys = ""      # the resume shortcut as bound (the settings app can change it)
        self.shell = ""            # the running shell: its mascot rides the AI's cursor
        self.ai_window = None      # shared mode: the window the AI's keys go to (address), or none
        self.a11y = None           # the accessibility bus (controls.py), once it is needed
        self.a11y_problem = ""     # why the last look at the controls gave none, if it failed
        self.seen = {}             # the controls of the last look, by number
        self.user_pointer = None   # shared mode: where your pointer was when the run began

    # ── the parts later modules provide (the tests replace them) ──
    def sandbox_display(self):
        """What ACT looks at in sandbox mode: the sandbox's WAYLAND_DISPLAY. None otherwise (ASK
        always looks at the user's own screen)."""
        if self.cfg["mode"] == "sandbox" and self.run_kind == "act":
            return self.sandbox.display
        return None

    async def prepare_act(self):
        """Points the AI's input at its target before an ACT run."""
        if self.cfg["mode"] == "sandbox":
            display = await self.sandbox.start()
            if getattr(self.input, "display", None) != display or not await self._input_alive():
                self._close_input()
                from .wayland import WaylandInput
                self.input = await asyncio.to_thread(WaylandInput, display, self.cfg["delayMs"] / 1000)
                self.input.display = display
                self.input.focus_window = self.sandbox.focus
        else:
            from . import capture, shared, userwatch
            if not isinstance(self.input, shared.SharedInput) or not await self._input_alive():
                self._close_input()
                self.input = await asyncio.to_thread(shared.SharedInput, os.environ["WAYLAND_DISPLAY"],
                                                     self.cfg["delayMs"] / 1000, self.cfg["sharedMove"])
            self.input.box = shared.layout_box(await capture.hypr("monitors"))
            from . import desktop
            self.shell = await desktop.current_shell(self.cfg)
            self.ai_window = (await self.active_window()).get("address")   # at first: the one you had
            self.user_pointer = await capture.hypr("cursorpos")
            if self.watcher is None or self.watcher.done():
                self.watcher = asyncio.ensure_future(userwatch.watch(self.on_user_input))
                self.watcher.add_done_callback(lambda t: t.cancelled() or log("can't watch your input:", t.exception()))

    async def _input_alive(self):
        """The compositor can drop the AI's input connection (a protocol error ends it): a run never
        starts on a dead one."""
        if not hasattr(self.input, "alive"):
            return True
        if await asyncio.to_thread(self.input.alive):
            return True
        log("the input connection was lost:", getattr(self.input, "lost", ""))
        return False

    def _close_input(self):
        if hasattr(self.input, "close"):
            self.input.close()
        self.input = None

    async def guard_problem(self):
        """Checked before every ACT step: the STOP button and shortcut must both still be there."""
        from . import capture, shared
        return shared.guard_problem(await capture.hypr("binds"),
                                    self.overlay is not None and self.overlay.returncode is None)

    async def glide(self, x, y):
        """Shared mode: the AI cursor glides to where the AI is about to act, before it acts."""
        self.cursor_shown = True
        self.broadcast({"type": "cursor", "x": x, "y": y, "ms": GLIDE_MS, "mascot": self.shell})
        await asyncio.sleep(GLIDE_MS / 1000)

    async def locked(self):
        """The lock screen is up (whichever shell runs it)."""
        from . import desktop
        return await desktop.locked(self.cfg)

    async def execute(self, action, shot):
        from . import desktop, executor
        if await self.locked():  # checked at each action: the screen can lock while the model thinks
            raise RuntimeError("the screen is locked, so I stopped: I never act at the lock screen")
        if action.kind == "tool":
            return await self.run_tool(action)
        while self.state == "paused":   # the user has the controls
            await asyncio.sleep(0.05)
        sandboxed = self.sandbox_display() is not None
        dots = not sandboxed and desktop.there(self.cfg)
        if action.kind == "key" and dots and not action.target and len(action.keys.split()) == 1:
            # Hyprland runs its binds for real keys only: a combo bound there runs as that
            # shortcut, as the user's own press would; any other key is typed
            before = await self._addresses()
            r = await desktop.run(self.cfg, "shortcut_run", {"name": action.keys})
            if not str(r.get("result", "")).startswith("no shortcut"):
                return await self._command("shortcut_run", {"name": action.keys}, r, before)
        if action.kind in ("press", "fill"):
            return await self._control(action, shot, sandboxed)
        if action.kind == "focus" and dots:  # the layout's way: the canvas pans, the columns scroll
            return await self._command("window_show", {"app": action.target})
        if action.kind == "focus":
            try:
                await self.input.focus_window(action.target)
            except (RuntimeError, TimeoutError) as e:
                return f"refused: {e}"
            if not sandboxed:
                self.ai_window = (await self.active_window()).get("address")
            return "focus done"
        if action.kind in ("type", "key") and not sandboxed:
            problem = await self._keys_target()
            if problem:
                return f"refused: {problem}"
        try:
            if sandboxed:  # absolute motion spans the sandbox's one output, which is the whole shot
                f = shot.frame
                self.input.box = (f.ox, f.oy, f.lw, f.lh)
                return await executor.execute(action, shot, self.input)
            note = await executor.execute(action, shot, self.input, protected=self.protected_rects,
                                          on_point=self.glide)
            if action.kind in ("click", "double_click", "right_click", "middle_click", "drag"):
                await self._pick_clicked(*shot.frame.to_layout(action.x, action.y))
            elif action.kind == "move":  # focus follows the mouse: hovering a window gives it the keys
                await self._pick_clicked(*shot.frame.to_layout(action.x, action.y), keep=True)
            return note
        except executor.Refused as e:
            return f"refused: {e}"  # the model hears why and tries something else
        except ConnectionError as e:  # dropped mid-run: a fresh connection, and the model tries again
            log("the input connection dropped:", e)
            self._close_input()
            await self.prepare_act()
            return "that didn't reach the screen (the input connection dropped, and is back): try it again"

    # ── the focused window's controls (controls.py) ──
    async def focused_app(self):
        """The focused window's process, title and place, and the words the blocklist looks at."""
        if self.sandbox_display():
            w = await self.sandbox.focused()
        else:
            w = await self.active_window()
        return w if w.get("pid") else {}

    async def offer_controls(self):
        """Asks apps to offer their controls (Qt, Firefox and Chromium only do once asked)."""
        from . import controls
        try:
            self.a11y = controls.Desktop()
            await self.a11y.connect()
        except Exception as e:
            self.a11y = None
            log("no accessibility bus, so no controls by name:", str(e) or type(e).__name__)

    async def controls(self) -> list:
        """What the focused window can be asked to do by name; [] when it offers nothing."""
        self.seen, self.a11y_problem = {}, ""
        if not self.cfg["atspi"]:
            return []
        from . import controls
        try:
            w = await self.focused_app()
            name = f"{w.get('class', '')} {w.get('title', '')}"
            if not w or any(re.search(p, name) for p in self.cfg["blocklist"]):
                return []
            if self.a11y is None:
                self.a11y = controls.Desktop()
            found = await self.a11y.read(w["pid"], w.get("title", ""))
        except Exception as e:  # no accessibility bus, or an app that breaks on it: the screenshot still works
            problem = str(e) or type(e).__name__
            log("can't read the window's controls:", problem)
            self.a11y, self.a11y_problem = None, problem
            return []
        self.seen = {str(c.id): c for c in found}
        return found

    async def window_text(self) -> str:
        """The focused window's own words, as its app gives them; "" when it gives none."""
        if not await self.controls() or self.a11y is None:  # (that one knows the blocklist)
            return ""
        try:
            w = await self.focused_app()
            return await self.a11y.words(w["pid"], w.get("title", ""))
        except Exception as e:
            log("can't read the window's text:", str(e) or type(e).__name__)
            return ""

    async def _control(self, action, shot, sandboxed):
        """Presses or fills one of the controls of the last look, if it is still what was seen."""
        from . import controls
        c = self.seen.get(str(action.target))
        if c is None or not (c.field if action.kind == "fill" else c.pressable):
            return f"refused: {action.target} is not a control you can {action.kind}: use a number from the list"
        if action.kind == "fill" and re.search(r"[\r\n\0]", action.text):
            return "refused: fill takes one line of text"
        try:
            c = await self.a11y.now(c)
            if not c.enabled:
                return f"refused: \"{c.name}\" is greyed out"
            if not sandboxed:
                await self._show_at(c)
            if action.kind == "press":
                return "press done" if await self.a11y.press(c) else "refused: it didn't take the press: click it instead"
            focused = await self.a11y.focus(c)
            if await self.a11y.write(c, action.text):
                return "fill done: it holds exactly that text"
            # its app takes text only from the keyboard: the field must have it, before and after select-all
            if not focused:
                return "refused: the field didn't take the focus, so nothing was typed: click it, then type"
            problem = None if sandboxed else await self._keys_target()
            if problem:
                return f"refused: {problem}"
            await self.input.key("ctrl+a")
            if not (await self.a11y.now(c)).focused:
                return "refused: the focus left the field, so nothing was typed"
            await self.input.type_text(action.text)
            await asyncio.sleep(0.1)
            if await self.a11y.text(c) == action.text:
                return "fill done: it holds exactly that text"
            return "fill -> error: the field holds something else now: check it"
        except controls.Gone as e:
            return f"refused: {e}: look again"

    async def _show_at(self, c):
        """The AI cursor goes to the control, so you see what it uses. It is only shown there:
        the press itself needs no pointer."""
        at, w = await self.a11y.middle(c), await self.active_window()
        if at and w.get("at"):
            await self.glide(w["at"][0] + at[0], w["at"][1] + at[1])

    async def run_tool(self, action):
        """One of the shell's own commands (scripts/parts/tools.py), on the user's desktop."""
        try:
            args = json.loads(action.text or "{}")
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            return f"refused: the arguments for {action.target} are not a JSON object"
        return await self._command(action.target, args)

    async def _command(self, name, args, r=None, before=None):
        """Runs a command (unless r is its result already) and says how it went. One that asks
        first (power, a shortcut that suspends...) asks through the confirm box. In shared mode a
        window it opens is waited for, brought to the front and given the AI's keys; one it shows
        gets them too."""
        from . import desktop
        shared_mode = self.sandbox_display() is None
        if before is None and shared_mode:
            before = await self._addresses()
        r = r or await desktop.run(self.cfg, name, args)
        if r.get("kind") == "confirm":
            if not await self.confirm(f"{r.get('result')} (the AI asks)"):
                return f"{name}: the user said no"
            r = await desktop.run(self.cfg, name, args, confirmed=True)
        note = f"{name} -> {r.get('kind')}: {json.dumps(r.get('result'), ensure_ascii=False)[:1500]}"
        if shared_mode and r.get("kind") == "ok":
            if name == "window_show":
                self.ai_window = (await self.active_window()).get("address")
            elif name in OPENERS or "open" in str(r.get("result", "")).lower():
                opened = await self._opened(before)
                if opened:
                    note += f"; {opened} opened, is in front and has the keys"
        return note

    # ── the windows (the tests replace these three) ──
    async def windows(self):
        from . import capture
        return await capture.hypr("clients")

    async def active_window(self):
        from . import capture
        try:
            return await capture.hypr("activewindow") or {}
        except (RuntimeError, OSError, ValueError, TimeoutError):
            return {}

    async def focus_address(self, address):
        from . import shared
        await shared.dispatch(f'hl.dsp.focus({{ window = "address:{address}" }})')

    async def _addresses(self):
        try:
            return {c["address"] for c in await self.windows()}
        except (RuntimeError, OSError, ValueError, TimeoutError):
            return set()

    async def _opened(self, before):
        """The window a command opened (an app takes a moment to show one), brought into view and
        made the one the AI types in: its class, or "" if none came."""
        from . import desktop
        end = time.monotonic() + self.OPEN_WAIT_S
        while time.monotonic() < end:
            try:
                new = [c for c in await self.windows() if c["address"] not in before]
            except (RuntimeError, OSError, ValueError, TimeoutError):
                new = []
            if new:
                c = min(new, key=lambda c: c.get("focusHistoryID", 99))
                await desktop.run(self.cfg, "window_show", {"app": "address:" + c["address"]})
                self.ai_window = c["address"]
                return c.get("class") or "a window"
            await asyncio.sleep(0.25)
        return ""

    async def _pick_clicked(self, x, y, keep=False):
        """A click into a window makes it the one the AI types in; a click on no window (the
        desktop, a bar) picks none, so the keys can't wander into whatever had the focus. keep: a
        hover, which picks the window it focused but never unpicks one."""
        await asyncio.sleep(0.05)  # the compositor takes the click first
        a = await self.active_window()
        (ax, ay), (aw, ah) = a.get("at", (0, 0)), a.get("size", (0, 0))
        inside = a and ax <= x < ax + aw and ay <= y < ay + ah
        if inside or not keep:
            self.ai_window = a.get("address") if inside else None

    async def _keys_target(self):
        """Keys and text go only into the window the AI picked: the one it clicked into, showed or
        opened (at first, the one you had). Focus that drifted away is put back first. With none
        picked, the reason it refuses."""
        a = await self.active_window()
        if not self.ai_window:
            return (f"the keys would go to {a.get('class') or 'no window'}, which you didn't pick: click into "
                    "the window you mean, or bring it up (window_show, or focus), first")
        if a.get("address") != self.ai_window:
            try:
                await self.focus_address(self.ai_window)
            except (RuntimeError, OSError, TimeoutError):
                self.ai_window = None
                return "the window you were typing in is gone: pick one again"
            await asyncio.sleep(0.05)
        return None

    async def finish_act(self):
        """The run over: your pointer back where it was (shared mode), unless you moved it. Only
        now, not after each action: Hyprland's focus follows the mouse, so putting it back each
        time took the focus (and the AI's typing) to the window under your pointer."""
        if self.cursor_shown:  # the last action can be the run's last (max steps, timeout, an error)
            self.cursor_shown = False
            self.broadcast({"type": "cursor", "hide": True})
        pos, self.user_pointer = self.user_pointer, None
        if pos and self.last_user_input < self.run_started + INPUT_GRACE_S:
            from . import shared
            try:
                await shared.dispatch(f"hl.dsp.cursor.move({{ x = {pos['x']}, y = {pos['y']} }})")
            except (RuntimeError, OSError, TimeoutError):
                pass

    async def _hide_cursor(self):
        if self.cursor_shown:  # the model never sees the AI cursor
            self.cursor_shown = False
            self.broadcast({"type": "cursor", "hide": True})
            await asyncio.sleep(0.06)

    async def capture(self, mode="monitor", pixels=None):
        from . import capture
        sandboxed = self.sandbox_display() is not None
        await self._hide_cursor()
        return await capture.grab(self.cfg, mode, sandbox_env=self.sandbox.env() if sandboxed else None,
                                  protected=() if sandboxed else self.protected_rects, pixels=pixels)

    async def glance(self, frame):
        """A small grey look at what frame covers: only to tell whether the screen still changes."""
        from . import capture
        sandboxed = self.sandbox_display() is not None
        return await capture.glance(frame, sandbox_env=self.sandbox.env() if sandboxed else None,
                                    protected=() if sandboxed else self.protected_rects)

    async def settle(self, before, frame):
        """After actions, until what they did shows: the screen changes and then holds still, or
        it doesn't change for a while. Never longer than settleMs; never a fixed sleep."""
        from . import capture
        await self._hide_cursor()
        start = quiet = time.monotonic()
        changed = False
        while time.monotonic() - start < self.cfg["settleMs"] / 1000:
            await asyncio.sleep(SETTLE_POLL_S)
            now = await self.glance(frame)
            if capture.moved(before, now):
                before, changed, quiet = now, True, time.monotonic()
            elif time.monotonic() - quiet >= (STILL_S if changed else UNCHANGED_S):
                return

    # ── shared mode: the user's hands come first ──
    def on_user_input(self):
        """Called for every event of the user's own keyboards and mice."""
        self.last_user_input = time.monotonic()
        if self.run_kind != "act" or self.cfg["mode"] != "shared" or self.state not in ("thinking", "acting"):
            return
        if self.last_user_input - self.run_started < INPUT_GRACE_S:
            return  # letting go of the keys that started the run
        if self.cfg["stopOnUserInput"]:
            return self.stop("you used the mouse or keyboard")
        self.resume_state = self.state
        self.set_state("paused")
        if self.input:
            self.input.paused = True
            self.input.let_go()
        if self.idle_task is None or self.idle_task.done():
            self.idle_task = asyncio.ensure_future(self._carry_on_when_idle())

    async def _carry_on_when_idle(self):
        while self.state == "paused":
            wait = self.last_user_input + self.cfg["idleMs"] / 1000 - time.monotonic()
            if wait <= 0:
                return self._unpause()
            await asyncio.sleep(wait)

    def _unpause(self):
        if self.state != "paused":
            return
        if self.input:
            self.input.paused = False
        self.state = self.resume_state
        self.broadcast({"type": "state", "state": self.state})

    async def context(self):
        from . import context
        return await context.describe(self.sandbox.env() if self.sandbox_display() else None)

    def backend(self):
        from . import backends
        return backends.make(self.cfg)

    # ── state ──
    def status(self):
        return {"type": "status", "state": self.state, "reason": self.reason,
                "backend": self.cfg["backend"], "mode": self.cfg["mode"], "resumeKeys": self.resume_keys}

    async def read_resume_keys(self):
        """At start and whenever a halted daemon is asked for something: what the overlay and the
        errors name as the way back."""
        from . import desktop
        self.resume_keys = await desktop.keys_of("FreehandResumeBind") or self.resume_keys

    def broadcast(self, event):
        """To the overlay (listeners) and to the client following a run (subscribers)."""
        line = (json.dumps(event) + "\n").encode()
        for group in (self.listeners, self.subscribers):
            for w in list(group):
                if w.is_closing():
                    group.discard(w)
                else:
                    w.write(line)

    async def confirm(self, question, body=None):
        """Yes or No from the overlay's confirm box (a rect the AI can't click). Nobody to ask,
        or no answer in two minutes, is no. After "Allow all", yes for the rest of the run.
        body: text that is about to be written to a file, shown whole."""
        if self.allow_all:
            return True
        if not self.listeners:
            return False
        self.confirm_id += 1
        cid = self.confirm_id
        self.confirms[cid] = asyncio.get_running_loop().create_future()
        self.broadcast({"type": "confirm", "id": cid, "question": question, "body": body or ""})
        try:
            return await asyncio.wait_for(self.confirms[cid], 120 if body is None else 600)
        except TimeoutError:
            return False
        finally:
            del self.confirms[cid]
            self.broadcast({"type": "confirmed", "id": cid})

    def answer_confirm(self, cid, yes, every=False):
        fut = self.confirms.get(cid)
        if fut and not fut.done():
            self.allow_all = self.allow_all or bool(yes and every)
            fut.set_result(bool(yes))

    def set_state(self, state):
        # nothing but resume() leaves halted, so a run that is still unwinding can't undo a STOP
        if self.state == "halted" or self.state == state:
            return
        if self.state == "paused" and state in ("thinking", "acting"):
            self.resume_state = state  # it goes on as that once the user lets go
            return
        self.state = state
        self.broadcast({"type": "state", "state": state})

    def _halt(self, reason):
        """The part of STOP that needs no event loop: safe inside a signal handler."""
        self.state = "halted"
        self.reason = reason
        try:
            config.halt_path().write_text(reason)
        except OSError as e:
            log("can't write the halt marker:", e)
        for undo in (getattr(self.input, "release_all", None), getattr(self.tts, "stop", None), proc.kill_all):
            if undo:
                try:
                    undo()
                except Exception as e:  # one failing part must not keep the others from stopping
                    log("stop:", e)

    def stop(self, reason="stop"):
        self._halt(reason)
        if self.task and not self.task.done():
            self.task.cancel()
        self.broadcast({"type": "state", "state": "halted", "reason": reason, "resumeKeys": self.resume_keys})
        self.broadcast({"type": "cursor", "hide": True})

    def resume(self):
        self._unpause()
        if self.input:
            self.input.paused = False  # a pause that a STOP cut short ends here too
        config.halt_path().unlink(missing_ok=True)
        if hasattr(self.input, "unblock"):
            self.input.unblock()
        if self.state == "halted":
            self.state, self.reason = "idle", ""
            self.broadcast({"type": "state", "state": "idle"})

    def install_signal_handler(self):
        """SIGUSR1 = STOP, even when the event loop is stuck: Python runs the handler between
        bytecodes (and after an interrupted system call), not on the loop."""
        loop = asyncio.get_running_loop()

        def on_signal(signum, frame):
            self._halt("signal")
            loop.call_soon_threadsafe(self.stop, "signal")
        signal.signal(signal.SIGUSR1, on_signal)

    # ── runs ──
    def start(self, kind, text, capture_mode="monitor"):
        if self.state == "halted":
            raise RuntimeError("halted: run `freehand resume` first")
        if self.task and not self.task.done():
            raise RuntimeError("busy: another request is running")
        self.capture_mode = capture_mode if kind == "ask" else "monitor"  # ACT sees the whole screen
        self.run_kind = kind
        self.run_started = time.monotonic()
        self.allow_all = False     # an "Allow all" covers one run only
        if self.input:
            self.input.paused = False  # a pause belongs to the run it happened in
        run = agent.run_act if kind == "act" else agent.run_ask
        self.task = asyncio.ensure_future(self._run(run, text))
        return self.task

    async def _run(self, run, text):
        try:
            event = {"type": "answer", "text": await run(self, text)}
        except asyncio.CancelledError:
            event = {"type": "error", "text": f"stopped ({self.reason or 'cancelled'})"}
        except TimeoutError:
            event = {"type": "error", "text": "took too long, gave up"}
        except Exception as e:
            log(f"{type(e).__name__}: {e}")
            event = {"type": "error", "text": str(e) or type(e).__name__}
        if self.tts and self.state != "halted":  # how it ended, said out loud (not after STOP: you know)
            self.tts.say(event["text"].split("\n\nWhat I did:")[0])  # the steps are for reading
        self.set_state("idle")
        self.broadcast(event)  # the overlay shows how it ended (a keybind run has no terminal)
        return event

    # ── socket ──
    @staticmethod
    def _send(writer, event):
        if not writer.is_closing():
            writer.write((json.dumps(event) + "\n").encode())

    async def handle(self, reader, writer):
        try:
            while True:
                try:
                    line = await reader.readuntil(b"\n")
                except asyncio.IncompleteReadError:
                    break
                except asyncio.LimitOverrunError:
                    self._send(writer, {"type": "error", "text": "request too long"})
                    break
                try:
                    req = json.loads(line)
                    cmd = req["cmd"]
                except (ValueError, KeyError, TypeError):
                    self._send(writer, {"type": "error", "text": "send one JSON object per line, with a \"cmd\""})
                    continue
                await self.dispatch(cmd, req, reader, writer)
                await writer.drain()
                if cmd in ("ask", "act"):
                    break
        except ConnectionError:
            pass
        finally:
            self.subscribers.discard(writer)
            self.listeners.discard(writer)
            writer.close()

    async def dispatch(self, cmd, req, reader, writer):
        send = lambda event: self._send(writer, event)
        if cmd == "status":
            send(self.status())
        elif cmd == "stop":
            self.stop(str(req.get("reason") or "user"))
            send({"type": "ok", "state": self.state})
        elif cmd == "resume":
            self.resume()
            send({"type": "ok", "state": self.state})
        elif cmd == "subscribe":
            self.listeners.add(writer)
            send(self.status())
        elif cmd == "confirm":
            self.answer_confirm(req.get("id"), req.get("yes") is True, req.get("all") is True)
            send({"type": "ok"})
        elif cmd in config.RUNTIME:  # backend, mode
            if req.get("name"):
                if cmd == "mode" and self.task and not self.task.done():
                    return send({"type": "error", "text": "busy: a run is going; switch after it"})
                try:
                    config.set(cmd, req["name"])
                except ValueError as e:
                    return send({"type": "error", "text": str(e)})
                self.cfg[cmd] = req["name"]
                self.broadcast(self.status())
            send({"type": "ok", cmd: self.cfg[cmd]})
        elif cmd == "overlay":
            try:
                rects = [tuple(float(v) for v in r) for r in req["rects"]]
                if any(len(r) != 4 or isinstance(v, bool) for r in req["rects"] for v in r):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                return send({"type": "error", "text": "rects is a list of [x, y, w, h]"})
            self.protected_rects = [tuple(int(v) if v == int(v) else v for v in r) for r in rects]
            send({"type": "ok"})
        elif cmd == "prompt":
            if self.state == "halted":  # said on the overlay too: a keybind has no terminal
                await self.read_resume_keys()
                why = {"type": "error", "resumeKeys": self.resume_keys,
                       "text": f"Stopped: {self.resume_keys or '`freehand resume`'}, or Resume above, carries on."}
                self.broadcast(why)
                return send(why)
            if self.task and not self.task.done():
                return send({"type": "error", "text": "busy: another request is running"})
            self.broadcast({"type": "prompt", "mode": "act" if req.get("mode") == "act" else "ask"})
            send({"type": "ok"})
        elif cmd in ("ask", "act"):
            text = str(req.get("text", "")).strip()
            if not text:
                return send({"type": "error", "text": f"{cmd} what? Give it some words."})
            try:
                task = self.start(cmd, text, req.get("mode") if req.get("mode") in CAPTURE_MODES else "monitor")
            except RuntimeError as e:
                return send({"type": "error", "text": str(e)})
            await self._follow(task, reader, writer)
        elif cmd == "say":
            text = str(req.get("text", "")).strip()
            if not self.tts:
                return send({"type": "error", "text": "no voice set (services.freehand.voice)"})
            if not text:
                return send({"type": "error", "text": "say what? Give it some words (or select some text)."})
            self.tts.say(text)
            send({"type": "ok"})
        elif cmd == "sandbox":
            try:
                send({"type": "ok", "text": await self.sandbox_cmd(req.get("action"), req.get("command") or [])})
            except Exception as e:
                send({"type": "error", "text": str(e)})
        elif cmd == "controls":
            from .controls import listing
            text = listing(await self.controls())
            send({"type": "ok", "text": text or "the focused window offers no controls by name"
                  + (f" ({self.a11y_problem})" if self.a11y_problem else "")})
        elif cmd == "shot":
            try:
                shot = await self.capture(req.get("mode") if req.get("mode") in CAPTURE_MODES else "monitor")
            except Exception as e:
                return send({"type": "error", "text": str(e)})
            send({"type": "ok", "path": self._save_shot(shot), "frame": dataclasses.asdict(shot.frame)})
        else:
            send({"type": "error", "text": f"unknown cmd {cmd!r}"})

    async def sandbox_cmd(self, action, command):
        if action == "start":
            return "the sandbox runs on " + await self.sandbox.start()
        if action == "stop":
            if self.task and not self.task.done() and self.sandbox_display():
                self.stop("the sandbox was closed")
            if getattr(self.input, "display", None) == self.sandbox.display:
                self._close_input()
            await self.sandbox.stop()
            return "the sandbox is closed"
        if action == "show":
            await proc.run(["hyprctl", "dispatch", 'hl.dsp.workspace.toggle_special("freehand")'], timeout=5)
            return "ok"
        if action == "run":
            if not command:
                raise RuntimeError("run what? e.g. freehand sandbox run foot")
            await self.sandbox.start()
            await self.sandbox.run([str(c) for c in command])
            return f"started {command[0]} in the sandbox"
        if action == "shot":
            from . import capture
            await self.sandbox.start()
            shot = await capture.grab(self.cfg, sandbox_env=self.sandbox.env())
            return self._save_shot(shot)
        raise RuntimeError(f"unknown sandbox action {action!r}")

    @staticmethod
    def _save_shot(shot):
        path = config.state_dir() / "shots" / time.strftime("%Y%m%d-%H%M%S.png")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(shot.png)
        return str(path)

    async def _follow(self, task, reader, writer):
        """Streams the run's events to the client that asked, until the answer, or until that
        client hangs up (which is STOP when stopOnClientDisconnect is on). The connection
        carries this one run: anything else it sends meanwhile is ignored, and it closes after."""
        self.subscribers.add(writer)
        gone = None
        try:
            while True:
                gone = asyncio.ensure_future(reader.read(1))
                done, _ = await asyncio.wait({task, gone}, return_when=asyncio.FIRST_COMPLETED)
                if task in done:
                    self.subscribers.discard(writer)
                    self._send(writer, {"type": "error", "text": f"stopped ({self.reason})"}
                               if task.cancelled() else task.result())
                    return
                # it hung up: an end, or a reset when it left with events unread (Ctrl+C mid-run)
                if gone.exception() is not None or gone.result() == b"":
                    if self.cfg["stopOnClientDisconnect"]:
                        self.stop("the client that started it went away")
                    return
        finally:
            self.subscribers.discard(writer)
            if gone:  # also collects a broken-pipe error it may have ended with
                gone.cancel()
                await asyncio.gather(gone, return_exceptions=True)

    async def keep_overlay(self):
        """The overlay (STOP button, status, AI cursor; a separate Quickshell instance) runs as
        long as the daemon does. Losing it during a run is STOP: its button is gone."""
        env = {k: v for k, v in os.environ.items() if k != "QML_IMPORT_PATH"}
        env.setdefault("FREEHAND_CLI", shutil.which("freehand") or "freehand")
        env.setdefault("FREEHAND_DOTFILES", os.path.expanduser(self.cfg["dotfiles"]))  # the shells' mascot
        while True:
            self.overlay = await asyncio.create_subprocess_exec(*self.overlay_cmd, env=env,
                                                                stdin=subprocess.DEVNULL)
            self.overlay_starts += 1
            code = await self.overlay.wait()
            if self.state in ("thinking", "acting", "paused"):
                self.stop("the overlay (and its STOP button) went away")
            log(f"overlay exited ({code}), starting it again")
            await asyncio.sleep(self.overlay_restart_s)

    async def serve_on(self, path):
        path = Path(path)
        path.unlink(missing_ok=True)
        server = await asyncio.start_unix_server(self.handle, str(path), limit=LINE_LIMIT)
        os.chmod(path, 0o600)
        return server

    async def serve(self):
        server = await self.serve_on(config.socket_path())
        config.pid_path().write_text(str(os.getpid()))
        self.install_signal_handler()
        quit_ = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, quit_.set)
        await self.read_resume_keys()
        if self.cfg["atspi"]:  # now, so apps opened from here on offer their controls
            await self.offer_controls()
        log("listening on", config.socket_path(), "state", self.state)
        keeper = asyncio.ensure_future(self.keep_overlay())
        await quit_.wait()
        if self.input:
            self.input.release_all()
        keeper.cancel()
        if self.overlay and self.overlay.returncode is None:
            self.overlay.terminate()
        await self.sandbox.stop()
        server.close()


def main():
    cfg = config.load()
    tts = None
    if cfg["voice"]:
        from .tts import Piper
        try:
            tts = Piper(cfg["voice"])
        except (OSError, ValueError, KeyError) as e:
            log(f"no speech: can't read the voice {cfg['voice']} ({e})")
    asyncio.run(Daemon(cfg, tts=tts).serve())


if __name__ == "__main__":
    main()

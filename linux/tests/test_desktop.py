"""The shell's own commands (scripts/parts/tools.py) as actions, with a fake tools.py."""
import asyncio
import json
import os
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import contextlib

from freehand import config, desktop, safety
from freehand.capture import Shot
from freehand.geometry import Frame
from freehand.actions import Action, plan_from_json
from helpers import FakeDaemon, private_runtime
from test_keymap import Recorder

FAKE_TOOLS = textwrap.dedent('''\
    import json, sys
    TOOLS = [{"type": "function", "function": {"name": "media", "description": "Play or pause music.",
              "parameters": {"type": "object", "properties": {"action": {"type": "string"}}, "required": ["action"]}}},
             {"type": "function", "function": {"name": "power", "description": "Lock, suspend, reboot.",
              "parameters": {"type": "object", "properties": {"action": {"type": "string"}}}}}]
    sys.argv.pop(1)  # "tools": the dotfiles command's part
    if sys.argv[1] == "list":
        print(json.dumps(TOOLS))
    else:
        name, args = sys.argv[2], json.loads(sys.argv[3])
        open(sys.argv[0] + ".log", "a").write(json.dumps([name, args, "--yes" in sys.argv]) + "\\n")
        if name == "power" and "--yes" not in sys.argv:
            print(json.dumps({"kind": "confirm", "result": "Restart the computer?"}))
        elif name == "shortcut_run" and args["name"] != "super+z":
            print(json.dumps({"kind": "error", "result": "no shortcut " + repr(args["name"])}))
        else:
            print(json.dumps({"kind": "ok", "result": {"did": name, **args}}))
''')


class DesktopTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        private_runtime(self)
        # a CI machine can itself be a systemd service: the commands run here as in a terminal
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("INVOCATION_ID", None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name) / "scripts"
        (d / "parts").mkdir(parents=True)
        (d / "dotfiles").write_text(FAKE_TOOLS)
        (d / "parts" / "context.md").write_text("Dial-E is the dial shell. Super + A opens the assistant.")
        self.log = d / "dotfiles.log"
        self.cfg = dict(config.load(), dotfiles=tmp.name)
        desktop._specs.clear()

    async def test_the_commands_and_the_knowledge(self):
        specs = await desktop.specs(self.cfg)
        self.assertEqual([s["name"] for s in specs], ["media", "power"])
        self.assertIn("required", specs[0]["parameters"])
        text = await desktop.knowledge(self.cfg)
        self.assertIn("Dial-E is the dial shell", text)
        self.assertIn("This computer", text)
        self.assertNotIn("The shell running now", text)  # no scripts/shell here

    async def test_the_knowledge_names_the_running_shell_and_its_actions(self):
        shell = Path(self.cfg["dotfiles"]) / "scripts" / "shell"
        shell.write_text("#!/bin/sh\necho droplet\n")
        shell.chmod(0o755)
        text = await desktop.knowledge(self.cfg)
        self.assertIn("The shell running now: droplet.", text)
        self.assertIn("shell_actions", text)  # the fake tools.py's answer to shell_actions

    async def test_the_knowledge_has_the_real_shortcuts(self):
        from unittest import mock
        bin_ = Path(self.cfg["dotfiles"]) / "bin"
        bin_.mkdir()
        (bin_ / "omniformis").write_text("#!/bin/sh\necho '" + json.dumps({"binds": [
            {"key": "MusicWorkspaceBind", "description": "Toggle the music workspace", "resolved": ["SUPER + Z"]},
            {"key": "Unbound", "description": "Nothing", "resolved": []}]}) + "'\n")
        (bin_ / "omniformis").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"}):
            text = await desktop.knowledge(self.cfg)
        self.assertIn("SUPER + Z: Toggle the music workspace", text)
        self.assertNotIn("Nothing", text)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"}):
            self.assertEqual(await desktop.keys_of("MusicWorkspaceBind"), "SUPER + Z")
            self.assertEqual(await desktop.keys_of("Missing"), "")

    async def test_a_command_runs_with_its_arguments(self):
        r = await desktop.run(self.cfg, "media", {"action": "play"})
        self.assertEqual(r, {"kind": "ok", "result": {"did": "media", "action": "play"}})

    async def test_under_the_service_it_has_its_own_scope_and_the_session_path(self):
        from unittest import mock
        seen = []

        async def fake_run(cmd, env=None, timeout=None, check=True):
            seen.append((list(map(str, cmd)), env))
            return b"PATH=/home/u/.local/bin:/usr/bin\n" if cmd[0] == "systemctl" else b'{"kind": "ok", "result": 1}'
        desktop._path = None
        self.addCleanup(setattr, desktop, "_path", None)
        with mock.patch.dict(os.environ, {"INVOCATION_ID": "x"}), mock.patch.object(desktop.proc, "run", fake_run):
            self.assertEqual((await desktop.run(self.cfg, "media", {}))["kind"], "ok")
        cmd, env = seen[-1]
        self.assertEqual(cmd[:3], ["systemd-run", "--user", "--scope"])
        self.assertTrue(env["PATH"].startswith("/home/u/.local/bin:/usr/bin:"))

    async def test_missing_tools_is_a_plain_error(self):
        cfg = dict(self.cfg, dotfiles="/nonexistent")
        self.assertEqual(await desktop.specs(cfg), [])
        self.assertEqual((await desktop.run(cfg, "media", {}))["kind"], "error")

    async def test_the_daemon_runs_a_tool_action(self):
        d = FakeDaemon(self.cfg, input=Recorder())
        note = await d.execute(Action("tool", target="media", text='{"action": "play"}'), None)
        self.assertIn('"did": "media"', note)

    async def test_a_command_that_asks_first_goes_through_the_confirm_box(self):
        d = FakeDaemon(self.cfg, input=Recorder())
        note = await d.execute(Action("tool", target="power", text='{"action": "reboot"}'), None)
        self.assertIn("said no", note)                      # nobody to ask: no
        self.assertEqual([json.loads(l)[2] for l in self.log.read_text().splitlines()], [False])

    async def test_a_bound_key_runs_as_its_shortcut_and_any_other_is_typed(self):
        class Keys(Recorder):
            @contextlib.asynccontextmanager
            async def burst(self, user_moved):
                yield
        d = FakeDaemon(dict(self.cfg, mode="shared"), input=Keys())
        d.ai_window, d.fake_active = "0x1", {"address": "0x1"}   # the window the keys go to
        shot = Shot(b"", Frame(0, 0, 100, 100, 100, 100))
        self.assertIn("shortcut_run -> ok", await d.execute(Action("key", keys="super+z"), shot))
        self.assertEqual(d.input.typed(), [])
        self.assertEqual(await d.execute(Action("key", keys="ctrl+l"), shot), "key done")
        self.assertIn(ord("l"), d.input.typed())  # keysyms

    async def test_a_dropped_input_connection_is_a_retry_not_a_crash(self):
        class Dropped(Recorder):
            @contextlib.asynccontextmanager
            async def burst(self, user_moved):
                yield

            def _button(self, code, state):
                raise BrokenPipeError(32, "Broken pipe")
        d = FakeDaemon(dict(self.cfg, mode="shared"), input=Dropped())
        prepared = []

        async def prepare_act():
            prepared.append(1)
        d.prepare_act = prepare_act
        note = await d.execute(Action("click", 10, 10), Shot(b"", Frame(0, 0, 100, 100, 100, 100)))
        self.assertIn("try it again", note)
        self.assertEqual(prepared, [1])          # a fresh connection for the next step
        self.assertIsNone(d.input)

    async def test_focus_brings_the_window_into_view_the_layouts_way(self):
        d = FakeDaemon(dict(self.cfg, mode="shared"), input=Recorder())
        self.assertIn("window_show -> ok", await d.execute(Action("focus", target="spotify"), None))
        self.assertEqual(json.loads(self.log.read_text().splitlines()[-1])[:2], ["window_show", {"app": "spotify"}])

    async def test_without_the_dotfiles_keys_and_focus_still_work(self):
        class Hypr(Recorder):
            @contextlib.asynccontextmanager
            async def burst(self, user_moved):
                yield

            async def focus_window(self, target):
                if target != "firefox":
                    raise RuntimeError(f"no window matches {target!r}")
                d.fake_active = {"address": "0xfox"}
        d = FakeDaemon(dict(self.cfg, dotfiles="/nonexistent", mode="shared"), input=Hypr())
        d.ai_window, d.fake_active = "0x1", {"address": "0x1"}
        shot = Shot(b"", Frame(0, 0, 100, 100, 100, 100))
        self.assertEqual(await d.execute(Action("key", keys="ctrl+l"), shot), "key done")
        self.assertIn(ord("l"), d.input.typed())
        self.assertEqual(await d.execute(Action("focus", target="firefox"), shot), "focus done")
        self.assertEqual(d.ai_window, "0xfox")              # and the keys go there from now on
        self.assertIn("no window matches", await d.execute(Action("focus", target="gimp"), shot))
        self.assertEqual(d.ai_window, "0xfox")

    async def test_the_glide_names_the_shell_whose_mascot_rides_the_cursor(self):
        d = FakeDaemon(self.cfg, input=Recorder())
        d.shell, events = "droplet", []
        d.broadcast = events.append
        await d.glide(10, 20)
        self.assertEqual(events[0]["mascot"], "droplet")
        shell = Path(self.cfg["dotfiles"]) / "scripts" / "shell"
        shell.write_text("#!/bin/sh\necho puffy\n")
        shell.chmod(0o755)
        self.assertEqual(await desktop.current_shell(self.cfg), "puffy")

    async def test_keys_go_only_into_the_window_the_ai_picked(self):
        shot = Shot(b"", Frame(0, 0, 1000, 1000, 1000, 1000))
        d = FakeDaemon(dict(self.cfg, mode="shared"), input=Recorder())
        # what happened: it clicked the desktop beside VSCodium, which kept the focus, and typed
        d.fake_active = {"address": "0xcode", "class": "codium", "at": [80, 70], "size": [980, 650]}
        await d.execute(Action("click", 1075, 237), shot)
        self.assertIsNone(d.ai_window)                       # the desktop: no window picked
        note = await d.execute(Action("type", text="pcbway"), shot)
        self.assertTrue(note.startswith("refused") and "codium" in note, note)
        self.assertEqual(d.input.typed(), [])                # nothing reached VSCodium
        # a click into a window picks it; focus that drifts away (your pointer, a popup) comes back
        await d.execute(Action("click", 500, 300), shot)
        self.assertEqual(d.ai_window, "0xcode")
        d.ai_window, d.fake_active = "0xzen", {"address": "0xcode"}
        self.assertEqual(await d.execute(Action("type", text="hi"), shot), "type done")
        self.assertEqual(d.focused, "0xzen")
        # focus follows the mouse: hovering a window picks it; hovering the desktop unpicks nothing
        d.ai_window, d.fake_active = "0xzen", {"address": "0xcode", "at": [80, 70], "size": [980, 650]}
        await d.execute(Action("move", 500, 300), shot)
        self.assertEqual(d.ai_window, "0xcode")
        await d.execute(Action("move", 1075, 237), shot)
        self.assertEqual(d.ai_window, "0xcode")

    async def test_a_window_a_command_opens_comes_forward_with_the_keys(self):
        d = FakeDaemon(dict(self.cfg, mode="shared"), input=Recorder())
        d.ai_window = "0xcode"
        opened = []

        async def windows():   # the browser shows up a moment after the command
            opened.append(1)
            return [] if len(opened) < 3 else [{"address": "0xzen", "class": "zen-beta", "focusHistoryID": 0}]
        d.windows = windows
        note = await d.execute(Action("tool", target="app_open", text='{"name": "zen"}'), None)
        self.assertIn("zen-beta opened", note)
        self.assertEqual(d.ai_window, "0xzen")
        logged = [json.loads(l)[:2] for l in self.log.read_text().splitlines()]
        self.assertIn(["window_show", {"app": "address:0xzen"}], logged)

    async def test_the_pointer_goes_back_once_when_the_run_ends(self):
        from unittest import mock
        d = FakeDaemon(dict(self.cfg, mode="shared"), input=Recorder())
        d.user_pointer, d.run_started, d.last_user_input = {"x": 640, "y": 400}, 10.0, 0.0
        d.cursor_shown, events = True, []   # a run that ended on an action: its cursor goes too
        d.broadcast = events.append
        with mock.patch("freehand.shared.dispatch") as dispatch:
            await d.finish_act()
            await d.finish_act()                             # once only
        dispatch.assert_called_once_with("hl.dsp.cursor.move({ x = 640, y = 400 })")
        self.assertEqual(events, [{"type": "cursor", "hide": True}])

    async def test_nothing_is_done_while_the_screen_is_locked(self):
        d = FakeDaemon(self.cfg, input=Recorder())

        async def locked():
            return True
        d.locked = locked
        with self.assertRaisesRegex(RuntimeError, "locked"):
            await d.execute(Action("tool", target="media", text='{"action": "play"}'), None)
        self.assertFalse(self.log.exists())  # tools.py never ran

    async def test_the_lock_comes_from_the_running_shell(self):
        shell = Path(self.cfg["dotfiles"]) / "scripts" / "shell"
        self.assertFalse(await desktop.locked(self.cfg))  # no scripts/shell: no lock screen
        shell.write_text('#!/bin/sh\n[ "$*" = "ipc call lock isLocked" ] && echo true\n')
        shell.chmod(0o755)
        self.assertTrue(await desktop.locked(self.cfg))

    async def test_any_other_lock_screen_comes_from_hyprland(self):
        bin_ = Path(self.cfg["dotfiles"]) / "bin"
        bin_.mkdir()
        hyprctl = bin_ / "hyprctl"
        with mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"}):
            for answer in ("true", "false"):
                hyprctl.write_text(f'#!/bin/sh\n[ "$*" = locked ] && echo {answer}\n')
                hyprctl.chmod(0o755)
                self.assertEqual(await desktop.locked(dict(self.cfg, dotfiles="/nonexistent")), answer == "true")

    async def test_bad_arguments_are_refused(self):
        d = FakeDaemon(self.cfg, input=Recorder())
        self.assertTrue((await d.execute(Action("tool", target="media", text="not json"), None)).startswith("refused"))


class ParsingTest(unittest.TestCase):
    def test_local_tool(self):
        one = lambda text, commands=(): plan_from_json(text, (100, 100), commands).actions[0]
        self.assertEqual(one('{"action": "tool", "name": "app_open", "args": {"name": "Spotify"}}'),
                         Action("tool", target="app_open", text='{"name": "Spotify"}'))

    def test_local_command_as_the_action_itself(self):
        one = lambda text, commands=(): plan_from_json(text, (100, 100), commands).actions[0]
        self.assertEqual(one('{"action": "app_open", "name": "Spotify", "reason": "music"}', {"app_open"}),
                         Action("tool", target="app_open", text='{"name": "Spotify"}', reason="music"))
        self.assertEqual(one('{"action": "media", "args": {"action": "play_pause"}}', {"media"}),
                         Action("tool", target="media", text='{"action": "play_pause"}'))

    def test_a_command_reads_as_words_not_json(self):
        self.assertEqual(safety.describe(Action("tool", target="workspace", text='{"name": "music"}', reason="to play")),
                         "use workspace (name: music) — to play")
        self.assertEqual(safety.describe(Action("tool", target="shell_action", text='{"target": "circles", "args": ["a", "b"]}')),
                         "use shell_action (target: circles, args: a b)")

    def test_risky_commands(self):
        self.assertIsNotNone(safety.risky(Action("tool", target="dotfile_edit", text="{}"), "{}"))
        self.assertIsNotNone(safety.risky(Action("tool", target="power", text='{"action": "reboot"}'), "{}"))
        self.assertIsNone(safety.risky(Action("tool", target="media", text='{"action": "play"}'), "{}"))


if __name__ == "__main__":
    unittest.main()

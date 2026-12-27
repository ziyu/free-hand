import asyncio
import json
import time
import unittest
from unittest import mock

from PIL import Image

from freehand import capture, config, context, daemon
from freehand.geometry import Frame

MONITORS = [{"name": "DP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1, "transform": 0,
             "focused": True, "activeWorkspace": {"id": 1, "name": "1"},
             "specialWorkspace": {"address": "", "type": "", "name": ""}}]   # as 0.57 gives it with none open


def client(cls, ws, at=(100, 100), size=(400, 300), title="", **kw):
    c = {"class": cls, "initialClass": cls, "title": title, "workspace": {"id": ws, "name": str(ws)},
         "at": list(at), "size": list(size), "mapped": True, "hidden": False, "visible": True}
    c.update(kw)
    return c


class CensorTest(unittest.TestCase):
    def setUp(self):
        self.frame = Frame(0, 0, 1920, 1080, 960, 540)    # the model sees half size
        self.img = Image.new("RGB", (960, 540), (200, 30, 30))

    def test_blocklisted_window_on_screen_refuses(self):
        wins = capture.hypr_windows([client("org.keepassxc.KeePassXC", 1)], MONITORS)
        with self.assertRaises(capture.Blocked) as e:
            capture.censor(self.img, self.frame, wins, ["(?i)keepass"], "refuse", [])
        self.assertIn("KeePassXC", str(e.exception))

    def test_blocklisted_window_on_another_workspace_is_fine(self):
        wins = capture.hypr_windows([client("org.keepassxc.KeePassXC", 2, visible=False)], MONITORS)
        out = capture.censor(self.img, self.frame, wins, ["(?i)keepass"], "refuse", [])
        self.assertEqual(out.getpixel((100, 100)), (200, 30, 30))

    def test_special_workspaces_count_only_while_shown(self):
        # Hyprland 0.57 gives a special workspace no id, and calls its windows visible while hidden
        spotify = client("KeePassXC", 0, workspace={"address": "special:music", "type": "special", "name": "special:music"})
        self.assertEqual(capture.hypr_windows([spotify], MONITORS), [])
        shown = [dict(MONITORS[0], specialWorkspace={"address": "x", "type": "special", "name": "special:music"})]
        self.assertEqual(len(capture.hypr_windows([spotify], shown)), 1)

    def test_blocklist_matches_titles_too(self):
        wins = capture.hypr_windows([client("firefox", 1, title="Bitwarden — vault")], MONITORS)
        with self.assertRaises(capture.Blocked):
            capture.censor(self.img, self.frame, wins, ["(?i)bitwarden"], "refuse", [])

    def test_blur_hides_only_that_window(self):
        img = self.img.copy()
        for x in range(50, 250, 2):                       # stripes inside the window's area
            for y in range(50, 200):
                img.putpixel((x, y), (255, 255, 255))
        wins = capture.hypr_windows([client("KeePassXC", 1, at=(100, 100), size=(400, 300))], MONITORS)
        out = capture.censor(img, self.frame, wins, ["(?i)keepass"], "blur", [])
        self.assertNotEqual(out.getpixel((100, 100)), (255, 255, 255))           # inside: a stripe no more
        self.assertEqual(out.getpixel((600, 400)), (200, 30, 30))               # outside: as it was

    def test_protected_rects_are_painted_flat(self):
        out = capture.censor(self.img, self.frame, [], [], "refuse", [(1728, 16, 176, 68)])
        self.assertEqual(out.getpixel((864 + 40, 8 + 15)), capture.PAINT)
        self.assertEqual(out.getpixel((100, 100)), (200, 30, 30))

    def test_sway_tree_windows(self):
        tree = {"nodes": [{"type": "output", "nodes": [{"type": "workspace", "visible": True, "nodes": [
            {"app_id": "foot", "name": "sh", "rect": {"x": 0, "y": 0, "width": 640, "height": 800}, "visible": True},
            {"app_id": None, "window_properties": {"class": "KeePassXC"}, "name": "db",
             "rect": {"x": 640, "y": 0, "width": 640, "height": 800}, "visible": True}],
            "floating_nodes": []}]}]}
        wins = capture.sway_windows(tree)
        self.assertEqual([w["name"] for w in wins], ["foot sh", "KeePassXC db"])
        self.assertEqual(wins[1]["rect"], (640, 0, 640, 800))


class ContextTest(unittest.TestCase):
    def test_trimmed_hyprland_context(self):
        clients = [client("firefox", 1, title="Docs", address="0xabc", pid=4, focusHistoryID=0),
                   client("foot", 2, title="sh", visible=False, focusHistoryID=1)]
        text = context.trim_hypr(clients, MONITORS)
        data = json.loads(text)
        self.assertEqual(data["active"]["class"], "firefox")
        self.assertEqual([w["class"] for w in data["windows"]], ["firefox", "foot"])
        self.assertNotIn("pid", text)
        self.assertNotIn("0xabc", text)

    def test_where_each_window_is(self):
        # the infinite canvas: windows past every edge of the 1920x1080 screen
        cases = {"on screen": client("a", 1), "partly on screen": client("b", 1, at=(-200, 100)),
                 "off screen, left": client("c", 1, at=(-900, 100)), "off screen, right": client("d", 1, at=(1920, 0)),
                 "off screen, below": client("e", 1, at=(100, 1500)), "another workspace": client("f", 2)}
        for want, c in cases.items():
            self.assertEqual(context.view(c, MONITORS), want, c["class"])


class ChangeTest(unittest.TestCase):
    def test_what_changed_and_a_blinking_caret_is_no_change(self):
        a = Image.new("RGB", (100, 100))
        b = a.copy()
        b.paste((255, 255, 255), (10, 20, 30, 25))
        self.assertEqual(capture.changed(a, b), ((10, 20, 30, 25), 100))
        self.assertEqual(capture.changed(a, a.copy()), (None, 0))
        grey = a.convert("L")
        caret = grey.copy()
        caret.paste(255, (50, 50, 51, 54))   # a caret blinking: 4 pixels
        self.assertFalse(capture.moved(grey, caret))
        self.assertTrue(capture.moved(grey, b.convert("L")))


class SettleTest(unittest.IsolatedAsyncioTestCase):
    async def settle(self, glances, settle_ms=300):
        d = daemon.Daemon(dict(config.DEFAULTS, settleMs=settle_ms))
        frames = iter(glances)
        d.glance = lambda frame: asyncio.sleep(0, next(frames))
        t0 = time.monotonic()
        with mock.patch.multiple(daemon, SETTLE_POLL_S=0.01, STILL_S=0.05, UNCHANGED_S=0.1):
            await d.settle(DARK, None)
        return time.monotonic() - t0

    async def test_a_change_then_still_is_settled(self):
        self.assertLess(await self.settle([LIGHT] * 100), 0.15)            # changed at once, then held still

    async def test_no_change_for_a_while_means_none_is_coming(self):
        self.assertGreaterEqual(await self.settle([DARK] * 100), 0.1)
        self.assertLess(await self.settle([DARK] * 100), 0.2)

    async def test_never_longer_than_settle_ms(self):
        took = await self.settle([LIGHT, DARK] * 100, settle_ms=150)      # an animation that never ends
        self.assertTrue(0.15 <= took < 0.25, took)


DARK, LIGHT = Image.new("L", (40, 30), 0), Image.new("L", (40, 30), 255)


if __name__ == "__main__":
    unittest.main()

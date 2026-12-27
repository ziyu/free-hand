"""Carrying text from the screen into a file: read, scroll, read, save."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freehand import copytext
from freehand.actions import Action, plan_from_json
from helpers import private_runtime
from test_act import ActDaemon, Scripted, batch


class KeptTest(unittest.TestCase):
    def test_what_shows_again_after_a_scroll_is_kept_once(self):
        k = copytext.Kept()
        self.assertEqual(k.add("milk\neggs\ncall Sam"), 3)
        self.assertEqual(k.add("Eggs\ncall  Sam\nrent\nmilk"), 2)
        self.assertEqual(k.text, "milk\neggs\ncall Sam\nrent\nmilk")
        self.assertEqual(k.add("call Sam\nrent"), 0)


class FileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, HOME=str(self.home))
        env.start()
        self.addCleanup(env.stop)

    def test_only_visible_notes_files_in_your_home(self):
        (self.home / ".ssh").mkdir()
        (self.home / "bin.txt").write_bytes(b"\xff\xfe\x00")
        (self.home / "link.txt").symlink_to(self.home / ".ssh" / "keys.txt")
        for bad in ("todo.txt", "/etc/notes.txt", "~/.ssh/a.txt", "~/run.sh", "~/none/a.txt", "~/bin.txt", "~/link.txt", "~/../x.txt"):
            with self.assertRaises(ValueError, msg=bad):
                copytext.target(bad)
        self.assertEqual(copytext.target("~/todo.txt"), self.home / "todo.txt")

    def test_it_only_adds_and_keeps_the_old_file(self):
        f = self.home / "todo.txt"
        f.write_text("first")
        copytext.add_to(f, "wörld\nmore\n", self.home / "b")
        self.assertEqual(f.read_text(), "first\nwörld\nmore\n")
        self.assertEqual(next((self.home / "b").iterdir()).read_text(), "first")


class Reader(Scripted):
    def __init__(self, *plans, texts=()):
        super().__init__(*plans)
        self.texts = list(texts)

    async def read(self, what, shot, words=""):
        return self.texts.pop(0), True


class CopyDaemon(ActDaemon):
    yes, asked = True, ()

    async def confirm(self, question, body=None):
        self.asked += ((question, body),)
        return self.yes

    async def window_text(self):
        return ""


class CopyRunTest(FileTest, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        private_runtime(self)
        self.file = self.home / "todo.txt"
        self.plans = (batch(Action("read", text="the notes"), Action("scroll", dy=5), Action("read", text="the notes")),
                      Action("save", target=str(self.file)), Action("done", text="Copied."))

    async def go(self, d):
        return (await asyncio.wait_for(d.start("act", "copy my notes"), 10))["text"]

    async def test_read_scroll_read_save(self):
        self.file.write_text("old\n")
        d = CopyDaemon(Reader(*self.plans, texts=["a\nb", "b\nc"]), confirm="never")
        out = await self.go(d)
        self.assertEqual(self.file.read_text(), "old\na\nb\nc\n")
        self.assertEqual([b for _, b in d.asked], ["a\nb\nc"])  # asked even with confirm "never", with the text
        self.assertNotIn("not saved", out)

    async def test_a_no_writes_nothing_and_gives_you_the_text(self):
        d = CopyDaemon(Reader(*self.plans, texts=["a\nb", "NOTHING"]), confirm="never")
        d.yes = False
        out = await self.go(d)
        self.assertFalse(self.file.exists())
        self.assertIn("Read, but not saved:\na\nb", out)

    async def test_allow_all_covers_a_save_and_a_save_does_not_end_it(self):
        d = ActDaemon(Scripted())
        self.assertFalse(await d.confirm("Add this?", "text"))  # nobody there to read it: no
        for every in (True, False):  # Allow all, then a plain yes to a question that was still open
            d.confirms[1] = asyncio.get_running_loop().create_future()
            d.answer_confirm(1, True, every)
        self.assertTrue(await d.confirm("Add this?", "text"))
        self.assertTrue(await d.confirm("click?"))

    def test_the_models_words(self):
        p = plan_from_json('{"reason": "r", "actions": [{"action": "read", "text": "notes"}, {"action": "save", "file": "/h/t.txt"}], "expect": ""}', (10, 10))
        self.assertEqual([(a.kind, a.text, a.target) for a in p.actions], [("read", "notes", ""), ("save", "", "/h/t.txt")])

"""The exact commands (ported from Free Hand's LiteralCommandTests) and what they do in a run."""
import asyncio
import unittest

from freehand import literal, safety
from freehand.actions import Action
from freehand.controls import Control
from helpers import private_runtime
from test_act import ActDaemon, Scripted


def button(n, name, **kw):
    return Control(n, "button", name, pressable=True, **kw)


def field(n, name="", **kw):
    return Control(n, "field", name, field=True, **kw)


def plan(goal, *controls):
    acts = literal.plan(literal.parse(goal), controls)
    return acts and [(a.kind, a.target, a.text or a.keys) for a in acts]


class LiteralTest(unittest.TestCase):
    def test_one_control_with_that_name(self):
        both = button(1, "Settings"), button(2, "Help")
        self.assertEqual(plan("Click Settings", *both), [("press", "1", "")])
        self.assertEqual(plan("click the help button", *both), [("press", "2", "")])
        self.assertEqual(plan("点击设置", button(3, "设置")), [("press", "3", "")])

    def test_unclear_or_greyed_out_goes_to_the_model(self):
        for c in ([button(1, "Save"), button(2, "Save")], [button(1, "Save", enabled=False)], [button(1, "Other")], []):
            self.assertIsNone(plan("click Save", *c))

    def test_typing_needs_the_only_or_the_focused_field(self):
        self.assertIsNone(plan('type "hi"', field(1), field(2)))
        self.assertEqual(plan('type "hi"', field(1), field(2, focused=True)), [("fill", "2", "hi")])
        self.assertEqual(plan("输入“你好🌏”", field(1)), [("fill", "1", "你好🌏")])

    def test_search_fills_then_enters(self):
        self.assertEqual(plan("search for Adele", field(1, "Name"), field(2, "Search files")),
                         [("fill", "2", "Adele"), ("key", "", "Return")])
        self.assertIsNone(plan("search for Adele", field(1, "Name")))

    def test_more_than_one_thing_is_for_the_model(self):
        for goal in ("write an essay", "search for whales then open the first", "click Save and close it",
                     "press return then delete everything", 'type "a\nb"', "click"):
            self.assertIsNone(literal.parse(goal), goal)

    def test_a_risky_button_asks(self):
        for label in ("Delete", "Install now", "Sign in", "发送"):
            self.assertIsNotNone(safety.risky(Action("press", target="1", label=label), ""), label)
        self.assertIsNone(safety.risky(Action("press", target="1", label="Next"), ""))


class ExactDaemon(ActDaemon):
    have, asked, answer = (), (), True

    async def controls(self):
        return list(self.have)

    async def confirm(self, question):
        self.asked += (question,)
        return self.answer


class ExactRunTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        private_runtime(self)

    async def test_no_model_is_asked(self):
        script = Scripted()
        d = ExactDaemon(script)
        d.have = [button(1, "Save")]
        r = await asyncio.wait_for(d.start("act", "click Save"), 5)
        self.assertEqual((r["text"], d.done, script.seen), ("Pressed Save.", ["press"], []))
        self.assertIn('"Save"', d.asked[0])

    async def test_no_means_nothing_is_pressed(self):
        d = ExactDaemon(Scripted())
        d.have, d.answer = [button(1, "Save")], False
        await asyncio.wait_for(d.start("act", "click Save"), 5)
        self.assertEqual(d.done, [])

    async def test_otherwise_the_model_does_it(self):
        script = Scripted(Action("done", text="ok"))
        r = await asyncio.wait_for(ExactDaemon(script).start("act", "click Save"), 5)
        self.assertEqual((r["text"], len(script.seen)), ("ok", 1))

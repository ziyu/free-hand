import asyncio
import json
import unittest

from PIL import Image

from freehand import config
from freehand.actions import Action, Plan
from freehand.capture import Shot
from freehand.geometry import Frame
from helpers import FakeDaemon, private_runtime
from test_keymap import Recorder

FRAME = Frame(0, 0, 100, 100, 100, 100)
SHOT = Shot(b"png", FRAME)


class Scripted:
    """A model that answers with these plans (or single actions) in turn, then keeps clicking.
    It keeps what it was shown, and what watch() said at each step."""
    def __init__(self, *plans, delay=0):
        self.plans, self.delay, self.seen, self.watched, self.watch = list(plans), delay, [], [], None

    def session(self, goal):
        return self

    async def step(self, obs):
        self.seen.append(obs)
        self.watched.append(self.watch() if self.watch else None)
        await asyncio.sleep(self.delay)
        p = self.plans.pop(0) if self.plans else Action("click", 5, 5)
        return p if isinstance(p, Plan) else Plan([p])


def batch(*actions):
    return Plan(list(actions))


class ActDaemon(FakeDaemon):
    def __init__(self, script, shots=(), **cfg):
        super().__init__(dict(config.load(), **cfg), input=Recorder())
        self.script, self.done, self.shots = script, [], list(shots)

    async def capture(self, mode="monitor", pixels=None):
        return self.shots.pop(0) if len(self.shots) > 1 else (self.shots[0] if self.shots else SHOT)

    async def context(self):
        return json.dumps({"active": {"class": "foot", "title": "~", "at": [0, 0], "size": [50, 100]}})

    def backend(self):
        return self.script

    async def execute(self, action, shot):
        self.done.append(action.kind)
        return f"{action.kind} done"


class Refusing(ActDaemon):
    async def execute(self, action, shot):
        self.done.append(action.kind)
        return "refused: outside the screenshot" if action.kind == "click" else f"{action.kind} done"


class ActLoopTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        private_runtime(self)

    async def run_act(self, d, goal="do it"):
        return await asyncio.wait_for(d.start("act", goal), 5)

    async def test_a_batch_runs_in_one_step_then_one_look(self):
        d = ActDaemon(Scripted(batch(Action("click", 1, 1), Action("type", text="hi")), Action("done", text="Finished.")),
                      confirm="never", keepRuns=20)
        # its words, then each step it took (the user sees how it did it, not only that it did)
        self.assertEqual(await self.run_act(d), {"type": "answer", "text": "Finished.\n\nWhat I did:\n1. click at (1, 1)\n2. type: hi"})
        self.assertEqual(d.done, ["click", "type"])
        first, second = d.script.seen
        self.assertEqual((first.results, second.results), ([], ["click done", "type done"]))
        self.assertIn('Focused window: foot "~", at x 0–50%, y 0–100% of the screen.', first.notes)
        self.assertIn("Typed so far (the last 300 characters at most): 'hi'", second.notes)
        (run,) = (config.state_dir() / "runs").iterdir()
        self.assertEqual(len((run / "actions.jsonl").read_text().splitlines()), 2)

    async def test_nothing_of_a_run_is_kept_unless_asked_for(self):
        d = ActDaemon(Scripted(Action("type", text="hi"), Action("done", text="Finished.")), confirm="never")
        await self.run_act(d)
        self.assertFalse((config.state_dir() / "runs").exists())

    async def test_max_steps(self):
        d = ActDaemon(Scripted(), confirm="never", maxSteps=3)
        self.assertIn("3 steps", (await self.run_act(d))["text"])
        self.assertEqual(len(d.done), 3)

    async def test_out_of_time_still_says_what_it_did(self):
        d = ActDaemon(Scripted(Action("click", 1, 1), delay=0.05), confirm="never", timeoutS=0.08)
        self.assertEqual(await self.run_act(d), {"type": "answer", "text": "I ran out of time (0.08 s) before finishing."
                                                 "\n\nWhat I did:\n1. click at (1, 1)"})

    async def test_no_overlay_to_ask_means_no(self):
        d = ActDaemon(Scripted(Action("click", 1, 1)), confirm="risky")
        self.assertIn("no", (await self.run_act(d))["text"].lower())
        self.assertEqual(d.done, [])

    async def test_the_first_action_waits_for_yes(self):
        d = ActDaemon(Scripted(Action("click", 1, 1), Action("done", text="ok")), confirm="risky")
        asked = []
        d.listeners.add(Answerer(d, asked, yes=True))
        self.assertTrue((await self.run_act(d))["text"].startswith("ok\n"))
        self.assertEqual(len(asked), 1)
        self.assertEqual(d.done, ["click"])

    async def test_allow_all_asks_no_more_this_run_only(self):
        script = lambda: Scripted(batch(Action("click", 1, 1), Action("type", text="hi")), Action("done", text="ok"))
        d = ActDaemon(script(), confirm="always")
        asked = []
        d.listeners.add(Answerer(d, asked, yes=True, every=True))
        await self.run_act(d)
        self.assertEqual((len(asked), d.done), (1, ["click", "type"]))   # one question, both actions
        d.script = script()
        await self.run_act(d)
        self.assertEqual(len(asked), 2)                                  # the next run asks again

    async def test_no_stops_the_run(self):
        d = ActDaemon(Scripted(Action("click", 1, 1)), confirm="risky")
        d.listeners.add(Answerer(d, [], yes=False))
        self.assertIn("said no", (await self.run_act(d))["text"])
        self.assertEqual(d.done, [])

    async def test_refused_action_tells_the_model(self):
        d = FakeDaemon(config.load(), input=Recorder())
        d.cfg["mode"], d.run_kind, d.sandbox.display = "sandbox", "act", "wayland-9"
        note = await d.execute(Action("click", 5000, 5), SHOT)
        self.assertTrue(note.startswith("refused:"))

    async def test_a_failure_ends_its_batch_and_a_done_right_after_is_sent_back_once(self):
        d = Refusing(Scripted(batch(Action("click", 1, 1), Action("type", text="hi")), Action("done", text="Done."),
                              Action("done", text="Gave up.")), confirm="never")
        result = await self.run_act(d)
        self.assertEqual(d.done, ["click"])                     # the type after the failed click never ran
        _, after, pushed = d.script.seen
        self.assertEqual(after.results, ["refused: outside the screenshot"])
        self.assertTrue(after.think)                            # after a failed step it may think
        self.assertIn("Your last step failed", pushed.notes)
        self.assertTrue(result["text"].startswith("Gave up."))  # the same failure again: its done stands

    async def test_a_long_text_typed_last_goes_on_while_the_next_step_is_planned(self):
        class SlowTyping(ActDaemon):
            async def execute(self, action, shot):
                if action.kind == "type":
                    await asyncio.sleep(0.1)
                self.done.append(action.kind)
                return f"{action.kind} done"
        text = "the quick brown fox jumps over the lazy dog"
        script = Scripted(batch(Action("click", 1, 1), Action("type", text=text)), Action("key", keys="Return"),
                          Action("done", text="ok"))
        d = SlowTyping(script, confirm="never")
        script.watch = lambda: list(d.done)
        await self.run_act(d)
        self.assertEqual(script.watched[1], ["click"])          # the second plan came while it was typing
        self.assertIn(f"Still typing {text!r}", script.seen[1].notes)
        self.assertTrue(script.seen[1].results[1].startswith("typing it now"))
        self.assertEqual(d.done, ["click", "type", "key"])      # the key only once the text was in
        self.assertIn(repr(text + "[Return]"), script.seen[2].notes)

    async def test_the_same_plan_with_no_effect_is_turned_down_then_ends_the_run(self):
        still = Shot(b"png", FRAME, img=Image.new("RGB", (100, 100)))
        d = ActDaemon(Scripted(), shots=[still], confirm="never")   # it clicks the same spot, nothing changes
        result = await self.run_act(d)
        self.assertIn("kept doing the same thing", result["text"])
        self.assertEqual(d.done, ["click", "click"])
        self.assertIn("nothing changed on the screen", d.script.seen[1].notes)
        self.assertIn("three times", d.script.seen[3].notes)
        self.assertTrue(d.script.seen[3].think)

    async def test_four_failed_steps_in_a_row_end_the_run(self):
        d = Refusing(Scripted(*[Action("click", n, n) for n in range(1, 9)]), confirm="never")
        self.assertIn("4 steps in a row", (await self.run_act(d))["text"])
        self.assertEqual(len(d.done), 4)

    async def test_done_along_with_actions_is_not_taken(self):
        d = ActDaemon(Scripted(batch(Action("click", 1, 1), Action("done", text="early")), Action("done", text="ok")),
                      confirm="never")
        self.assertTrue((await self.run_act(d))["text"].startswith("ok"))
        self.assertEqual(d.done, ["click"])
        self.assertIn("done along with other actions", d.script.seen[1].notes)

    async def test_zoom_makes_the_next_look_a_closer_one(self):
        d = ActDaemon(Scripted(Action("zoom", 10, 10, 30, 20), Action("done", text="ok")), confirm="never")
        await self.run_act(d)
        self.assertEqual(d.done, [])                            # nothing was done on the screen
        x, y, w, h = d.script.seen[1].look
        self.assertTrue(x <= 10 and y <= 10 and x + w >= 30 and y + h >= 20)   # the area, with some around it

    async def test_a_small_change_is_named(self):
        before = Image.new("RGB", (100, 100))
        after = before.copy()
        after.paste((255, 255, 255), (40, 40, 60, 50))
        d = ActDaemon(Scripted(Action("click", 1, 1), Action("done", text="ok")),
                      shots=[Shot(b"", FRAME, img=before), Shot(b"", FRAME, img=after)], confirm="never")
        await self.run_act(d)
        self.assertIn("only x 40–60%, y 40–50% of the screen changed", d.script.seen[1].notes)

    async def test_a_blinking_caret_is_no_change(self):
        before = Image.new("RGB", (100, 100))
        caret = before.copy()
        caret.paste((255, 255, 255), (50, 40, 52, 60))   # 40 pixels
        d = ActDaemon(Scripted(Action("click", 1, 1), Action("click", 1, 1), Action("click", 1, 1), Action("click", 1, 1)),
                      shots=[Shot(b"", FRAME, img=before), Shot(b"", FRAME, img=caret), Shot(b"", FRAME, img=before),
                             Shot(b"", FRAME, img=caret)], confirm="never", maxSteps=4)
        await self.run_act(d)
        self.assertIn("nothing changed on the screen but a tiny spot at x 50–52%", d.script.seen[1].notes)
        self.assertIn("three times", d.script.seen[3].notes)   # the same click doing nothing is still caught


class Answerer:
    """Stands in for the overlay: answers every confirm question."""
    def __init__(self, d, asked, yes, every=False):
        self.d, self.asked, self.yes, self.every = d, asked, yes, every

    def is_closing(self):
        return False

    def write(self, line):
        event = json.loads(line)
        if event["type"] == "confirm":
            self.asked.append(event["question"])
            asyncio.get_running_loop().call_soon(self.d.answer_confirm, event["id"], self.yes, self.every)


if __name__ == "__main__":
    unittest.main()

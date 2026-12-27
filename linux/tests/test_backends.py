import json
import unittest

import httpx

from PIL import Image

from freehand import backends, config
from freehand.actions import Action
from freehand.agent import Obs
from freehand.capture import Shot
from freehand.geometry import Frame

SHOT = Shot(b"\x89PNG fake", Frame(0, 0, 1920, 1080, 1000, 800))


def obs(*results, **kw):
    """A look at SHOT, after a plan whose actions did these."""
    return Obs(SHOT, "{}", results=list(results), **kw)


def local(*answers):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": answers[len(seen) - 1]}}]})
    cfg = dict(config.DEFAULTS, dotfiles="/nonexistent", localUrl="http://127.0.0.1:8080/v1")  # llama.cpp-style
    b = backends.Local(cfg, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return b, seen


class OllamaTest(unittest.IsolatedAsyncioTestCase):
    async def test_ollama_gets_its_own_api_with_room_for_the_screenshot(self):
        seen = []

        def handler(request):
            seen.append((str(request.url), json.loads(request.content)))
            return httpx.Response(200, json={"message": {"content": "<think>x</think>It is VSCodium."}})
        b = backends.Local(dict(config.DEFAULTS, dotfiles="/nonexistent"),
                           http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        self.assertEqual(await b.ask("what is open?", SHOT, "{}"), "It is VSCodium.")
        url, body = seen[0]
        self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
        self.assertGreaterEqual(body["options"]["num_ctx"], 16384)
        self.assertFalse(body["think"])
        self.assertEqual(len(body["messages"][-1]["images"]), 1)

    async def test_a_plan_comes_at_once_unless_the_last_step_failed(self):
        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={"message": {"content": '{"reason": "r", "actions": [{"action": "wait"}], "expect": "e"}'}})
        b = backends.Local(dict(config.DEFAULTS, dotfiles="/nonexistent"),
                           http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        plan = await b.session("play music").step(obs())
        self.assertEqual((plan.actions, plan.expect), ([Action("wait", reason="r")], "e"))
        body = seen[0]
        self.assertEqual(body["format"]["required"], ["reason", "actions", "expect"])  # it always says why and what it expects
        self.assertLessEqual(body["options"]["num_predict"], 1000)
        # the rules first, then the task and windows, then the screen: the same start each step, for Ollama to reuse
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user", "user", "assistant"])
        self.assertIn("Task: play music", body["messages"][1]["content"])
        self.assertEqual(len(body["messages"][2]["images"]), 1)
        self.assertEqual(body["messages"][3], {"role": "assistant", "content": "<think>\n\n</think>\n\n"})  # no thinking
        await b.session("x").step(obs(think=True))
        self.assertEqual(seen[1]["messages"][-1]["role"], "user")          # after a failed step it may think
        self.assertEqual(seen[1]["options"]["num_predict"], backends.MAX_TOKENS["think"])

    async def test_thinking_cut_short_is_closed_and_answered_from(self):
        seen = []
        replies = [{"content": "", "thinking": "<think>\nThe music is a command"}, {"content": '{"action": "wait"}'}]

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={"message": replies[len(seen) - 1]})
        b = backends.Local(dict(config.DEFAULTS, dotfiles="/nonexistent"),
                           http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        self.assertEqual((await b.session("play music").step(obs())).actions, [Action("wait")])
        self.assertEqual(seen[1]["messages"][-1],
                         {"role": "assistant", "content": "<think>\nThe music is a command\n</think>\n\n"})
        self.assertEqual(seen[1]["messages"][-2]["role"], "user")          # in place of the empty one, not after it


class LocalTest(unittest.IsolatedAsyncioTestCase):
    def test_a_model_anywhere_else_is_refused(self):
        for url in ("https://api.example.com/v1", "http://192.168.1.5:11434/v1", "http://127.0.0.1.example.com/v1"):
            with self.assertRaisesRegex(RuntimeError, "not on this computer"):
                backends.Local(dict(config.DEFAULTS, localUrl=url))
            with self.assertRaisesRegex(RuntimeError, "not on this computer"):
                backends.Magnitude(dict(config.DEFAULTS, magnitudeUrl=url))
        for url in ("http://localhost:11434/v1", "http://[::1]:11434/v1"):
            backends.Local(dict(config.DEFAULTS, localUrl=url))

    async def test_ask_sends_image_and_question(self):
        b, seen = local("<think>hm</think>Click the blue button.")
        self.assertEqual(await b.ask("what now?", SHOT, "{}"), "Click the blue button.")
        user = seen[0]["messages"][-1]["content"]
        self.assertEqual([c["type"] for c in user], ["text", "image_url"])
        self.assertTrue(user[1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(seen[0]["model"], "qwen3-vl:8b")

    async def test_step_maps_per_mille_and_remembers_what_happened(self):
        b, seen = local('{"reason": "menu", "actions": [{"action": "click", "x": 500, "y": 500}], "expect": "it opens"}',
                        '{"action": "done", "text": "ok"}')
        s = b.session("open the menu")
        self.assertEqual((await s.step(obs())).actions, [Action("click", 500, 400, reason="menu")])
        self.assertEqual((await s.step(obs("click done"))).actions, [Action("done", text="ok")])
        self.assertIn("1. click (500, 500) (menu), expecting: it opens -> click done", seen[1]["messages"][-1]["content"][0]["text"])

    async def test_after_a_zoom_the_look_is_that_area_and_its_points_map_back(self):
        native = Image.new("RGB", (1920, 1080), "white")
        shot = Shot(b"png", Frame(0, 0, 1920, 1080, 1000, 800), img=native.resize((1000, 800)), native=native)
        b, seen = local('{"reason": "r", "actions": [{"action": "click", "x": 500, "y": 500}], "expect": "e"}')
        plan = await b.session("x").step(Obs(shot, "{}", look=(960, 540, 480, 270)))
        content = seen[0]["messages"][-1]["content"]
        self.assertEqual(sum(c["type"] == "image_url" for c in content), 1)   # one image: each costs ~1034 tokens
        self.assertIn("this look is only x 50–75%, y 50–75% of the screen, enlarged", content[0]["text"])
        self.assertAlmostEqual(plan.actions[0].x, 625)   # the closer look's middle, on the screenshot
        self.assertAlmostEqual(plan.actions[0].y, 500)

    async def test_without_the_dotfiles_the_rules_name_no_command_of_theirs(self):
        b, seen = local('{"action": "wait"}')
        await b.session("x").step(obs())
        rules = seen[0]["messages"][0]["content"]
        self.assertNotIn("files_search", rules)
        self.assertNotIn("window_show", rules)

    async def test_two_retries_then_an_error(self):
        b, seen = local("no idea", "still none", '{"action": "wait"}')
        self.assertEqual((await b.session("x").step(obs())).actions, [Action("wait")])
        b, seen = local("no idea", "still no idea", "none at all")
        with self.assertRaisesRegex(RuntimeError, "local model"):
            await b.session("x").step(obs())
        self.assertEqual(len(seen), 3)


if __name__ == "__main__":
    unittest.main()

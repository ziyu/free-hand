"""Magnitude as the screen AI's engine: which model it takes, and what it is sent."""
import json
import unittest

import httpx

from freehand import backends, config


def model(name, *takes):
    return {"id": name, "architecture": {"input_modalities": list(takes)}}


def backend(models, replies, **cfg):
    sent = []

    def answer(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": models})
        sent.append(json.loads(request.content))
        return replies.pop(0)
    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    return backends.make(dict(config.DEFAULTS, backend="magnitude", **cfg)).__class__(dict(config.DEFAULTS, **cfg), http), sent


def said(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


class MagnitudeTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_first_model_that_sees(self):
        b, sent = backend([model("words", "text"), model("eyes", "text", "image")], [said("hi")])
        self.assertEqual(await b.chat("s", ["q"], []), "hi")
        self.assertEqual(sent[0]["model"], "eyes")

    async def test_a_model_that_cannot_see_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "no model that can see"):
            await backend([model("words", "text")], [])[0].chat("s", ["q"], [])
        with self.assertRaisesRegex(RuntimeError, "can't see images"):
            await backend([model("words", "text")], [], magnitudeModel="words")[0].chat("s", ["q"], [])

    async def test_without_a_schema_when_the_server_takes_none(self):
        b, sent = backend([model("eyes", "text", "image")], [httpx.Response(400, text="no schema"), said("{}")])
        self.assertEqual(await b.chat("s", ["q"], [], act=True), "{}")
        self.assertEqual(["response_format" in s for s in sent], [True, False])

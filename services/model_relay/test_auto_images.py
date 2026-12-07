"""Regression tests for image-aware Auto fallback, using a local mock upstream."""
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi import FastAPI

from .agent import install_company_routes
from .auto_routing import DEFAULTS, PROVIDERS, Routing
from .ledger import Ledger
from .server import credential


class AutoImagesTest(unittest.IsolatedAsyncioTestCase):
    async def check_route(self, model, primary_ok, image, stream):
        with tempfile.TemporaryDirectory() as tmp:
            app = FastAPI()
            ledger = Ledger(Path(tmp) / "relay.db")
            routing = Routing(ledger, "fixture")
            routing.save({**DEFAULTS, "deepseek": model, "keys": {
                "ark": "fixture-ark", "deepseek": "fixture-deepseek"}})
            accounts = install_company_routes(app, ledger, credential, routing)
            accounts.configure("tester", "fixture-password")
            headers = {"Authorization": "Bearer " + accounts.login(
                "tester", "fixture-password")["access_token"]}
            content = [{"type": "text", "text": "Identify the image"}]
            if image:
                content.append({"type": "image_url", "image_url": {"url":
                    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jK6sAAAAASUVORK5CYII="}})
            # The image can be in the conversation history, not just the last message.
            messages = [{"role": "user", "content": content}, {"role": "user", "content": "Continue"}]
            calls = []

            def upstream(request):
                body = json.loads(request.content)
                calls.append(body["model"])
                self.assertEqual(body["messages"], messages)
                if str(request.url) == PROVIDERS["ark"][1] + "/chat/completions" and not primary_ok:
                    return httpx.Response(429)
                reply = {"model": body["model"], "choices": [],
                         "usage": {"prompt_tokens": 50, "completion_tokens": 5}}
                if stream:
                    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                        text="data: " + json.dumps(reply) + "\n\ndata: [DONE]\n\n")
                return httpx.Response(200, json=reply)

            async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as provider, \
                    httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                      base_url="http://fixture") as desktop:
                app.state.http = provider
                response = await desktop.post("/agent/v1/chat/completions", headers=headers,
                            json={"model": "auto", "stream": stream, "messages": messages})
            with ledger.db() as db:
                rows = [tuple(row) for row in db.execute(
                    "SELECT model,state,tokens FROM calls ORDER BY rowid").fetchall()]
            return response, calls, rows

    async def test_image_not_routed_to_non_vision_fallback(self):
        for stream in (False, True):
            with self.subTest(stream=stream):
                response, calls, rows = await self.check_route("deepseek-v4-pro", False, True, stream)
                self.assertEqual(calls, ["ark-code-latest"])
                self.assertEqual(response.status_code, 503)
                self.assertIn("暂无法处理图片", response.json()["detail"])
                self.assertEqual(rows, [("ark-code-latest", "rejected", 0)])

    async def test_ark_and_configured_vision_fallback_preserve_images(self):
        response, calls, rows = await self.check_route("deepseek-v4-pro", True, True, False)
        self.assertEqual((response.status_code, calls), (200, ["ark-code-latest"]))
        self.assertEqual(rows, [("ark-code-latest", "done", 55)])
        response, calls, rows = await self.check_route("deepseek-flash", False, True, True)
        self.assertIn("[DONE]", response.text)
        self.assertEqual(calls, ["ark-code-latest", "deepseek-flash"])
        self.assertEqual(rows, [("ark-code-latest", "rejected", 0), ("deepseek-flash", "done", 55)])

    async def test_pro_still_used_for_text(self):
        response, calls, rows = await self.check_route("deepseek-v4-pro", False, False, False)
        self.assertEqual(response.json()["model"], "auto")
        self.assertEqual(calls, ["ark-code-latest", "deepseek-v4-pro"])
        self.assertEqual(rows, [("ark-code-latest", "rejected", 0), ("deepseek-v4-pro", "done", 55)])

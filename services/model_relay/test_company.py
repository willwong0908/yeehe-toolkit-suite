import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from .accounts import Accounts
from .ark_key import store_key
from .agent import install_company_routes
from .auto_routing import DEFAULTS, PROVIDERS, Routing
ARK_CHAT = PROVIDERS["ark"][1]+"/chat/completions"
from .ledger import Ledger, today
from .server import credential


class CompanyTest(unittest.IsolatedAsyncioTestCase):
    async def test_short_reply_finishes_while_title_is_still_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = FastAPI()
            ledger = Ledger(Path(tmp) / "relay.db")
            routing = Routing(ledger, "fixture")
            routing.save({**DEFAULTS, "peak":"ark", "offpeak":"ark", "keys":{"ark":"fixture-upstream"}})
            accounts = install_company_routes(app, ledger, credential, routing)
            accounts.configure("tester", "fixture-password")
            headers = {"Authorization":"Bearer " + accounts.login("tester", "fixture-password")["access_token"]}
            title_started, finish_title = asyncio.Event(), asyncio.Event()

            async def reply(request):
                import json
                if json.loads(request.content)["messages"][0]["content"] == "title":
                    title_started.set()
                    await finish_title.wait()
                return httpx.Response(200, json={"choices":[], "usage":{"prompt_tokens":5,"completion_tokens":2}})

            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as upstream, httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://desktop") as desktop:
                app.state.http = upstream
                def send(text):
                    return desktop.post("/agent/v1/chat/completions", headers=headers, json={
                        "model":"auto", "messages":[{"role":"user", "content":text}]})
                title = asyncio.create_task(send("title"))
                try:
                    await asyncio.wait_for(title_started.wait(), 3)
                    result = await asyncio.wait_for(send("chat"), 3)
                    self.assertEqual(result.status_code, 200)
                    self.assertFalse(title.done())
                    row = ledger.summary(today())["users"][0]
                    self.assertEqual((row["requests"],row["tokens"],row["pending"]), (2,7,0))
                finally:
                    finish_title.set()
                    self.assertEqual((await title).status_code, 200)
                self.assertEqual(ledger.summary(today())["tokens"], 14)

    def test_interrupted_calls_recovered_when_worker_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.db"
            db = Ledger(path)
            rid = db.begin("alice","Alice","model","auto",today())
            other = db.begin("alice","Alice","model","auto",today())
            db.settle(other,11,1200)
            restarted = Ledger(path)
            restarted.recover_inflight()
            self.assertEqual(restarted.summary(today())["users"][0]["pending"],1)
            with self.assertRaises(RuntimeError):
                restarted.begin("alice","Alice","model","auto",today())
            restarted.settle(rid,4,200)
            restarted.settle(rid,4,200)
            self.assertEqual(restarted.summary(today())["tokens"],15)

    def test_key_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "private" / "team.key"
            store_key(target, "fixture-one")
            store_key(target, "fixture-two")
            with self.assertRaises(ValueError):
                store_key(target, "broken key")
            self.assertEqual(target.read_text().strip(), "fixture-two")
            if os.name == "posix":
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    async def test_account_and_both_completion_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=FastAPI()
            ledger=Ledger(str(Path(tmp)/"test.db"))
            routing=Routing(ledger,"test-fixture")
            routing.save({**DEFAULTS,"offpeak":"ark"})
            accounts=install_company_routes(app,ledger,credential,routing)
            accounts.configure("alice","fixture-password")
            seen=[]
            def handler(request):
                import json
                self.assertEqual(str(request.url),ARK_CHAT)
                self.assertEqual(request.headers["authorization"],"Bearer upstream-fixture")
                payload=json.loads(request.content)
                seen.append(payload)
                if payload.get("stream"):
                    return httpx.Response(200,headers={"content-type":"text/event-stream"},
                        content=b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
                return httpx.Response(200,json={"choices":[{"message":{"content":"ok"}}]})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as upstream, httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),base_url="http://local") as client:
                app.state.http=upstream
                def login(password):
                    return client.post("/v1/account/login",json={"username":"Alice","password":password})
                self.assertEqual((await login("incorrect")).status_code,401)
                session=(await login("fixture-password")).json()
                self.assertEqual(session["account_id"],"alice")
                token=session["access_token"]
                auth={"Authorization":"Bearer "+token}
                self.assertEqual((await client.get("/v1/account/me",headers=auth)).json()["id"],"alice")
                path="/agent/v1/chat/completions"
                body={"messages":[{"role":"user","content":"test"}],"model":"auto"}
                with patch.dict(os.environ,{"YEEHE_ARK_TEAM_KEY":"","YEEHE_ARK_TEAM_KEY_FILE":""}):
                    self.assertEqual((await client.post(path,headers=auth,json=body)).status_code,503)
                with patch.dict(os.environ,{"YEEHE_ARK_TEAM_KEY":"upstream-fixture","YEEHE_ARK_TEAM_KEY_FILE":""}):
                    self.assertEqual((await client.post(path,json=body)).status_code,401)
                    self.assertEqual((await client.post(path,headers=auth,json={**body,"model":"other"})).status_code,400)
                    self.assertEqual((await client.post(path,headers=auth,json=body)).json()["choices"][0]["message"]["content"],"ok")
                    tools=[{"type":"function","function":{"name":"test","parameters":{"type":"object"}}}]
                    response=await client.post(path,headers=auth,json={**body,"stream":True,"tools":tools})
                    self.assertIn("[DONE]",response.text)
                    self.assertEqual(seen[-1],{**body,"model":"ark-code-latest","stream":True,"tools":tools,"stream_options":{"include_usage":True}})
                    accounts.configure("alice","replacement-password")
                    self.assertEqual((await client.post(path,headers=auth,json=body)).status_code,401)
                    self.assertEqual((await login("fixture-password")).status_code,401)
                    new=(await login("replacement-password")).json()["access_token"]
                    Accounts(ledger).configure("alice")
                    self.assertEqual((await client.get("/v1/account/me",headers={"Authorization":"Bearer "+new})).status_code,401)

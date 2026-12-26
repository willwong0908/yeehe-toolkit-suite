import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from .accounts import Accounts
from .ark_key import store_key
from .agent import install_company_routes
from .auto_call import forward_auto
from .auto_routing import DEFAULTS, PROVIDERS, Routing
ARK_CHAT = PROVIDERS["ark"][1]+"/chat/completions"
from .ledger import Ledger, today
from .server import create_app, credential


class CompanyTest(unittest.IsolatedAsyncioTestCase):
    async def test_password_reset_during_upload_prevents_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "HOME":tmp, "USERPROFILE":tmp, "RELAY_HMAC_SECRET":"h"*32, "RELAY_ADMIN_TOKEN":"t"*32,
                "RELAY_DB":str(Path(tmp)/"db"), "FEISHU_APP_ID":"test", "FEISHU_APP_SECRET":"test",
                "FEISHU_OWNER_OPEN_ID":"ou_test", "YEEHE_ARK_TEAM_KEY":"test",
                "YEEHE_DEEPSEEK_TEAM_KEY":"test"}, clear=True), patch(
                    __package__+".server.settings", return_value={"users":{}, "rates":{}}):
            app = create_app()
            ledger = Ledger(os.environ["RELAY_DB"])
            accounts = Accounts(ledger)
            seen = []

            def provider(request):
                seen.append(request.url)
                return httpx.Response(429)

            async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream, httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://desktop") as desktop:
                app.state.http = upstream
                for model, prefix in (("auto","/agent"),("deepseek","")):
                    with self.subTest(model=model):
                        accounts.configure("tester", "fixture-password")
                        token = accounts.login("tester", "fixture-password")["access_token"]

                        async def body():
                            accounts.configure("tester", "changed-password")
                            yield json.dumps({"model":model,"purpose":"translation",
                                "messages":[{"role":"user","content":"test"}]}).encode()

                        res = await desktop.post(prefix+"/v1/chat/completions", content=body(),
                            headers={"Authorization":"Bearer "+token})
                        self.assertEqual(res.status_code, 401)
                        self.assertEqual(seen, [])
            with ledger.db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM calls").fetchone()[0], 0)

    async def test_revoked_session_does_not_start_backup_provider(self):
        for stream in (False, True):
            with self.subTest(stream=stream), tempfile.TemporaryDirectory() as tmp:
                app, ledger = FastAPI(), Ledger(Path(tmp) / "relay.db")
                routing = Routing(ledger, "test")
                routing.save({**DEFAULTS, "keys": {"ark":"fixture-ark", "deepseek":"fixture-backup"}})
                accounts = install_company_routes(app, ledger, credential, routing)
                accounts.configure("tester", "fixture-password")
                token = accounts.login("tester", "fixture-password")["access_token"]
                seen = []

                def provider(request):
                    seen.append(str(request.url))
                    accounts.configure("tester")
                    if stream:
                        return httpx.Response(200, headers={"content-type":"text/event-stream"},
                            content=b'data: {"error":{"code":"ServerOverloaded"}}\n\n')
                    return httpx.Response(429)

                async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as upstream, httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app), base_url="http://desktop") as desktop:
                    app.state.http = upstream
                    res = await desktop.post("/agent/v1/chat/completions",
                        headers={"Authorization":"Bearer "+token,
                                 "X-Yeehe-Batch":f"review/{'a'*32}/1/{'b'*32}/{'c'*32}"},
                        json={"model":"auto", "messages":[{"role":"user","content":"test"}], "stream":stream})
                self.assertEqual(res.status_code, 401)
                self.assertEqual(seen, [ARK_CHAT])
                with ledger.db() as db:
                    self.assertEqual([r[0] for r in db.execute("SELECT state FROM calls")], ["rejected"])
                    self.assertEqual([r[0] for r in db.execute(
                        "SELECT provider FROM auto_batch_attempts WHERE finished_at IS NOT NULL")], ["ark"])

    async def test_short_reply_finishes_while_title_is_still_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = FastAPI()
            ledger = Ledger(Path(tmp) / "relay.db")
            routing = Routing(ledger, "fixture")
            routing.save({**DEFAULTS, "keys":{"ark":"fixture-upstream"}})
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

    async def test_auto_batch_trace_survives_fallback_and_accepts_only_owner_failure_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, ledger = FastAPI(), Ledger(Path(tmp) / "relay.db")
            routing = Routing(ledger,"test")
            routing.save({**DEFAULTS,"keys":{"ark":"fixture-ark-key","deepseek":"fixture-fallback-key"}})
            accounts = install_company_routes(app,ledger,credential,routing)
            def login(name):
                accounts.configure(name,"fixture-password")
                return {"Authorization":"Bearer "+accounts.login(name,"fixture-password")["access_token"]}
            owner, other = login("tester"), login("other")
            run, packet, request_id = "a"*32, "b"*32, "c"*32
            trace = f"translation/{run}/3/{packet}/{request_id}"
            def reply(request):
                self.assertNotIn("x-yeehe-batch", request.headers)
                if str(request.url)==ARK_CHAT:
                    return httpx.Response(429,json={"error":{"message":"private upstream detail"}})
                return httpx.Response(200,json={"model":"deepseek-reported","choices":[{"finish_reason":"length"}],
                                                "usage":{"prompt_tokens":1,"completion_tokens":2}})
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as upstream, httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),base_url="http://fixture") as client:
                app.state.http = upstream
                body = {"model":"auto","messages":[{"role":"user","content":"private source text"}]}
                async def send(label):
                    return await client.post("/agent/v1/chat/completions",json=body,
                                             headers={**owner,"X-Yeehe-Batch":label})
                self.assertEqual((await send("private source text")).status_code,400)
                self.assertEqual((await send(trace)).status_code,200)
                async def report(who, reason):
                    return await client.post("/v1/batch-failure",json={"requestId":request_id,"reason":reason},headers=who)
                self.assertEqual((await report(other,"missing_items")).status_code,404)
                self.assertEqual((await report(owner,"private upstream detail")).status_code,400)
                self.assertEqual((await report(owner,"missing_items")).status_code,200)
            with ledger.db() as c:
                rows = c.execute("""SELECT a.*,c.purpose AS billed FROM auto_batch_attempts a
                    JOIN calls c ON c.id=a.call_id ORDER BY a.started_at""").fetchall()
                self.assertEqual([(r["provider"],r["outcome"],r["client_outcome"]) for r in rows],
                    [("ark","upstream_http_429",None),("deepseek","output_limit","missing_items")])
                self.assertEqual(rows[-1]["response_model"],"deepseek-reported")
                self.assertTrue(all(r["started_at"]<=r["finished_at"] and
                    (r["run_id"],r["batch_no"],r["packet_id"],r["request_id"],r["billed"])==
                    (run,3,packet,request_id,"translation") for r in rows))
                dump = "".join(c.iterdump())
                self.assertNotIn("private upstream detail",dump)
                self.assertNotIn("private source text",dump)

    async def test_trace_write_faults_do_not_interrupt_inference_or_settlement(self):
        failures = {
            "start": "BEFORE INSERT",
            "link": "BEFORE UPDATE OF call_id",
            "finish": "BEFORE UPDATE OF finished_at",
        }
        for phase, when in failures.items():
            for stream in (False, True):
                for fallback in (False, True):
                    with self.subTest(phase=phase, stream=stream, fallback=fallback), tempfile.TemporaryDirectory() as tmp:
                        app, ledger = FastAPI(), Ledger(Path(tmp) / "relay.db")
                        routing = Routing(ledger, "test")
                        routing.save({**DEFAULTS, "keys": {"ark": "fixture-ark", "deepseek": "fixture-backup"}})
                        accounts = install_company_routes(app, ledger, credential, routing)
                        accounts.configure("tester", "fixture-password")
                        auth = "Bearer " + accounts.login("tester", "fixture-password")["access_token"]
                        trace = f"review/{'a'*32}/1/{'b'*32}/{'c'*32}"
                        predicate = " WHEN NEW.finished_at IS NULL" if phase == "link" else ""
                        with ledger.db() as c:
                            c.execute(f"""CREATE TRIGGER trace_fault {when} ON auto_batch_attempts{predicate}
                                BEGIN SELECT RAISE(ABORT, 'sensitive synthetic storage error'); END""")
                        seen = []
                        def upstream_reply(request):
                            seen.append(str(request.url))
                            if fallback and str(request.url) == ARK_CHAT:
                                return httpx.Response(429, json={"error": {"message": "fixture capacity"}})
                            if stream:
                                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                    content=b'data: {"choices":[{"delta":{"content":"fixture-ok"}}]}\n\n'
                                            b'data: {"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":40}}\n\n'
                                            b'data: [DONE]\n\n')
                            return httpx.Response(200, json={
                                "choices": [{"message": {"content": "fixture-ok"}}],
                                "usage": {"prompt_tokens": 100, "completion_tokens": 40},
                            })
                        with patch.object(ledger, "settle", wraps=ledger.settle) as settle, self.assertLogs(
                            "services.model_relay.ledger", level="WARNING"
                        ) as logs:
                            async with httpx.AsyncClient(transport=httpx.MockTransport(upstream_reply)) as upstream, httpx.AsyncClient(
                                transport=httpx.ASGITransport(app=app), base_url="http://fixture"
                            ) as client:
                                app.state.http = upstream
                                response = await client.post("/agent/v1/chat/completions",
                                    headers={"Authorization": auth, "X-Yeehe-Batch": trace},
                                    json={"model": "auto", "stream": stream, "messages": [{"role": "user", "content": "fixture"}]})
                            self.assertEqual(response.status_code, 200)
                            self.assertIn("fixture-ok", response.text)
                            if stream:
                                self.assertIn("data: [DONE]", response.text)
                            self.assertEqual(len(logs.output), 2 if fallback else 1)
                            self.assertTrue(all(phase in event and "sensitive synthetic" not in event for event in logs.output))
                            self.assertEqual(settle.call_count, 2 if fallback else 1)
                        backup = PROVIDERS["deepseek"][1] + "/chat/completions"
                        self.assertEqual(seen, [ARK_CHAT, backup] if fallback else [ARK_CHAT])
                        with ledger.db() as c:
                            rows = [tuple(r) for r in c.execute("SELECT state, tokens, amount FROM calls ORDER BY rowid")]
                        self.assertEqual([(state, tokens) for state, tokens, _ in rows],
                            [("rejected", 0), ("done", 140)] if fallback else [("done", 140)])
                        if fallback:
                            self.assertEqual(rows[0][2], 0)
                            self.assertGreater(rows[1][2], 0)

    async def test_authoritative_billing_failure_still_stops_traced_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "relay.db")
            routing = Routing(ledger, "test")
            routing.save({**DEFAULTS, "keys": {"ark": "fixture-ark"}})
            def no_inference(request):
                self.fail("billing failure must stop inference")
            with patch.object(ledger, "begin", side_effect=sqlite3.OperationalError("fixture billing failure")):
                async with httpx.AsyncClient(transport=httpx.MockTransport(no_inference)) as upstream:
                    with self.assertRaises(sqlite3.OperationalError):
                        await forward_auto({"messages": [{"role": "user", "content": "fixture"}]},
                            {"id": "tester", "name": "Fixture"}, upstream, ledger, routing,
                            trace=("review", "a"*32, "1", "b"*32, "c"*32))
            with ledger.db() as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM calls").fetchone()[0], 0)

    def test_trace_schema_and_restart_failures_leave_billing_available(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(Ledger, "initialize_auto_trace",
                side_effect=sqlite3.OperationalError("synthetic trace initialization failure")):
            with self.assertLogs("services.model_relay.ledger", level="WARNING") as logs:
                ledger = Ledger(Path(tmp) / "relay.db")
                call = ledger.begin("tester", "Fixture", "test-model", "review", today())
                ledger.recover_inflight()
            with ledger.db() as c:
                self.assertEqual(c.execute("SELECT state FROM calls WHERE id=?", (call,)).fetchone()[0], "pending")
            self.assertEqual(len(logs.output), 2)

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
            routing.save(DEFAULTS)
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
                    catalog=await client.get("/agent/v1/models",headers=auth)
                    self.assertEqual(catalog.json()["data"][0]["context_reference"],1048576)
                    self.assertEqual(catalog.json()["data"][0]["max_output_tokens"],262144)
                    self.assertEqual((await client.post(path,headers=auth,json={**body,"model":"other"})).status_code,400)
                    self.assertEqual((await client.post(path,headers=auth,json=body)).json()["choices"][0]["message"]["content"],"ok")
                    tools=[{"type":"function","function":{"name":"test","parameters":{"type":"object"}}}]
                    response=await client.post(path,headers=auth,json={**body,"stream":True,"tools":tools})
                    self.assertIn("[DONE]",response.text)
                    self.assertEqual(seen[-1],{**body,"model":"ark-code-latest","max_tokens":262144,"stream":True,"tools":tools,"stream_options":{"include_usage":True}})
                    accounts.configure("alice","replacement-password")
                    self.assertEqual((await client.post(path,headers=auth,json=body)).status_code,401)
                    self.assertEqual((await login("fixture-password")).status_code,401)
                    new=(await login("replacement-password")).json()["access_token"]
                    Accounts(ledger).configure("alice")
                    self.assertEqual((await client.get("/v1/account/me",headers={"Authorization":"Bearer "+new})).status_code,401)

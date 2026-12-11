import asyncio
import hashlib
import hmac
import json
import os
import sqlite3
import tempfile
from contextlib import closing, nullcontext
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from .server import BATCH_DEADLINE_SECONDS, PROVIDERS, create_app,digest,send_alert,specialist_payload
from .catalog import DEFAULT_BASE
from .auto_routing import PROVIDERS as AUTO_PROVIDERS, SPECIALIST_MODELS, DEEPSEEK_PEAK_MODEL, DEEPSEEK_OFFPEAK_MODEL
from .ledger import Ledger,price,today


class RelayTests(unittest.IsolatedAsyncioTestCase):
    def test_gemini_specialist_output_budget(self):
        route = {"base": DEFAULT_BASE}
        for purpose in ("translation", "review"):
            body = {"model": "gemini-3.8-flash", "purpose": purpose, "messages": []}
            with self.subTest(purpose=purpose):
                payload = specialist_payload(body, route)
                self.assertEqual(payload, {"model": body["model"], "messages": [], "max_tokens": 65536})
                self.assertEqual(specialist_payload({**body, "max_tokens": 512}, route)["max_tokens"], 512)
                alias = specialist_payload({**body, "max_completion_tokens": 16384}, route)
                self.assertEqual(alias["max_tokens"], 16384)
                self.assertNotIn("max_completion_tokens", alias)
                self.assertNotIn("max_tokens", specialist_payload(body, {"base": "https://other.example/v1"}))
                self.assertNotIn("max_tokens", specialist_payload({**body, "model": "other"}, route))

    async def test_specialist_dispatch_both_purposes_for_all_published_routes(self):
        ark = AUTO_PROVIDERS["ark"][1]
        native = AUTO_PROVIDERS["deepseek"][1]
        # Fixture ceilings deliberately differ across base URLs, including the two legs of "deepseek".
        caps = {DEFAULT_BASE:{m:49152 for m in PROVIDERS},ark:{m:16000 for m in SPECIALIST_MODELS},
                native:{DEEPSEEK_OFFPEAK_MODEL:12288}}
        caps[ark][DEEPSEEK_PEAK_MODEL] = 20000
        rate = {"input":1,"output":2,"cache_read":1,"cache_write":1}
        with tempfile.TemporaryDirectory() as tmp:
            master = "f"*40
            cfg = {"users":{digest(master,"identity:fixture"):{"id":"u","name":"Fixture"}},
                   "currency":"CNY","unit":"million_tokens","rates":{m:rate for m in PROVIDERS},
                   "specialist_output_limits":caps}
            config = Path(tmp)/"config.json"
            config.write_text(json.dumps(cfg))
            env = {"RELAY_HMAC_SECRET":master,"RELAY_ADMIN_TOKEN":"a"*32,"RELAY_DB":str(Path(tmp)/"db"),
                   "RELAY_CONFIG":str(config),"FEISHU_APP_ID":"test","FEISHU_APP_SECRET":"test",
                   "FEISHU_OWNER_OPEN_ID":"ou_test","YEEHE_ARK_TEAM_KEY":"test","YEEHE_DEEPSEEK_TEAM_KEY":"test",
                   **{"RAYIN_"+g+"_KEY":"test" for g in PROVIDERS.values()}}
            sent=[]
            def upstream(request):
                sent.append((str(request.url),json.loads(request.content),request.extensions["timeout"]))
                return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":"{}"}}],
                    "usage":{"prompt_tokens":10,"completion_tokens":10}})
            with patch.dict(os.environ,env):
                app = create_app()
                admin = {"Authorization":"Bearer "+"a"*32}
                async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as http, httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app),base_url="http://fixture") as client:
                    app.state.http=http
                    login=await client.post("/v1/session",headers={"Authorization":"Bearer fixture"})
                    auth={"Authorization":"Bearer "+login.json()["access_token"]}
                    routes=[(m,m,DEFAULT_BASE,"peak") for m in PROVIDERS]
                    routes += [(m,m,ark,"peak") for m in SPECIALIST_MODELS if m!="deepseek"]
                    routes += [("deepseek",DEEPSEEK_PEAK_MODEL,ark,"peak"),("deepseek",DEEPSEEK_OFFPEAK_MODEL,native,"offpeak")]
                    for public,actual,base,slot in routes:
                        opened=await client.put("/admin/models/"+public,headers=admin,json={"translation":True,"review":True})
                        self.assertEqual(opened.status_code,200)
                        for purpose in ("translation","review"):
                            with self.subTest(model=public,actual=actual,purpose=purpose), patch(__package__+".catalog.period",return_value=slot):
                                body={"model":public,"purpose":purpose,"messages":[{"role":"user","content":"fixture"}]}
                                reply=await client.post("/v1/chat/completions",headers=auth,json=body)
                                self.assertEqual(reply.status_code,200)
                                destination,packet,timeout=sent[-1]
                                self.assertEqual(destination,base+"/chat/completions")
                                parameter="max_completion_tokens" if PROVIDERS.get(actual)=="GPT" else "max_tokens"
                                self.assertEqual(packet,{"messages":body["messages"],"model":actual,parameter:caps[base][actual]})
                                self.assertEqual(timeout["read"],BATCH_DEADLINE_SECONDS)
                    self.assertEqual(len(sent),len(routes)*2)
                    for status in (401,402,403,429):
                        async with httpx.AsyncClient(transport=httpx.MockTransport(
                                lambda _:httpx.Response(status,json={"error":"fixture"}))) as refused:
                            app.state.http=refused
                            response=await client.post("/v1/chat/completions",headers=auth,json=body)
                            self.assertEqual(response.status_code,502)
                            self.assertEqual(response.headers["X-Yeehe-Upstream-Status"],str(status))
                    with Ledger(env["RELAY_DB"]).db() as c:
                        self.assertEqual(c.execute("SELECT COUNT(*) FROM calls WHERE state='rejected'").fetchone()[0],4)
                    async def delayed(request):
                        await asyncio.sleep(1)
                        return httpx.Response(200,json={})
                    async with httpx.AsyncClient(transport=httpx.MockTransport(delayed)) as slow:
                        app.state.http=slow
                        with patch(__package__+".server.BATCH_DEADLINE_SECONDS",0.02):
                            timed_out=await client.post("/v1/chat/completions",headers=auth,json=body)
                        self.assertEqual(timed_out.status_code,502)
                        self.assertIn("待核对",timed_out.json()["detail"])
                        held=await client.post("/v1/chat/completions",headers=auth,json=body)
                        self.assertEqual(held.status_code,503)

    def test_unknown_route_budget_and_explicit_override(self):
        body={"model":"custom","messages":[]}
        route={"base":"https://custom.example/v1"}
        self.assertEqual(specialist_payload(body,route),body)
        for k in ("max_tokens","max_completion_tokens"):
            self.assertEqual(specialist_payload({**body,k:4096},route),{**body,k:4096})
            with self.assertRaises(HTTPException):
                specialist_payload({**body,k:4096},{**route,"output_limit":4095})
        with self.assertRaises(HTTPException):
            specialist_payload({**body,"max_tokens":8,"max_completion_tokens":9},route)

    def test_usage_range_shares_snapshot_between_user_and_model_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "usage.db")
            day = "2026-12-10"
            call = db.begin("fixture", "Fixture", "mock", "review", day)
            snapshot_db = db.db
            writes = []

            def settle_before_model_query(statement):
                if "FROM calls WHERE day BETWEEN" in statement and not writes:
                    writes.append(call)
                    db.settle(call, 17, 2_000_000)

            with snapshot_db() as conn:
                conn.set_trace_callback(settle_before_model_query)
                with patch.object(db, "db", side_effect=lambda: nullcontext(conn) if not writes else snapshot_db()):
                    current = db.summary(day, "2026-01-01", day)

            self.assertEqual(writes, [call])
            self.assertEqual((current["tokens"], current["models"][0]["tokens"]), (0, 0))
            later = db.summary(day, "2026-01-01", day)
            self.assertEqual((later["tokens"], later["models"][0]["tokens"]), (17, 17))

    async def test_auth_dispatch_budget_and_outbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            master="f"*40
            fp=digest(master,"identity:simulated-user")
            cfg={"users":{fp:{"id":"u","name":"Sample"}},"currency":"CNY","unit":"million_tokens",
                 "rates":{"gpt-6.2-sol":{"input":1,"output":2,"cache_read":0.1,"cache_write":1}}}
            config=Path(tmp)/"config.json"
            config.write_text(json.dumps(cfg))
            env={"RELAY_HMAC_SECRET":master,"RELAY_ADMIN_TOKEN":"a"*32,"RELAY_DB":str(Path(tmp)/"db"),
                 "RELAY_CONFIG":str(config),"FEISHU_APP_ID":"fixture","FEISHU_APP_SECRET":"fixture",
                 "FEISHU_OWNER_OPEN_ID":"ou_test","RAYIN_GPT_KEY":"simulated-upstream"}
            upstream=[]
            plans=[]
            def handle(req):
                upstream.append((req.headers["authorization"],json.loads(req.content)))
                if plans:
                    return plans.pop(0)
                return httpx.Response(200,json={"choices":[],"usage":{"prompt_tokens":99_999_999,"completion_tokens":1}})
            with patch.dict(os.environ,env):
                app=create_app()
                async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as out, httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
                    app.state.http=out
                    def monitor_reply(request):
                        self.assertEqual(request.url.path, "/index.html")
                        if request.headers["Authorization"] == "Basic c3RhZmY6Zml4dHVyZQ==":
                            return httpx.Response(200)
                        return httpx.Response(401)
                    async with httpx.AsyncClient(transport=httpx.MockTransport(monitor_reply),base_url="http://monitor") as monitor:
                        app.state.monitor=monitor
                        for path in ("/admin","/admin/usage","/admin/models"):
                            response=await client.get(path,auth=("staff","fixture"))
                            self.assertEqual(response.status_code,200)
                            if path == "/admin":
                                # Both deployments serve only the dashboard HTML, not adjacent files.
                                self.assertIn("<style>", response.text)
                                self.assertIn("prefers-color-scheme:dark", response.text)
                                self.assertNotIn('href="dashboard.css"', response.text)
                                self.assertEqual(response.headers["cache-control"],"no-store")
                            rejected=await client.get(path,auth=("staff","incorrect"))
                            self.assertEqual(rejected.status_code,401)
                            self.assertEqual(rejected.headers["www-authenticate"],'Basic realm="Yeehe Monitor"')
                    admin={"Authorization":"Bearer "+"a"*32}
                    bad=await client.post("/v1/session",headers={"Authorization":"Bearer other"})
                    self.assertEqual(bad.status_code,401)
                    login=await client.post("/v1/session",headers={"Authorization":"Bearer simulated-user"})
                    auth={"Authorization":"Bearer "+login.json()["access_token"]}
                    m="gpt-6.2-sol"
                    res=await client.put("/admin/models/"+m,headers=admin,json={"translation":True,"review":False})
                    self.assertEqual(res.status_code,200)
                    self.assertEqual((await client.get("/v1/models?purpose=review",headers=auth)).json()["data"],[])
                    body={"model":m,"purpose":"translation","messages":[{"role":"user","content":"sample"}]}
                    async def call():
                        return (await client.post("/v1/chat/completions",headers=auth,json=body)).status_code
                    plans.append(httpx.Response(404,json={"error":"unavailable"}))
                    self.assertEqual(await call(),502)
                    plans.append(httpx.Response(200,json={"choices":[]}))
                    self.assertEqual(await call(),502)
                    self.assertEqual(await call(),503)
                    db=Ledger(env["RELAY_DB"])
                    with db.db() as conn:
                        rid=conn.execute("SELECT id FROM calls WHERE state='pending'").fetchone()[0]
                    db.settle(rid,0,0,"reconciled")
                    self.assertEqual(sorted(await asyncio.gather(call(),call())),[200,429])
                    self.assertEqual(len(upstream),3)
                    self.assertEqual(upstream[0][0],"Bearer simulated-upstream")
                    self.assertNotIn("purpose",upstream[0][1])
                    summary=(await client.get("/admin/usage",headers=admin)).json()
                    self.assertEqual(summary['users'][0]['estimated_cost'],100.000001)
                    db=Ledger(env['RELAY_DB'])
                    for day, tokens in [("2026-01-01", 4), ("2026-12-06", 8),
                                        ("2026-12-07", 16), ("2026-12-10", 32)]:
                        rid=db.begin("range-fixture","Range fixture",m,"review",day)
                        db.settle(rid,tokens,0)
                    with patch("services.model_relay.server.today", return_value="2026-12-10"):
                        for period, start, tokens in [
                            ("day","2026-12-10",32), ("week","2026-12-07",48),
                            ("month","2026-12-01",56), ("year","2026-01-01",60),
                        ]:
                            res=await client.get("/admin/usage",headers=admin,params={"period":period})
                            self.assertEqual(res.status_code,200)
                            usage=res.json()
                            self.assertEqual((usage["start_date"],usage["end_date"]),(start,"2026-12-10"))
                            self.assertEqual(next(u["tokens"] for u in usage["users"] if u["id"]=="range-fixture"),tokens)
                            self.assertEqual(sum(u["tokens"] for u in usage["users"]),sum(model["tokens"] for model in usage["models"]))
                    alert=db.next_alert()
                    self.assertIsNotNone(alert)
                    self.assertIsNone(db.next_alert())
                    db.message_sent(alert['id'],'om_mock','ou_test')
                    db.urgent_sent(alert['id'])
                    self.assertEqual(db.summary(today())['users'][0]['alert_status'],'urgent_sent')
                    rid=db.begin("other","Other",m,"translation",today(),"stable-id")
                    with self.assertRaises(FileExistsError):
                        db.begin("other","Other",m,"translation",today(),rid)
                    parallel=db.begin("other","Other",m,"translation",today())
                    db.await_receipt(parallel)
                    with self.assertRaises(RuntimeError):
                        db.begin("other","Other",m,"translation",today())
                    db.settle(parallel,0,0,"reconciled")
                    db.settle(rid,7,1234)
                    with self.assertRaises(FileExistsError):
                        db.begin("other","Other",m,"translation",today(),rid)
                    self.assertEqual(db.summary(today())["users"][1]["estimated_cost"],0.001234)
                    # Simulate a dropped Feishu ack: retry keeps its original message UUID.
                    rid=db.begin("other","Other",m,"translation",today())
                    db.settle(rid,1,100_000_000)
                    first=db.next_alert()
                    with db.db() as conn:
                        conn.execute("UPDATE alerts SET retry_at=0 WHERE id=?", (first["id"],))
                    self.assertEqual(db.next_alert()["id"],first["id"])
                    self.assertEqual(db.begin("u","Sample",m,"translation","2099-01-01","fresh-day"),"fresh-day")

    async def test_failed_push_retries_same_uuid_and_recipient(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Ledger(str(Path(tmp)/"test.db"))
            rid=db.begin("u","Tester","m","translation",today())
            db.settle(rid,1,100_000_001)
            a=db.next_alert()
            messages=[]
            urgent_calls=[]
            def handle(req):
                if "tenant_access_token" in str(req.url):
                    return httpx.Response(200,json={"tenant_access_token":"mock"})
                data=json.loads(req.content)
                if req.method=="PATCH":
                    self.assertEqual(req.url.path, "/open-apis/im/v1/messages/om_test/urgent_app")
                    self.assertEqual(req.url.params["user_id_type"], "open_id")
                    self.assertEqual(data["user_id_list"], ["ou_test"])
                    urgent_calls.append(req)
                    if len(urgent_calls)==1:
                        return httpx.Response(403)
                    invalid = ["ou_test"] if len(urgent_calls)==2 else []
                    return httpx.Response(200,json={"code":0,"data":{"invalid_user_id_list":invalid}})
                messages.append((data["uuid"],data["receive_id"]))
                return httpx.Response(200,json={"code":100} if len(messages)==1 else {"code":0,"data":{"message_id":"om_test"}})
            def requeue(db):
                with db.db() as conn:
                    conn.execute("UPDATE alerts SET retry_at=0")
                return db.next_alert()
            credentials={"FEISHU_APP_ID":"mock","FEISHU_APP_SECRET":"mock","FEISHU_OWNER_OPEN_ID":"ou_test"}
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                await send_alert(client,db,credentials,a)
                self.assertEqual(db.summary(today())["users"][0]["alert_status"],"pending")
                await send_alert(client,db,credentials,requeue(db))
                self.assertEqual(db.summary(today())["users"][0]["alert_status"],"urgent_pending")
                db=Ledger(str(Path(tmp)/"test.db")) # Restart between message and urgency.
                await send_alert(client,db,credentials,requeue(db))
                self.assertEqual(db.summary(today())["users"][0]["alert_status"],"urgent_pending")
                await send_alert(client,db,credentials,requeue(db))
            self.assertEqual(messages,[(a["id"],"ou_test")]*2)
            self.assertEqual(len(urgent_calls),3)
            self.assertEqual(db.summary(today())["users"][0]["alert_status"],"urgent_sent")
            self.assertIsNone(requeue(db))

    def test_migrate_legacy_alerts_without_resending_completed_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/"test.db")
            with closing(sqlite3.connect(path)) as c, c:
                c.execute("CREATE TABLE alerts(day TEXT,uid TEXT,name TEXT,amount INTEGER,id TEXT,state TEXT,retry_at INTEGER,PRIMARY KEY(day,uid))")
                for uid,state in (("a","sent"),("b","pending")):
                    c.execute("INSERT INTO alerts VALUES (?,?,?,?,?,?,?)", (today(),uid,uid,101000000,uid,state,0))
            db=Ledger(path)
            self.assertEqual(db.next_alert()["id"],"b")
            self.assertIsNone(db.next_alert())

    def test_exact_budget_stops_and_only_excess_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Ledger(str(Path(tmp)/"test.db"))
            for uid,amount in [("exact",100_000_000),("over",100_000_001)]:
                rid=db.begin(uid,uid,"m","translation",today())
                db.settle(rid,1,amount)
                with self.assertRaises(OverflowError):
                    db.begin(uid,uid,"m","translation",today())
            self.assertEqual(db.next_alert()["uid"],"over")
            self.assertIsNone(db.next_alert())

    def test_long_tier_and_claude_write_lifetimes(self):
        base={"input":1,"output":2,"cache_read":0.1,"cache_write":2,"cache_write_1h":3}
        rates={**base,"long_context":{"above":10,"input":2,"output":4,"cache_read":1,"cache_write":3,"cache_write_1h":5}}
        self.assertEqual(price({"prompt_tokens":10,"completion_tokens":1},rates),(11,12))
        self.assertEqual(price({"prompt_tokens":11,"completion_tokens":1},rates),(12,26))
        usage={"prompt_tokens":20,"completion_tokens":1,"prompt_tokens_details":{
            "cached_tokens":2,"cache_creation_tokens":8,"cache_creation":{
                "ephemeral_5m_input_tokens":3,"ephemeral_1h_input_tokens":2}}}
        self.assertEqual(price(usage,rates),(21,60))

    def test_cache_and_unknown_usage(self):
        self.assertEqual(price({"prompt_tokens":20,"completion_tokens":5,"prompt_tokens_details":{
            "cached_tokens":9,"cache_creation_tokens":1}},{"input":10,"output":20,"cache_read":2,"cache_write":12}),
            (25,230))
        self.assertEqual(price({"prompt_tokens":20,"completion_tokens":0},
            {"input":10,"output":20,"cache_read":2,"cache_write":12}), (20,200))
        with self.assertRaises(ValueError):
            price({"prompt_tokens":1,"completion_tokens":2,"prompt_tokens_details":{"cached_tokens":2}}, {})

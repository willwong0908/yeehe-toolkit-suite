import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from .accounts import Accounts
from .auto_call import AutoResponse, forward_auto
from .auto_routing import DEFAULTS, HOLIDAYS, Routing, period
from .ledger import BEIJING, Ledger
from .staff_admin import StaffAdmin


class AutoAdminTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(str(Path(tmp.name)/"relay.db"))
        self.routing = Routing(self.ledger,"test-master")

    def test_deepseek_billing_schedule(self):
        def slot(value):
            return period(datetime.fromisoformat(value).replace(tzinfo=BEIJING), HOLIDAYS)
        for clock, expected in [("08:59","offpeak"),("09:00","peak"),("11:59","peak"),
                                ("12:00","offpeak"),("14:00","peak"),("18:00","offpeak")]:
            self.assertEqual(slot("2026-12-07T"+clock),expected)
        for day in ["2026-12-06","2026-10-01","2027-02-08","2027-01-01"]:
            self.assertEqual(slot(day+"T10:00"),"offpeak")
        self.assertEqual(period(datetime(2026,12,7,2,tzinfo=timezone.utc),HOLIDAYS),"peak")

    async def test_route_stream_and_accounting(self):
        self.routing.save({**DEFAULTS,"keys":{"deepseek":"ds-fixture","ark":"ark-fixture"}})
        self.assertNotIn("fixture",json.dumps(self.routing.describe()))
        staff={"id":"staff01","name":"测试"}
        calls=[]
        def reply(req):
            body=json.loads(req.content)
            calls.append((req.url.host,req.headers["authorization"],body["model"]))
            if body.get("stream") and req.url.host=="ark.cn-beijing.volces.com":
                return httpx.Response(403,json={"error":{"code":"OperationDenied.ServiceOverdue"}})
            data={"model":body["model"],"choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":100,"prompt_cache_hit_tokens":10}}
            if body.get("stream"):
                self.assertEqual(body["thinking"],{"type":"disabled"})
                self.assertEqual(body["max_tokens"],512)
                self.assertNotIn("max_completion_tokens",body)
                self.assertTrue(body["stream_options"]["include_usage"])
                return httpx.Response(200,text="data: "+json.dumps(data)+"\n\ndata: [DONE]\n\n",
                                      headers={"content-type":"text/event-stream"})
            return httpx.Response(200,json=data)
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            for slot,stream in [("offpeak",True),("peak",False)]:
                with patch("services.model_relay.auto_call.period",return_value=slot):
                    out=await forward_auto({"model":"auto","messages":[{"role":"assistant","content":"prior reply"}],
                                            "tools":[{"type":"function","function":{"name":"lookup"}}],
                                            "max_completion_tokens":512,"stream":stream},
                                           staff,client,self.ledger,self.routing)
                    if stream:
                        text="".join([x async for x in out.body_iterator])
                        self.assertIn('"model":"auto"',text)
                        self.assertIn('data: [DONE]',text)
                        await out.finish()
                    else:
                        self.assertEqual(json.loads(out.body)["model"],"auto")
        self.assertEqual(calls,[("ark.cn-beijing.volces.com","Bearer ark-fixture","ark-code-latest"),
                                ("api.deepseek.com","Bearer ds-fixture","deepseek-v4-pro"),
                                ("ark.cn-beijing.volces.com","Bearer ark-fixture","ark-code-latest")])
        with self.ledger.db() as c:
            rows=c.execute("SELECT uid,amount,tokens,state FROM calls ORDER BY rowid").fetchall()
        self.assertEqual([tuple(r) for r in rows],[("staff01",0,0,"rejected"),("staff01",5807,1100,"done"),("staff01",0,1100,"done")])

    async def test_desktop_abort_cancels_upstream_and_keeps_account_available(self):
        self.routing.save({**DEFAULTS, "keys":{"deepseek":"fixture-upstream"}})
        for phase in ("headers", "stream", "write"):
            with self.subTest(phase=phase):
                started, closed = asyncio.Event(), asyncio.Event()
                class Stream(httpx.AsyncByteStream):
                    async def __aiter__(self):
                        yield b'data: {"id":"provider-123","choices":[]}\n\n'
                        await asyncio.Event().wait()
                    async def aclose(self):
                        closed.set()

                async def upstream(request):
                    if phase == "headers":
                        started.set()
                        try:
                            await asyncio.Event().wait()
                        finally:
                            closed.set()
                    return httpx.Response(200, headers={"content-type":"text/event-stream"}, stream=Stream())

                async def receive():
                    if phase == "write":
                        await asyncio.Event().wait()
                    await started.wait()
                    return {"type":"http.disconnect"}

                async def send(message):
                    if message.get("body"):
                        started.set()
                        if phase == "write":
                            raise BrokenPipeError()

                async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
                    body = {"messages":[{"role":"user","content":"hello"}], "stream":True}
                    response = AutoResponse(lambda stopped: forward_auto(body, {"id":phase,"name":phase},
                                            client, self.ledger, self.routing, stopped))
                    await asyncio.wait_for(response({}, receive, send), 3)
                    self.assertTrue(closed.is_set())
                with self.ledger.db() as db:
                    row = db.execute("SELECT * FROM calls WHERE uid=?", (phase,)).fetchone()
                self.assertEqual((row["state"], row["tokens"], row["amount"]), ("cancelled_pending",0,0))
                self.assertEqual(row["upstream_id"], None if phase == "headers" else "provider-123")
                self.assertGreater(row["budget_hold"], 0)
                rid = self.ledger.begin(phase,phase,"model","auto",row["day"])
                self.ledger.settle(rid, 2, 100_000_000 - row["budget_hold"])
                with self.assertRaises(OverflowError):
                    self.ledger.begin(phase,phase,"model","auto",row["day"])
                self.ledger.settle(row["id"], 5, 10, "interrupted")
                self.ledger.settle(row["id"], 5, 10, "interrupted")
                self.ledger.begin(phase,phase,"model","auto",row["day"])
                user = next(u for u in self.ledger.summary(row["day"])["users"] if u["id"] == phase)
                self.assertEqual((user["tokens"],user["pending"],user["reserved_cost"]), (7,0,0))

    async def test_disconnect_after_usage_settles_only_reported_tokens(self):
        self.routing.save({**DEFAULTS,"keys":{"deepseek":"fixture-deepseek","ark":"fixture-ark"}})
        for slot in ("ark", "deepseek"):
            with self.subTest(provider=slot):
                async def handle(request):
                    if slot == "deepseek" and request.url.host == "ark.cn-beijing.volces.com":
                        return httpx.Response(429)
                    return httpx.Response(200, headers={"content-type":"text/event-stream"},
                        text='data: {"usage":{"prompt_tokens":7,"completion_tokens":2}}\n\ndata: [DONE]\n\n')
                async def receive():
                    await asyncio.Event().wait()
                async def send(message):
                    if b'"usage"' in message.get("body",b""):
                        raise BrokenPipeError()
                async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                    body = {"messages":[{"role":"user","content":"hello"}], "stream":True}
                    response = AutoResponse(lambda stopped: forward_auto(body, {"id":slot,"name":slot},
                                            client, self.ledger, self.routing, stopped))
                    await asyncio.wait_for(response({},receive,send), 3)
                with self.ledger.db() as db:
                    state,tokens,hold = db.execute("SELECT state,tokens,budget_hold FROM calls WHERE uid=? AND state<>'rejected'",
                                                   (slot,)).fetchone()
                self.assertEqual((state,tokens,hold), ("interrupted",9,0))

    async def test_primary_uses_ark_in_offpeak_even_with_legacy_slot_configuration(self):
        self.routing.save({**DEFAULTS,"keys":{"ark":"fixture-ark","deepseek":"fixture-ds"}})
        with self.ledger.db() as db:
            db.execute("UPDATE auto_config SET settings=?", (json.dumps({**DEFAULTS,
                       "peak":"deepseek","offpeak":"deepseek"}),))
        addresses = []
        def reply(request):
            addresses.append(request.url.host)
            return httpx.Response(200,json={"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            with patch("services.model_relay.auto_call.datetime") as clock:
                for hour in (8, 10, 19):
                    clock.now.return_value = datetime(2026,12,10,hour,tzinfo=BEIJING)
                    body = {"messages":[{"role":"user","content":"fixture"}]}
                    result = await forward_auto(body,{"id":"fixture","name":"Fixture"},client,self.ledger,self.routing)
                    self.assertEqual(result.status_code,200)
        self.assertEqual(addresses,["ark.cn-beijing.volces.com"]*3)

    async def test_primary_failover_boundaries(self):
        self.routing.save({**DEFAULTS, "keys":{"ark":"fixture-ark","deepseek":"fixture-ds"}})
        staff = {"id":"fixture","name":"Fixture"}
        success = {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}}
        for response, expected in [
            (httpx.Response(402), True),
            (httpx.Response(429,json={"error":{"code":"QuotaExceeded.AgentPlanQuotaExceeded"}}), True),
            (httpx.Response(503), True),
            (httpx.ConnectError("offline"), True),
            (httpx.Response(403,json={"error":{"code":"InputTextSensitiveContentDetected"}}), False),
            (httpx.Response(400,json={"error":{"code":"InvalidArgument"}}), False),
            (httpx.ReadTimeout("outcome unknown"), False),
        ]:
            with self.subTest(response=response):
                calls = []
                def reply(request):
                    calls.append(request.url.host)
                    if len(calls)>1:
                        return httpx.Response(200,json=success)
                    if isinstance(response,Exception):
                        raise response
                    return response
                async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                    try:
                        result = await forward_auto({"messages":[{"role":"user","content":"q"}]},staff,client,self.ledger,self.routing)
                    except HTTPException:
                        self.assertFalse(expected)
                    else:
                        self.assertTrue(expected)
                        self.assertEqual(result.status_code,200)
                self.assertEqual(calls,["ark.cn-beijing.volces.com"]+(["api.deepseek.com"] if expected else []))

    async def test_quota_sse_fallback_only_before_first_model_event(self):
        self.routing.save({**DEFAULTS, "keys":{"ark":"fixture-ark","deepseek":"fixture-ds"}})
        quota = 'data: {"error":{"code":"QuotaExceeded.AgentPlanQuotaExceeded"}}\n\n'
        token = 'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
        for late in (False,True):
            calls = []
            def reply(request):
                calls.append(request.url.host)
                payload = ((token if late else ": heartbeat\n\n")+quota if len(calls)==1 else token+'data: [DONE]\n\n')
                return httpx.Response(200,text=payload,headers={"content-type":"text/event-stream"})
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                out = await forward_auto({"messages":[],"stream":True},{"id":str(late),"name":"Fixture"},client,self.ledger,self.routing)
                text = "".join([chunk async for chunk in out.body_iterator])
                await out.finish()
                self.assertEqual(text.count("hello"),1)
                self.assertEqual(len(calls),1 if late else 2)
                self.assertEqual("[DONE]" in text,not late)

    def test_upgrade_preserves_keys_and_backup_model_and_ignores_old_slots(self):
        self.routing.save({**DEFAULTS,"keys":{"ark":"fixture-ark","deepseek":"fixture-ds"}})
        with self.ledger.db() as c:
            c.execute("UPDATE auto_config SET settings=?", (json.dumps({**DEFAULTS,"peak":"deepseek",
                      "offpeak":"deepseek","holidays":"bad old dates","deepseek":"deepseek-flash"}),))
        cfg=self.routing.describe()
        self.assertEqual((cfg["primary"],cfg["fallback"],cfg["deepseek"]),("ark","deepseek","deepseek-flash"))
        self.assertNotIn("offpeak",cfg)
        self.assertEqual(period(datetime(2026,12,7,10,tzinfo=BEIJING), self.routing.settings()["holidays"]), "peak")
        self.assertEqual(self.routing.key("ark"),"fixture-ark")

    async def test_staff_rename_reset_sync_and_delete(self):
        accounts=Accounts(self.ledger)
        admin=StaffAdmin(self.ledger,"test-master",{"legacy":{"id":"legacy-id","name":"王测试"}})
        uid=admin.write(None,{"name":"王测试","login":"王测试"})["uid"]
        self.assertEqual(uid,"legacy-id")
        with self.assertRaises(HTTPException):
            admin.write(None,{"name":"王测试","login":"王测试"})
        admin.write(uid,{"login":"新账号","name":"王测试"})
        sheet=AsyncMock()
        sheet.write.side_effect=RuntimeError("internal")
        await admin.sync_one(None,sheet)
        self.assertEqual(admin.listing()["pending"],1)
        with self.ledger.db() as db: db.execute("UPDATE staff_sync SET retry=0")
        sheet.write.side_effect=None
        await admin.sync_one(None,sheet)
        fields=sheet.write.await_args.args[-1]
        self.assertEqual(fields["账号"],"新账号")
        self.assertGreaterEqual(len(fields["登录密码"]),16)
        token=accounts.login("新账号",fields["登录密码"])["access_token"]
        admin.write(uid,{"login":"新账号","name":"改名","password":"replacement-test"})
        self.assertIsNone(accounts.user(token))
        self.assertTrue(accounts.login("新账号","replacement-test"))
        admin.write(uid,None,delete=True)
        self.assertIsNone(accounts.login("新账号","replacement-test"))
        await admin.sync_one(None,sheet)
        self.assertTrue(sheet.write.await_args.args[-1]["delete"])
        self.assertEqual(admin.listing()["users"],[])

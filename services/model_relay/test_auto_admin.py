import asyncio
import json
import sqlite3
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
from .staff_sheet import StaffSheet, SheetError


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

    async def test_unbatched_provider_identity_and_public_alias(self):
        self.routing.save({**DEFAULTS,"keys":{"ark":"ark-fixture","deepseek":"ds-fixture"}})
        staff={"id":"synthetic","name":"fixture"}
        usage={"prompt_tokens":4,"completion_tokens":3}
        message={"choices":[{"message":{"content":"model: invented"},"finish_reason":"stop"}],"usage":usage}
        body={"model":"auto","messages":[{"role":"user","content":"fixture"}]}
        def reply(req):
            if req.url.host=="ark.cn-beijing.volces.com":
                return httpx.Response(429,json={"error":{"code":"busy"}})
            return httpx.Response(200,json={**message,"model":"provider/actual-02"})
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            answer=await forward_auto(body,staff,client,self.ledger,self.routing)
        self.assertEqual(json.loads(answer.body),dict(message,model="auto"))
        with self.ledger.db() as con:
            rows=con.execute("SELECT state,tokens,model,requested_model,reported_model FROM calls ORDER BY rowid")
            self.assertEqual([tuple(r) for r in rows],[
                ("rejected",0,"ark-code-latest",None,None),
                ("done",7,"deepseek-v4-pro","auto","provider/actual-02")])
            self.assertEqual(con.execute("SELECT count(*) FROM auto_batch_attempts").fetchone()[0],0)

    def test_model_summary_shows_reported_counts_without_regrouping_routes(self):
        day="2026-12-26"
        def add(uid,route,name,state="done",when=day):
            rid=self.ledger.begin(uid,"Fixture",route,"auto",when)
            self.ledger.model_identity(rid,"auto",name)
            self.ledger.settle(rid,5,100,state,latency_ms=16,queue_ms=1)
        add("a","route","actual-v2")
        add("b","route","actual-v2")
        add("a","route","actual-v1")
        add("a","other","actual-v1")
        add("a","older","route",when="2026-12-25")
        add("a","route","not-confirmed","interrupted")
        add("a","route","not-used","rejected")
        for name in (None,"","   ","auto","ark-auto","bad\nlabel"):
            add("a","route",name)
        report=self.ledger.summary(day)
        self.assertEqual(report["tokens"],60)
        self.assertEqual(report["estimated_cost"],0.0012)
        self.assertEqual(report["models"],[
            dict(model="route",requests=11,tokens=55,estimated_cost=0.0011,
                 timed=11,latency_ms=16,queue_ms=1,reported=[
                     dict(model="actual-v2",requests=2),dict(model="actual-v1",requests=1)]),
            dict(model="other",requests=1,tokens=5,estimated_cost=0.0001,
                 timed=1,latency_ms=16,queue_ms=1,reported=[dict(model="actual-v1",requests=1)])])

    async def test_unbatched_stream_model_evidence(self):
        self.routing.save({**DEFAULTS,"keys":{"ark":"ark-fixture"}})
        body={"model":"auto","messages":[{"role":"user","content":"fixture"}],"stream":True}
        def reply(req):
            frames=[dict(choices=[{"delta":{"content":"answer"}}],**label) for label in labels]
            frames.append(dict(choices=[],usage=dict(prompt_tokens=3,completion_tokens=1),**usage_label))
            payload="".join("data: "+json.dumps(frame)+"\n\n" for frame in frames)+"data: [DONE]\n\n"
            return httpx.Response(200,text=payload,headers={"Content-Type":"text/event-stream"})
        a,b={"model":"demo-a"},{"model":"demo-b"}
        cases=[([a,a],{},"demo-a"),([{},b],{},"demo-b"),([a,b],{},None),([{}],b,None),
               ([{}],{},None),([{"model":"invalid name"}],{},None)]
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            for i,(labels,usage_label,expected) in enumerate(cases):
                result=await forward_auto(body,{"id":str(i),"name":"fixture"},client,self.ledger,self.routing)
                stream="".join([part async for part in result.body_iterator])
                await result.finish()
                self.assertNotIn('demo-',stream)
                with self.ledger.db() as con:
                    row=con.execute("SELECT state,tokens,reported_model FROM calls WHERE uid=?",(str(i),)).fetchone()
                self.assertEqual(tuple(row),("done",4,expected))

    async def test_identity_write_failure_does_not_retry_or_change_settlement(self):
        self.routing.save({**DEFAULTS,"keys":{"ark":"ark-fixture"}})
        body={"model":"auto","messages":[{"role":"user","content":"fixture"}]}
        def reply(req):
            return httpx.Response(200,json=dict(model="demo",choices=[{"message":{"content":"answer"}}],
                                               usage=dict(prompt_tokens=3,completion_tokens=1)))
        with patch.object(self.ledger,"model_identity",side_effect=sqlite3.OperationalError("busy")) as save, \
                self.assertLogs("services.model_relay.ledger",level="WARNING"):
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                result=await forward_auto(body,{"id":"u","name":"fixture"},client,self.ledger,self.routing)
        self.assertEqual(result.status_code,200)
        save.assert_called_once()
        self.assertEqual(save.call_args.kwargs,{"timeout":0})
        with self.ledger.db() as con:
            self.assertEqual([tuple(r) for r in con.execute("SELECT state,tokens,reported_model FROM calls")],
                             [("done",4,None)])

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

    async def test_staff_reveal_current_value_only(self):
        Accounts(self.ledger)
        admin=StaffAdmin(self.ledger,"test-master",{})
        user={"name":"测试","login":"tester","password":"fixture-password"}
        uid=admin.write(None,user)["uid"]
        sheet=AsyncMock()
        async def denied(status):
            with self.assertRaises(HTTPException) as caught:
                await admin.reveal(None,sheet,uid)
            self.assertEqual(caught.exception.status_code,status)
            self.assertNotIn(user["password"],caught.exception.detail)
        await denied(409)
        sheet.password.assert_not_awaited()
        await admin.sync_one(None,sheet)
        sheet.password.return_value=user["password"]
        result=await admin.reveal(None,sheet,uid)
        self.assertEqual(result,{"login":"tester","password":user["password"]})
        self.assertNotIn(user["password"],json.dumps(admin.listing()))
        sheet.password.return_value="outdated-password"
        await denied(409)
        sheet.password.side_effect=SheetError(user["password"])
        await denied(503)
        async def rotate(*args):
            admin.write(uid,{**user,"password":"replacement-test"})
            await admin.sync_one(None,sheet)
            return user["password"]
        sheet.password.side_effect=rotate
        await denied(409)
        admin.write(uid,{},delete=True)
        await denied(404)

    def test_member_link_does_not_reset_login_password_or_write_model_policy(self):
        accounts=Accounts(self.ledger)
        admin=StaffAdmin(self.ledger,"test-master",{})
        body={"name":"人员","login":"member","password":"test-password"}
        person="a"*64
        with patch("services.model_relay.staff_models.request",return_value={"person":person}) as call:
            uid=admin.write(None,body)["uid"]
            token=accounts.login("member",body["password"])["access_token"]
            before=admin.listing()
            admin.write(uid,{"person_id":person})
            self.assertEqual(admin.listing(),before)
            self.assertIsNotNone(accounts.user(token))
            self.assertEqual(set(call.call_args.kwargs),{"op","account","person"})
            self.assertEqual(call.call_args.kwargs["op"],"bind")
            with self.assertRaises(HTTPException):
                admin.write(uid,{"person_id":False})
            with self.assertRaises(HTTPException):
                admin.write("missing",{"person_id":person})
            self.assertEqual(call.call_count,1)
            call.side_effect=HTTPException(409,"unavailable")
            with self.assertRaises(HTTPException):
                admin.write(uid,None,delete=True,unlink_member=True)
            self.assertIsNotNone(accounts.user(token))
            with self.assertRaises(HTTPException):
                admin.write(None,{**body,"name":"new","login":"other","person_id":person})
            self.assertEqual(len(admin.listing()["users"]),1)
            call.side_effect=None
            call.return_value={"deleted":True}
            admin.write(uid,None,delete=True,unlink_member=True)
            self.assertEqual(admin.listing()["users"],[])

    async def test_staff_reveal_rejects_unmanaged_account(self):
        accounts=Accounts(self.ledger)
        accounts.configure("legacy-fixture","fixture-password",name="Fixture",uid="legacy-fixture-id")
        admin=StaffAdmin(self.ledger,"test-master",{})
        sheet=AsyncMock()
        sheet.password.return_value="fixture-password"
        with self.assertRaises(HTTPException) as caught:
            await admin.reveal(None,sheet,"legacy-fixture-id")
        self.assertEqual(caught.exception.status_code,409)
        sheet.password.assert_not_awaited()
        self.assertEqual(admin.listing()["users"][0]["sync"],"未同步")

    async def test_sheet_checks_identity_and_private_access(self):
        sheet=StaffSheet(None,{})
        fields={"人员 ID":"u","账号":[{"text":"aa"}],"登录密码":[{"text":"part1"},{"text":"part2"}]}
        with patch.object(sheet,"_record",return_value=(None,None,[{"fields":fields}])):
            self.assertEqual(await sheet.password(None,"u","aa"),"part1part2")
            for uid,login in [("other","aa"),("u","other")]:
                with self.assertRaises(SheetError):
                    await sheet.password(None,uid,login)
        with tempfile.TemporaryDirectory() as tmp:
            cfg=Path(tmp)/"sheet.json"
            cfg.write_text(json.dumps(dict(app_token="a",table_id="t",allowed_members=["owner"])))
            sheet=StaffSheet(cfg,dict(FEISHU_APP_ID="id",FEISHU_APP_SECRET="fixture"))
            http=AsyncMock()
            http.post.return_value=httpx.Response(200,json={"tenant_access_token":"fixture"})
            def response(data):
                return httpx.Response(200,request=httpx.Request("GET","https://example.invalid"),
                                      json={"code":0,"data":data})
            for member,sharing in [("other","closed"),("owner","anyone")]:
                http.request.side_effect=[
                    response({"permission_public":{"link_share_entity":sharing,"external_access_entity":"closed"}}),
                    response({"items":[{"member_id":member}]})]
                with self.assertRaises(SheetError):
                    await sheet.password(http,"u","aa")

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

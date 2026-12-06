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
from .auto_call import forward_auto
from .auto_routing import DEFAULTS, HOLIDAYS, Routing, period
from .ledger import BEIJING, Ledger
from .staff_admin import StaffAdmin


class AutoAdminTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(str(Path(tmp.name)/"relay.db"))
        self.routing = Routing(self.ledger,"test-master")

    def test_schedule(self):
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
        locks={}
        staff={"id":"staff01","name":"测试"}
        calls=[]
        def reply(req):
            body=json.loads(req.content)
            calls.append((req.url.host,req.headers["authorization"],body["model"]))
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
                                           staff,client,self.ledger,self.routing,locks)
                    if stream:
                        text="".join([x async for x in out.body_iterator])
                        self.assertIn('"model":"auto"',text)
                        self.assertIn('data: [DONE]',text)
                        await out.finish()
                    else:
                        self.assertEqual(json.loads(out.body)["model"],"auto")
        self.assertEqual(calls,[("api.deepseek.com","Bearer ds-fixture","deepseek-v4-pro"),
                                ("ark.cn-beijing.volces.com","Bearer ark-fixture","ark-code-latest")])
        with self.ledger.db() as c:
            rows=c.execute("SELECT uid,amount,tokens,state FROM calls ORDER BY rowid").fetchall()
        self.assertEqual([tuple(r) for r in rows],[("staff01",5807,1100,"done"),("staff01",0,1100,"done")])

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

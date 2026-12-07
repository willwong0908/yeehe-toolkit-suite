import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import httpx

from .auto_routing import DEFAULTS, Routing
from .ledger import BEIJING, Ledger
from .server import create_app, digest


class SpecialistSwitchRegression(unittest.IsolatedAsyncioTestCase):
    async def test_admin_can_disable_one_purpose_without_current_slot_key(self):
        master, admin = "f"*40, {"Authorization": "Bearer " + "a"*32}
        for stored_key, hour, restored_hour in [("ark",12,10), ("deepseek",10,12)]:
            with self.subTest(stored_key=stored_key), tempfile.TemporaryDirectory() as tmp:
                config = Path(tmp) / "config.json"
                config.write_text(json.dumps({"users":{digest(master,"identity:demo-token"): {"id":"u","name":"Sample"}},
                     "currency":"CNY","unit":"million_tokens","rates":{}}))
                dbfile = str(Path(tmp)/"db")
                env={"RELAY_HMAC_SECRET":master,"RELAY_ADMIN_TOKEN":"a"*32,"RELAY_DB":dbfile,
                     "RELAY_CONFIG":str(config),"FEISHU_APP_ID":"fixture","FEISHU_APP_SECRET":"fixture",
                     "FEISHU_OWNER_OPEN_ID":"ou_test"}
                with patch.dict(os.environ,env), patch("services.model_relay.catalog.datetime") as clock:
                    clock.now.return_value = datetime(2026, 12, 7, hour, tzinfo=BEIJING)
                    app = create_app()
                    Routing(Ledger(dbfile),master).save({**DEFAULTS,"keys":{stored_key:"fake-credential"}})
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://fixture") as client:
                        path = "/admin/models/deepseek"
                        changed = await client.put(path,headers=admin,json={"translation":True,"review":False})
                        self.assertEqual(changed.status_code,200)
                        unavailable = await client.put(path,headers=admin,json={"translation":True,"review":True})
                        self.assertEqual(unavailable.status_code,409)
                        clock.now.return_value = datetime(2026, 12, 7, restored_hour, tzinfo=BEIJING)
                        login = await client.post("/v1/session",headers={"Authorization":"Bearer demo-token"})
                        auth = {"Authorization":"Bearer "+login.json()["access_token"]}
                        for purpose,want in [("translation",True),("review",False)]:
                            models=await client.get("/v1/models",params={"purpose":purpose},headers=auth)
                            self.assertEqual(models.status_code,200)
                            self.assertEqual(any(m["id"]=="deepseek" for m in models.json()["data"]),want)

    async def test_auto_does_not_replay_after_tool_call_delta(self):
        from .auto_call import forward_auto

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "relay.db")
            route = Routing(ledger, "fixture")
            route.save({**DEFAULTS, "keys": {"ark":"fixture-ark","deepseek":"fixture-ds"}})
            calls = []
            tool_delta = {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"fixture-tool",
                              "type":"function","function":{"name":"lookup","arguments":"{}"}}]}}]}
            quota = {"error":{"code":"QuotaExceeded.AgentPlanQuotaExceeded"}}
            def reply(req):
                calls.append(req.url.host)
                self.assertEqual(req.url.host, "ark.cn-beijing.volces.com")
                return httpx.Response(200, headers={"content-type":"text/event-stream"},
                    text="data: "+json.dumps(tool_delta)+"\n\ndata: "+json.dumps(quota)+"\n\n")

            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                stream = await forward_auto({"messages":[{"role":"user","content":"fixture"}],"stream":True},
                                            {"id":"u","name":"fixture"}, client, ledger, route)
                body = "".join([chunk async for chunk in stream.body_iterator])
                await stream.finish()
            self.assertEqual(calls, ["ark.cn-beijing.volces.com"])
            self.assertEqual(body.count("fixture-tool"),1)
            self.assertNotIn("[DONE]",body)
            with ledger.db() as c:
                self.assertEqual([tuple(row) for row in c.execute("SELECT model,state,amount FROM calls")],
                                 [("ark-code-latest","interrupted",0)])

    async def test_named_deepseek_accounts_for_actual_route_once_across_boundary(self):
        master = "f"*40
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"users":{digest(master,"identity:demo-token"): {"id":"u","name":"Sample"}},
                 "currency":"CNY","unit":"million_tokens","rates":{}}))
            dbfile = str(Path(tmp)/"db")
            env={"RELAY_HMAC_SECRET":master,"RELAY_ADMIN_TOKEN":"a"*32,"RELAY_DB":dbfile,
                 "RELAY_CONFIG":str(config),"FEISHU_APP_ID":"fixture","FEISHU_APP_SECRET":"fixture",
                 "FEISHU_OWNER_OPEN_ID":"ou_test"}
            calls=[]
            def reply(req):
                model=json.loads(req.content)["model"]
                calls.append((req.url.host,model))
                return httpx.Response(200,json={"model":model,"choices":[],
                     "usage":{"prompt_tokens":100,"completion_tokens":5,"prompt_cache_hit_tokens":50}})
            with patch.dict(os.environ,env), patch("services.model_relay.catalog.datetime") as clock:
                db=Ledger(dbfile)
                app=create_app()
                Routing(db,master).save({**DEFAULTS,"keys":{"ark":"fixture-ark","deepseek":"fixture-ds"}})
                async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as upstream, httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),base_url="http://fixture") as client:
                    app.state.http=upstream
                    login=await client.post("/v1/session",headers={"Authorization":"Bearer demo-token"})
                    headers={"Authorization":"Bearer "+login.json()["access_token"],"Idempotency-Key":"fictional-first"}
                    body={"model":"deepseek","purpose":"translation","messages":[{"role":"user","content":"fixture"}]}
                    path="/v1/chat/completions"
                    clock.now.return_value=datetime(2026,12,7,11,59,tzinfo=BEIJING)
                    res=await client.post(path,headers=headers,json=body)
                    self.assertEqual((res.status_code,res.json()["model"]),(200,"deepseek"))
                    clock.now.return_value=datetime(2026,12,7,12,0,tzinfo=BEIJING)
                    self.assertEqual((await client.post(path,headers=headers,json=body)).status_code,409)
                    headers["Idempotency-Key"]="fictional-next"
                    res=await client.post(path,headers=headers,json=body)
                    self.assertEqual((res.status_code,res.json()["model"]),(200,"deepseek"))
            self.assertEqual(calls,[("ark.cn-beijing.volces.com","deepseek-v4.1-flash-economy"),
                                    ("api.deepseek.com","deepseek-flash")])
            with db.db() as c:
                self.assertEqual([tuple(row) for row in c.execute("SELECT model,state,amount FROM calls ORDER BY rowid")],
                     [("deepseek-v4.1-flash-economy","done",0),("deepseek-flash","done",71)])

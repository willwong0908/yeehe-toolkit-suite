import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
from .server import create_app,digest
from .ledger import Ledger

class ModelRoutingTest(unittest.IsolatedAsyncioTestCase):
    async def test_neon_is_sent_to_gemini_and_a_terra_response_is_never_delivered_as_neon(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);master="fixture-master-"+"a"*32
            rate={"input":1,"output":2,"cache_read":1,"cache_write":1}
            cfg={"users":{digest(master,"identity:fixture"):{ "id":"u","name":"Fixture"}},
                 "rates":{"gemini-4-neon":rate,"gpt-6.1-terra":rate},"unit":"million_tokens","currency":"CNY"}
            config=root/"config.json";config.write_text(json.dumps(cfg))
            env={"RELAY_CONFIG":str(config),"RELAY_DB":str(root/"calls.db"),"RELAY_HMAC_SECRET":master,
                 "RELAY_ADMIN_TOKEN":"fixture-admin-"+"b"*32,
                 "FEISHU_APP_ID":"fixture","FEISHU_APP_SECRET":"fixture","FEISHU_OWNER_OPEN_ID":"ou_fixture",
                 "RAYIN_GEMINI_KEY":"fixture-gemini-key","RAYIN_GPT_KEY":"fixture-gpt-key"}
            sent=[];reported="gemini-4-neon"
            def upstream(req):
                sent.append((json.loads(req.content),req.headers["authorization"]))
                return httpx.Response(200,json={"model":reported,"choices":[{"finish_reason":"stop","message":{"content":"{\"items\":[]}"}}],
                    "usage":{"prompt_tokens":10,"completion_tokens":4}})
            with patch.dict(os.environ,env):
                app=create_app()
                ledger=Ledger(root/"calls.db")
                ledger.switch("gemini-4-neon",True,True)
                ledger.switch("gpt-6.1-terra",True,True)
                async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as http, httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),base_url="http://fixture") as client:
                    app.state.http=http
                    session=await client.post("/v1/session",headers={"Authorization":"Bearer fixture"})
                    auth={"Authorization":"Bearer "+session.json()["access_token"]}
                    body={"model":"gemini-4-neon","purpose":"translation","messages":[{"role":"user","content":"fixture"}]}
                    good=await client.post("/v1/chat/completions",json=body,headers=auth)
                    self.assertEqual(good.status_code,200,good.text)
                    self.assertEqual(sent[-1][0]["model"],"gemini-4-neon")
                    self.assertEqual(sent[-1][1],"Bearer fixture-gemini-key")
                    reported="gpt-6.1-terra"
                    bad=await client.post("/v1/chat/completions",json=body,headers=auth)
                    self.assertEqual(bad.status_code,502,bad.text)
                    self.assertEqual(bad.headers["x-yeehe-model-mismatch"],"1")
                    self.assertEqual(len(sent),2)
            with Ledger(root/"calls.db").db() as c:
                row=c.execute("SELECT requested_model,reported_model,state,tokens FROM calls ORDER BY rowid DESC LIMIT 1").fetchone()
                self.assertEqual(tuple(row),("gemini-4-neon","gpt-6.1-terra","done",14))

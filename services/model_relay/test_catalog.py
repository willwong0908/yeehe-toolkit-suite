import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException

from .auto_routing import SPECIALIST_MODELS, DEFAULTS, Routing
from .catalog import ARK_SOURCE, Catalog
from .ledger import Ledger, price, today


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_publish_restart_and_base_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Ledger(Path(tmp)/"relay.db")
            registry=Catalog(db,{}, {})
            addresses=[]
            def upstream(req):
                addresses.append((str(req.url),req.headers["authorization"]))
                return httpx.Response(200,json={"data":[{"id":"vendor/test","context_length":100000,
                    "top_provider":{"max_completion_tokens":16000}}]})
            async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
                draft=await registry.discover({"base":"https://test.example","key":"fixture-key"},client)
                self.assertNotIn("fixture-key",json.dumps(draft))
                self.assertEqual(addresses,[("https://test.example/v1/models","Bearer fixture-key")])
                pick={"id":"vendor/test","translation":True,"review":False}
                with self.assertRaises(HTTPException):
                    registry.publish({"ticket":draft["ticket"],"models":[pick]})
                self.assertEqual(registry.models(),[])
                pick.update(input=1,output=2)
                saved=registry.publish({"ticket":draft["ticket"],"models":[pick]})
                reopened=Catalog(db,{}, {})
                route=reopened.get("vendor/test")
                self.assertTrue(route["translation"])
                self.assertFalse(route["review"])
                self.assertEqual(route["key"],"fixture-key")
                self.assertEqual(route["output_limit"],16000)
                self.assertNotIn("fixture-key",json.dumps(reopened.sources()))
                with self.assertRaises(HTTPException):
                    await reopened.discover({"base":"https://another.example","source":saved["source"]},client)
                self.assertEqual(len(addresses),1)
                config=await reopened.discover({"source":saved["source"],"base":route["base"]},client)
                self.assertTrue(config["models"][0]["priced"])
                self.assertTrue(config["models"][0]["translation"])

    async def test_plan_models_use_server_key_and_keep_per_purpose_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Ledger(Path(tmp)/"relay.db")
            routing=Routing(db,"fixture")
            catalog=Catalog(db,{}, {},routing=routing)
            model=SPECIALIST_MODELS[0]
            routing.save({**DEFAULTS,"keys":{"ark":"initial-fixture"}})
            self.assertEqual({m["id"] for m in catalog.models() if m["review"] and m["translation"]},set(SPECIALIST_MODELS))
            self.assertEqual(catalog.get(model)["rate"]["output"],0)
            with db.db() as c:
                c.execute("UPDATE switches SET review=0 WHERE model=?",(model,))
            routing.save({**DEFAULTS,"keys":{"ark":"rotated-fixture"}})
            reopened=Catalog(db,{}, {},routing=routing)
            self.assertEqual(reopened.get(model)["key"],"rotated-fixture")
            self.assertFalse(reopened.get(model)["review"])
            self.assertTrue(reopened.get(model)["translation"])
            self.assertNotIn("fixture",json.dumps(reopened.models()))
            self.assertEqual(reopened.sources(),[])
            with self.assertRaises(HTTPException):
                await reopened.discover({"source":ARK_SOURCE,"base":"https://other.example"},None)

    def test_deepseek_alias_uses_separate_upstreams_and_cache_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp)/"relay.db")
            routing = Routing(db, "fixture")
            routing.save({**DEFAULTS, "keys":{"ark":"ark-fixture", "deepseek":"native-fixture"}})
            catalog = Catalog(db, {}, {}, routing=routing)
            usage = {"prompt_tokens":100, "completion_tokens":5, "prompt_cache_hit_tokens":50}
            for clock, upstream, key, cost in (
                ("10:00", "deepseek-v4.1-flash-economy", "ark-fixture", 0),
                ("12:00", "deepseek-flash", "native-fixture", 71),
            ):
                with self.subTest(clock=clock), patch(__package__+".catalog.datetime") as mock_time:
                    mock_time.now.return_value = datetime.fromisoformat("2026-12-07T"+clock+":00+08:00")
                    route = catalog.get("deepseek")
                    self.assertEqual((route["id"],route["upstream_model"],route["key"]), ("deepseek",upstream,key))
                    self.assertEqual(price(usage,route["rate"]), (105,cost))
                    self.assertEqual(catalog.get("kimi-k3.1-pro")["key"], "ark-fixture")

    def test_historical_rows_do_not_dilute_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Ledger(Path(tmp)/"history.db")
            for ms in (None,100,300):
                rid=db.begin("u","User","model","translation",today())
                db.settle(rid,50,100,latency_ms=ms,queue_ms=0 if ms is not None else None)
            row=db.summary(today())["models"][0]
            self.assertEqual((row["requests"],row["tokens"],row["timed"],row["latency_ms"]),(3,150,2,200))

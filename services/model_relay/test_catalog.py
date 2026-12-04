import json
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi import HTTPException

from .catalog import Catalog
from .ledger import Ledger,today


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_publish_restart_and_base_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Ledger(Path(tmp)/"relay.db")
            registry=Catalog(db,{}, {})
            addresses=[]
            def upstream(req):
                addresses.append((str(req.url),req.headers["authorization"]))
                return httpx.Response(200,json={"data":[{"id":"vendor/test"}]})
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
                self.assertNotIn("fixture-key",json.dumps(reopened.sources()))
                with self.assertRaises(HTTPException):
                    await reopened.discover({"base":"https://another.example","source":saved["source"]},client)
                self.assertEqual(len(addresses),1)
                config=await reopened.discover({"source":saved["source"],"base":route["base"]},client)
                self.assertTrue(config["models"][0]["priced"])
                self.assertTrue(config["models"][0]["translation"])

    def test_historical_rows_do_not_dilute_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Ledger(Path(tmp)/"history.db")
            for ms in (None,100,300):
                rid=db.begin("u","User","model","translation",today())
                db.settle(rid,50,100,latency_ms=ms,queue_ms=0 if ms is not None else None)
            row=db.summary(today())["models"][0]
            self.assertEqual((row["requests"],row["tokens"],row["timed"],row["latency_ms"]),(3,150,2,200))

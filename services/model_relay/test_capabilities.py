import unittest
from .capabilities import VERIFIED, capacity, declared, fit_output, auto_capacity
from .server import specialist_payload

class CapabilityTests(unittest.TestCase):
    def test_verified_models_and_endpoint_constraints(self):
        ray="https://api-slb.rayinai.com/v1"
        expected={"gpt-6.1-terra":128000,"gpt-6.2-sol":128000,"claude-sonnet-5-5":128000,
                  "gemini-3.8-flash":65536,"gemini-4-hydrogen":65536,"gemini-4-neon":65536}
        for model, limit in expected.items():
            with self.subTest(model=model):
                result=specialist_payload({"model":model,"messages":[]},{"base":ray})
                self.assertEqual(result.get("max_tokens",result.get("max_completion_tokens")),limit)
        self.assertEqual(capacity(ray,"gpt-6.1-terra",advertised={"context_window":32000})["context_window"],32000)
        self.assertEqual(capacity("https://other.example","gpt-6.1-terra"),{})
        self.assertEqual(declared({"context_length":100000,"top_provider":{"max_completion_tokens":15000}}),
                         {"context_window":100000,"max_output_tokens":15000})

    def test_shared_window_preserves_input_and_explicit_caps(self):
        caps={"context_window":10000,"max_output_tokens":10000}
        body={"model":"large","messages":[{"role":"user","content":"text"*1000}]}
        fitted=fit_output(body,caps)
        self.assertLess(fitted["max_tokens"],6000)
        self.assertGreater(fitted["max_tokens"],4000)
        self.assertEqual(fit_output({**body,"max_tokens":512},caps)["max_tokens"],512)
        with self.assertRaises(ValueError):
            fit_output({**body,"max_tokens":20000},caps)
        self.assertNotIn("max_tokens",fit_output(body,{}))
        # An image's base64 length is not its multimodal token count.
        image={"messages":[{"content":[{"type":"image_url","image_url":{"url":"data:image/png;base64,"+"A"*1000000}}]}]}
        self.assertGreater(fit_output(image,caps)["max_tokens"],9000)

    def test_auto_uses_primary_model_and_unknown_context_is_a_reference(self):
        class Routes:
            def key(self,provider):return "fixture"
            def settings(self):return {"ark":"ark-code-latest","deepseek":"deepseek-v4-pro"}
        self.assertEqual(auto_capacity(Routes())["max_output_tokens"],262144)
        self.assertTrue(auto_capacity(Routes())["pass_through"])
        self.assertNotIn("context_window",auto_capacity(Routes()))
        class Mini(Routes):
            def settings(self):return {"ark":"doubao-seed-2.0-mini","deepseek":"deepseek-v4-pro"}
        self.assertEqual(auto_capacity(Mini())["context_window"],262144)
        ark="https://ark.cn-beijing.volces.com/api/plan/v3"
        pinned={ark:{"ark-code-latest":{"alias_of":"doubao-seed-evolving"}}}
        self.assertEqual(auto_capacity(Routes(),pinned)["context_window"],1048576)
        self.assertEqual(auto_capacity(Routes(),pinned)["max_output_tokens"],262144)

    def test_all_ceilings_are_endpoint_specific_and_have_verification_sources(self):
        for base, models in VERIFIED.items():
            for model, info in models.items():
                self.assertTrue(info["source"].startswith("https://"))
                self.assertEqual(info["verified_at"],"2026-12-10")
                if "context_window" in info:
                    self.assertGreaterEqual(info["context_window"],info["max_output_tokens"])

    def test_auto_clamps_a_cached_larger_descriptor_before_switching_upstream(self):
        import asyncio, json, tempfile
        from pathlib import Path
        import httpx
        from .auto_call import forward_auto
        from .auto_routing import Routing, DEFAULTS
        from .ledger import Ledger
        async def run():
            with tempfile.TemporaryDirectory() as folder:
                ledger=Ledger(Path(folder)/"calls.db")
                routing=Routing(ledger,"fixture")
                routing.save({**DEFAULTS,"keys":{"ark":"fixture-key"}})
                seen=[]
                def reply(request):
                    seen.append(json.loads(request.content)["max_tokens"])
                    return httpx.Response(200,json={"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":1}})
                async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                    response=await forward_auto({"model":"auto","messages":[{"role":"user","content":"fixture"}],
                        "max_tokens":393216},{"id":"u","name":"Fixture"},client,ledger,routing)
                    self.assertEqual(response.status_code,200)
                    response=await forward_auto({"model":"auto","messages":[{"role":"user","content":"fixture"}],
                        "max_tokens":8192,"_yeehe_output_policy":"upstream"},{"id":"u","name":"Fixture"},client,ledger,routing)
                    self.assertEqual(response.status_code,200)
                    response=await forward_auto({"model":"auto","messages":[{"role":"user","content":"fixture"}],
                        "max_tokens":512},{"id":"u","name":"Fixture"},client,ledger,routing)
                    self.assertEqual(response.status_code,200)
                self.assertEqual(seen,[262144,262144,512])
        asyncio.run(run())

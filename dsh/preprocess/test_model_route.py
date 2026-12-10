import asyncio
import json

import httpx
import pytest

from term_extractor_app.dsh_provider import DshProviderSettings, request_completion


@pytest.mark.parametrize("protocol,path,key_header", [
    ("openai-completions","/tenant/v1/chat/completions","authorization"),
    ("anthropic-messages","/tenant/v1/messages","x-api-key"),
])
def test_detached_worker_uses_the_selected_protocol_and_endpoint(protocol,path,key_header):
    settings=DshProviderSettings.from_identity(dict(key="test-only",model="selected",provider="fixture",
                                                   baseURL="https://fixture.invalid/tenant/v1",protocol=protocol,maxTokens=128000))
    def handle(request):
        assert request.url.path==path
        assert request.headers[key_header] == ("Bearer test-only" if key_header=="authorization" else "test-only")
        data=json.loads(request.content)
        assert data["model"]=="selected"
        if protocol=="anthropic-messages":
            assert data["system"]=="只答 JSON" and data["messages"]==[{"role":"user","content":"测试"}]
            return httpx.Response(200,json={"content":[{"type":"text","text":"{}"}],"stop_reason":"end_turn",
                "usage":{"input_tokens":2,"cache_read_input_tokens":5,"output_tokens":4}})
        assert data["response_format"]=={"type":"json_object"}
        return httpx.Response(200,json={"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await request_completion(client,settings,[{"role":"system","content":"只答 JSON"},
                                            {"role":"user","content":"测试"}],json_output=True)
    result=asyncio.run(run())
    assert result["choices"][0]=={"message":{"content":"{}"},"finish_reason":"stop"}
    if protocol=="anthropic-messages":
        assert result["usage"]["total_tokens"]==11


def test_only_the_legacy_official_contract_gets_the_historical_default():
    old=DshProviderSettings.from_identity({"key":"old-fake","model":"old-model"})
    assert (old.base_url,old.protocol)==("https://api.deepseek.com","openai-completions")
    with pytest.raises(ValueError):
        DshProviderSettings.from_identity({"key":"custom-fake","provider":"custom","model":"custom-model","protocol":"openai-completions"})


@pytest.mark.parametrize("protocol, field, budget, expected", [
    ("anthropic-messages", None, 24576, {"max_tokens":24576}),
    ("anthropic-messages", None, 128000, {"max_tokens":128000}),
    ("openai-completions", "max_tokens", 2048, {"max_tokens":2048}),
    ("openai-completions", None, 16384, {"max_completion_tokens":16384}),
    ("openai-completions", None, None, {}),
])
def test_detached_worker_respects_the_model_budget(protocol, field, budget, expected):
    settings = DshProviderSettings.from_identity(dict(key="fixture", model="fixture", protocol=protocol,
        baseURL="https://fixture.invalid/v1", maxTokens=budget, maxTokensField=field))
    def handle(request):
        body = json.loads(request.content)
        assert {k: v for k, v in body.items() if k in ("max_tokens", "max_completion_tokens")} == expected
        if protocol == "anthropic-messages":
            return httpx.Response(200, json={"content":[{"type":"text","text":"{}"}], "stop_reason":"end_turn"})
        return httpx.Response(200, json={"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            await request_completion(client, settings, [{"role":"user","content":"fixture"}])
    asyncio.run(run())


def test_legacy_completions_rejected_options_keep_budget_on_retry():
    settings = DshProviderSettings.from_identity(dict(key="fixture", model="fixture", protocol="openai-completions",
        baseURL="https://fixture.invalid/v1", maxTokens=14336))
    calls = []
    def handle(request):
        body = json.loads(request.content)
        calls.append(body)
        if "max_completion_tokens" in body:
            return httpx.Response(400, json={"error":{"message":"unsupported parameter max_completion_tokens"}})
        if "response_format" in body:
            return httpx.Response(422, json={"error":{"message":"unknown field response_format"}})
        return httpx.Response(200, json={"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            await request_completion(client, settings, [{"role":"user","content":"fixture"}], json_output=True)
    asyncio.run(run())
    assert len(calls) == 3
    assert [body.get("max_tokens", body.get("max_completion_tokens")) for body in calls] == [14336]*3


def test_messages_without_a_verified_budget_never_sends_an_arbitrary_default():
    settings=DshProviderSettings.from_identity(dict(key="fixture",model="unknown",
        protocol="anthropic-messages",baseURL="https://fixture.invalid"))
    async def run():
        async with httpx.AsyncClient() as client:
            with pytest.raises(ValueError, match="尚未提供最大输出额度"):
                await request_completion(client,settings,[{"role":"user","content":"fixture"}])
    asyncio.run(run())

def test_auto_default_budget_is_resolved_by_the_gateway():
    settings=DshProviderSettings.from_identity(dict(key="fixture",model="auto",provider="yeehe-auto",
        protocol="openai-completions",baseURL="https://fixture.invalid/v1",outputPolicy="upstream"))
    def handle(request):
        body=json.loads(request.content)
        assert "max_tokens" not in body and "max_completion_tokens" not in body
        assert body["_yeehe_output_policy"]=="upstream"
        return httpx.Response(200,json={"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            await request_completion(client,settings,[{"role":"user","content":"fixture"}])
    asyncio.run(run())

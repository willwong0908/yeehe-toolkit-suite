"""Forward one Auto call, preserving OpenAI tool events and accounting for its actual route."""
import asyncio
import json
import time
from datetime import datetime

import httpx
from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .auto_routing import PROVIDERS, RATES, period
from .ledger import BEIJING, price


class AutoResponse(Response):
    """Monitor the desktop connection through both upstream headers and the response body."""
    def __init__(self, forward):
        super().__init__()
        self.forward = forward

    async def __call__(self, scope, receive, send):
        stopped = asyncio.Event()

        async def watch():
            while (await receive())["type"] != "http.disconnect":
                pass
            stopped.set()

        async def deliver(message):
            try:
                await send(message)
            except OSError:
                stopped.set()
                raise

        async def run():
            response = await self.forward(stopped)
            if isinstance(response, AutoStream):
                try:
                    await response.stream_response(deliver)
                finally:
                    await response.finish()
            else:
                await response(scope, receive, deliver)

        worker = asyncio.create_task(run())
        watcher = asyncio.create_task(watch())
        try:
            done, _ = await asyncio.wait((worker, watcher), return_when=asyncio.FIRST_COMPLETED)
            if worker in done:
                try:
                    await worker
                except OSError:
                    if not stopped.is_set():
                        raise
            else:
                await watcher
        finally:
            for task in (worker, watcher):
                if not task.done():
                    task.cancel()
            await asyncio.gather(worker, watcher, return_exceptions=True)


class AutoStream(StreamingResponse):
    def __init__(self, chunks, finish):
        super().__init__(chunks, media_type="text/event-stream",
                         headers={"Cache-Control":"no-store","X-Accel-Buffering":"no"})
        self.finish = finish


async def forward_auto(body, account, client, ledger, routing, stopped=None):
    upstream = None
    handed_to_stream = False
    rid = None
    usage = None
    finished = False
    provider = None
    upstream_id = None

    def receipt(data):
        nonlocal usage, upstream_id
        if not isinstance(data, dict):
            raise ValueError("无效的模型响应")
        if data.get("usage"):
            usage = data["usage"]
        if upstream_id is None and isinstance(data.get("id"), str):
            upstream_id = data["id"][:160]
        if "model" in data:
            data["model"] = "auto"
        return data

    async def finish():
        try:
            if upstream is not None:
                await upstream.aclose()
        finally:
            try:
                if rid and not finished and not usage and stopped is not None and stopped.is_set():
                    # DeepSeek gives usage only in the final chunk. A stop must close
                    # upstream immediately; retain budget exposure separately until reconciled.
                    hold = 0
                    if provider == "deepseek":
                        limit = body.get("max_tokens")
                        ceiling = min(limit, 393216) if type(limit) is int and limit > 0 else 393216
                        _, hold = price({"prompt_tokens":1_048_576 - ceiling, "completion_tokens":ceiling}, rates)
                    ledger.cancel_without_receipt(rid, hold, upstream_id)
                elif rid and (usage or provider == "ark"):
                    amount = tokens = 0
                    if usage:
                        normalized = dict(usage)
                        if "prompt_cache_hit_tokens" in usage:
                            normalized["prompt_tokens_details"] = {"cached_tokens": usage["prompt_cache_hit_tokens"]}
                        tokens, amount = price(normalized, rates)
                    ledger.settle(rid, tokens, amount, "done" if finished else "interrupted",
                                  latency_ms=round((time.monotonic()-started)*1000) if finished else None,
                                  queue_ms=0)
                elif rid:
                    ledger.await_receipt(rid)
            except (KeyError, TypeError, ValueError):
                if rid:
                    ledger.await_receipt(rid)
                raise

    try:
        now = datetime.now(BEIJING)
        settings = routing.settings()
        slot = period(now, settings["holidays"])
        provider = settings[slot]
        label, base, _, _ = PROVIDERS[provider]
        model = settings[provider]
        key = routing.key(provider)
        if not key:
            raise HTTPException(503, f"公司 Auto 当前时段的{label}共享 Key 尚未配置")
        read, normal, output = RATES[model] if provider == "deepseek" else (0, 0, 0)
        mult = 2 if slot == "peak" else 1
        rates = {"input":normal*mult, "output":output*mult, "cache_read":read*mult,"cache_write":normal*mult}
        body = {**body, "model":model}
        if provider == "deepseek":
            if "max_completion_tokens" in body:
                body.setdefault("max_tokens",body.pop("max_completion_tokens"))
            # An Ark turn or a native tool adapter may lack DeepSeek reasoning history.
            # Preserve tool IDs and messages when crossing a tariff boundary.
            if body.get("tools") and any(isinstance(m,dict) and m.get("role")=="assistant"
                    and not isinstance(m.get("reasoning_content"),str) for m in body["messages"]):
                body["thinking"] = {"type":"disabled"}
        if body.get("stream"):
            options = body.get("stream_options") or {}
            if not isinstance(options,dict):
                raise HTTPException(400,"无效的流式参数")
            body["stream_options"] = {**options, "include_usage":True}
        try:
            rid = ledger.begin(account["id"],account["name"],model,"auto",now.date().isoformat())
        except OverflowError as exc:
            raise HTTPException(429,str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503,str(exc)) from exc
        request = client.build_request("POST",base+"/chat/completions",json=body,
                      headers={"Authorization":"Bearer "+key, "Accept-Encoding":"identity"})
        started = time.monotonic()
        upstream = await client.send(request,stream=True,follow_redirects=False)
        if not upstream.is_success:
            code = upstream.status_code
            if code in (400,401,403,404,422,429) or 300 <= code < 400:
                ledger.settle(rid,0,0,"rejected")
            raise HTTPException(code if code in (400,422,429) else 502, f"Auto 上游请求失败（HTTP {code}）")
        mime = upstream.headers.get("content-type","").partition(";")[0].strip().lower()
        if not body.get("stream"):
            if mime != "application/json":
                raise HTTPException(502,"Auto 上游响应格式异常")
            data = receipt(json.loads(await upstream.aread()))
            finished = True
            return JSONResponse(data,headers={"Cache-Control":"no-store"})
        if mime != "text/event-stream":
            raise HTTPException(502,"Auto 上游流式响应格式异常")

        async def events():
            nonlocal finished
            async for line in upstream.aiter_lines():
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        finished = True
                    elif payload:
                        line = "data: "+json.dumps(receipt(json.loads(payload)),ensure_ascii=False,separators=(",",":"))
                yield line+"\n"

        response = AutoStream(events(), finish)
        handed_to_stream = True
        return response
    except httpx.RequestError as exc:
        raise HTTPException(502,"Auto 上游连接中断") from exc
    finally:
        if not handed_to_stream:
            await finish()

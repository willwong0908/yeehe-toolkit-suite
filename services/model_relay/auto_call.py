"""Forward one Auto call, preserving OpenAI tool events and accounting for its actual route."""
import asyncio
import json
import time
from datetime import datetime

import httpx
from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .auto_routing import PLAN_RATE, PROVIDERS, native_rate, period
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


class ProviderUnavailable(HTTPException):
    """The primary could not serve this request before delivering output."""


def unavailable(status, error):
    code = error.get("code") if isinstance(error, dict) else None
    return status in (401, 402, 429, 502, 503, 504) or code in (
        "AccountOverdueError", "OperationDenied.ServiceOverdue", "QuotaExceeded",
        "QuotaExceeded.AgentPlanQuotaExceeded", "SetLimitExceeded", "NoAvailableService",
        "ServerOverloaded", "ModelLoading", "ServiceConnectionRefused", "InternalServiceError",
    )


async def forward_auto(body, account, client, ledger, routing, stopped=None):
    settings = routing.settings()
    try:
        return await forward_provider("ark", settings, body, account, client, ledger, routing, stopped)
    except ProviderUnavailable:
        if stopped is not None and stopped.is_set():
            raise asyncio.CancelledError()
        if not routing.key("deepseek"):
            raise
        # DeepSeek Pro cannot interpret images. Do not silently answer without
        # the attachment or select a different paid model than configured.
        if settings["deepseek"] != "deepseek-flash" and any(
            isinstance(message, dict) and isinstance(message.get("content"), list)
            and any(isinstance(part, dict) and part.get("type") == "image_url"
                    for part in message["content"])
            for message in body["messages"]
        ):
            raise HTTPException(503, "Auto 暂无法处理图片：方舟不可用，当前备用模型不支持图片。请稍后重试。")
    return await forward_provider("deepseek", settings, body, account, client, ledger, routing, stopped)


async def forward_provider(provider, settings, body, account, client, ledger, routing, stopped):
    upstream = None
    handed_to_stream = False
    rid = None
    usage = None
    finished = False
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
                        tokens, amount = price(usage, rates)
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
        label, base, _, _ = PROVIDERS[provider]
        model = settings[provider]
        key = routing.key(provider)
        if not key:
            raise ProviderUnavailable(503, f"{label}共享 Key 尚未配置")
        rates = native_rate(model, period(now, settings["holidays"])) if provider == "deepseek" else PLAN_RATE
        body = {**body, "model":model}
        if provider == "deepseek":
            if "max_completion_tokens" in body:
                body.setdefault("max_tokens",body.pop("max_completion_tokens"))
            # An Ark turn or a native tool adapter may lack DeepSeek reasoning history.
            # Preserve tool IDs and messages when falling back to DeepSeek.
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
        try:
            upstream = await client.send(request,stream=True,follow_redirects=False)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            ledger.settle(rid,0,0,"rejected")
            rid = None
            raise ProviderUnavailable(502, f"{label}连接失败") from exc

        def upstream_error(status, error):
            nonlocal rid
            retryable = unavailable(status, error)
            if status in (400,401,402,403,404,422,429) or 300 <= status < 400 or provider == "ark":
                ledger.settle(rid,0,0,"rejected")
                rid = None
            exc = ProviderUnavailable if retryable else HTTPException
            raise exc(status if status in (400,422,429) else 502, f"{label}请求失败（HTTP {status}）")

        if not upstream.is_success:
            error = None
            # Some Ark account errors (e.g. overdue) share HTTP 403 with content rejection.
            if upstream.status_code in (400,403,500):
                try:
                    doc = json.loads(await upstream.aread())
                    error = doc.get("error") if isinstance(doc,dict) else None
                except ValueError:
                    pass
            upstream_error(upstream.status_code, error)
        mime = upstream.headers.get("content-type","").partition(";")[0].strip().lower()
        if not body.get("stream"):
            if mime != "application/json":
                raise HTTPException(502,"Auto 上游响应格式异常")
            doc = json.loads(await upstream.aread())
            if isinstance(doc,dict) and doc.get("error"):
                upstream_error(400, doc["error"])
            data = receipt(doc)
            finished = True
            return JSONResponse(data,headers={"Cache-Control":"no-store"})
        if mime == "application/json":
            doc = json.loads(await upstream.aread())
            if isinstance(doc,dict) and doc.get("error"):
                upstream_error(400, doc["error"])
        if mime != "text/event-stream":
            raise HTTPException(502,"Auto 上游流式响应格式异常")

        async def events():
            nonlocal finished
            emitted = False
            async for line in upstream.aiter_lines():
                if line.startswith("data:") and (payload := line[5:].strip()):
                    if payload == "[DONE]":
                        finished = True
                    else:
                        doc = json.loads(payload)
                        if isinstance(doc,dict) and doc.get("error"):
                            if not emitted:
                                upstream_error(400, doc["error"])
                            yield 'data: {"error":{"message":"Auto 上游流中断"}}\n\n'
                            return
                        line = "data: "+json.dumps(receipt(doc),ensure_ascii=False,separators=(",",":"))
                    emitted = True
                if emitted:
                    yield line+"\n"

        # Inspect the first model event before committing response headers.
        # Tool calls and text already sent must never replay against a second provider.
        chunks = events()
        first = await anext(chunks, None)
        if first is None:
            raise HTTPException(502, "Auto 上游未返回流式数据")

        async def with_first():
            yield first
            async for line in chunks:
                yield line

        response = AutoStream(with_first(), finish)
        handed_to_stream = True
        return response
    except httpx.RequestError as exc:
        raise HTTPException(502,"Auto 上游连接中断") from exc
    finally:
        if not handed_to_stream:
            await finish()

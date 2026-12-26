"""Authenticated, streaming OpenAI-compatible transport for the desktop Auto route."""
import asyncio
import re
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from .accounts import Accounts
from .capabilities import auto_capacity

from .auto_call import AutoResponse, forward_auto
from .ledger import try_auto_trace


# Only internal opaque IDs, an enum and a positive package number can enter
# the support ledger. Neither request headers nor provider error text are logged.
_TRACE_ID = r"(?:[0-9a-f]{24,32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
_TRACE = re.compile(rf"(translation|review)/({_TRACE_ID})/([1-9][0-9]{{0,8}})/({_TRACE_ID})/({_TRACE_ID})")


def install_company_routes(app, ledger, bearer, routing, capacities=None):
    accounts = Accounts(ledger)
    password_slots = asyncio.Semaphore(3)

    def staff(request):
        account = accounts.user(bearer(request))
        if not account:
            raise HTTPException(401, "公司会话已失效，请重新登录")
        return account

    @app.post("/v1/account/login")
    async def login(request: Request):
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "登录请求格式无效")
        if (not isinstance(body, dict) or not isinstance(body.get("username"), str)
                or not 1 <= len(body["username"]) <= 100 or not isinstance(body.get("password"), str)
                or not 1 <= len(body["password"]) <= 256):
            raise HTTPException(400, "请输入公司账号和密码")
        if password_slots.locked():
            raise HTTPException(429, "登录请求繁忙，请稍后重试")
        async with password_slots:
            session = await asyncio.to_thread(accounts.login, body["username"], body["password"])
        if not session:
            raise HTTPException(401, "账号或密码错误，或账号暂不可用")
        return JSONResponse(session, headers={"Cache-Control": "no-store"})

    @app.get("/v1/account/me")
    async def me(request: Request):
        return JSONResponse(staff(request), headers={"Cache-Control": "no-store"})

    @app.post("/v1/batch-failure")
    async def batch_failure(request: Request):
        account = staff(request)
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "批次回执格式无效")
        reasons = ("missing_items", "invalid_json", "incomplete", "output_limit",
                   "request_failed", "timeout", "cancelled")
        if not isinstance(data, dict) or data.get("reason") not in reasons or not isinstance(data.get("requestId"), str) or not re.fullmatch(_TRACE_ID, data["requestId"]):
            raise HTTPException(400, "批次回执无效")
        def record():
            with ledger.db(timeout=0) as c:
                return c.execute("""UPDATE auto_batch_attempts SET client_outcome=? WHERE id=(
                    SELECT a.id FROM auto_batch_attempts a JOIN calls c ON c.id=a.call_id
                    WHERE a.request_id=? AND c.uid=? ORDER BY a.started_at DESC LIMIT 1)""",
                    (data["reason"],data["requestId"],account["id"])).rowcount
        found = try_auto_trace("receipt", record)
        if found is None:
            raise HTTPException(503, "批次回执暂不可用")
        if not found:
            raise HTTPException(404, "没有关联的批次")
        return {"recorded":True}

    @app.get("/agent/v1/models")
    async def models(request: Request):
        staff(request)
        limits = auto_capacity(routing, capacities)
        return JSONResponse({"object":"list","data":[{"id":"auto","object":"model",**limits}]},
                            headers={"Cache-Control":"no-store"})

    @app.post("/agent/v1/chat/completions")
    async def auto(request: Request):
        account = staff(request)
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "模型请求格式无效")
        if (not isinstance(body, dict) or body.get("model") != "auto"
                or not isinstance(body.get("messages"), list) or not body["messages"]):
            raise HTTPException(400, "Auto 模型或消息格式无效")
        raw_trace = request.headers.get("x-yeehe-batch")
        trace = None
        if raw_trace is not None:
            match = _TRACE.fullmatch(raw_trace)
            if not match:
                raise HTTPException(400, "批次追踪标识无效")
            trace = match.groups()
        def reauthorize():
            # A request body or the first provider can outlive the session.
            if staff(request)["id"] != account["id"]:
                raise HTTPException(401, "公司会话已失效，请重新登录")

        return AutoResponse(lambda stopped: forward_auto(
            body, account, app.state.http, ledger, routing, stopped, trace, reauthorize=reauthorize))

    return accounts

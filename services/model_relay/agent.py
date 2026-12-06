"""Authenticated, streaming OpenAI-compatible transport for the desktop Auto route."""
import asyncio
import os
from pathlib import Path

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from .accounts import Accounts

ARK_CHAT = "https://ark.cn-beijing.volces.com/api/plan/v3/chat/completions"
AUTO_MODEL = "ark-code-latest"


def install_company_routes(app, ledger, bearer):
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

    @app.post("/agent/v1/chat/completions")
    async def auto(request: Request):
        staff(request)
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "模型请求格式无效")
        if (not isinstance(body, dict) or body.get("model") != "auto"
                or not isinstance(body.get("messages"), list) or not body["messages"]):
            raise HTTPException(400, "Auto 模型或消息格式无效")
        key = os.environ.get("YEEHE_ARK_TEAM_KEY", "").strip()
        key_file = os.environ.get("YEEHE_ARK_TEAM_KEY_FILE")
        if key_file:
            try:
                key = Path(key_file).read_text(encoding="utf-8").strip()
            except OSError:
                key = ""
        if not key:
            raise HTTPException(503, "公司 Auto 的共享套餐密钥尚未配置")
        body["model"] = AUTO_MODEL
        client = app.state.http
        call = client.build_request("POST", ARK_CHAT, json=body,
            headers={"Authorization": "Bearer "+key, "Accept-Encoding": "identity"})
        try:
            upstream = await client.send(call, stream=True, follow_redirects=False)
        except httpx.RequestError:
            raise HTTPException(502, "无法连接方舟")
        if not upstream.is_success:
            await upstream.aclose()
            # Authentication errors here belong to the server credential, not the employee.
            status = 502 if upstream.status_code in (401, 403) or upstream.status_code >= 500 else upstream.status_code
            if 300 <= status < 400:
                status = 502
            raise HTTPException(status, f"方舟请求失败（HTTP {upstream.status_code}）")
        mime = upstream.headers.get("content-type", "").split(";")[0].strip().lower()
        expected = "text/event-stream" if body.get("stream") else "application/json"
        if mime != expected:
            await upstream.aclose()
            raise HTTPException(502, "方舟返回了意外的响应格式")
        async def chunks():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()
        return StreamingResponse(chunks(), media_type=mime,
            headers={"Cache-Control":"no-store", "X-Accel-Buffering":"no"},
            background=BackgroundTask(upstream.aclose))

    return accounts

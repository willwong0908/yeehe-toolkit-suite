"""Authenticated, streaming OpenAI-compatible transport for the desktop Auto route."""
import asyncio
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from .accounts import Accounts

from .auto_call import AutoResponse, forward_auto


def install_company_routes(app, ledger, bearer, routing):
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
        account = staff(request)
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "模型请求格式无效")
        if (not isinstance(body, dict) or body.get("model") != "auto"
                or not isinstance(body.get("messages"), list) or not body["messages"]):
            raise HTTPException(400, "Auto 模型或消息格式无效")
        return AutoResponse(lambda stopped: forward_auto(body, account, app.state.http, ledger, routing, stopped))

    return accounts

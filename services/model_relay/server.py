"""Yeehe managed-model gateway. Run one uvicorn worker behind TLS."""
import argparse
import re
import asyncio
import getpass
import hashlib
import hmac
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from .ledger import Ledger, price, today, try_auto_trace
from .capabilities import capacity, fit_output
from .catalog import Catalog, DEFAULT_BASE
from .agent import install_company_routes
from .auto_routing import PROVIDERS as AUTO_PROVIDERS, Routing
from .staff_admin import StaffAdmin
from .staff_sheet import StaffSheet

PROVIDERS = {"gemini-3.8-flash":"GEMINI","gemini-4-hydrogen":"GEMINI","gemini-4-neon":"GEMINI",
             "gpt-6.1-terra":"GPT","gpt-6.2-sol":"GPT","claude-sonnet-5-5":"CLAUDE"}
PURPOSES = {"translation","review"}
BATCH_DEADLINE_SECONDS = 600



def digest(key, text):
    return hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()


def specialist_payload(body, route, configured_limits=None):
    data = {k: body[k] for k in ("messages", "response_format", "temperature", "reasoning_effort")
            if k in body}
    model = data["model"] = route.get("upstream_model", body["model"])
    base = route["base"]
    requested = {k:body[k] for k in ("max_tokens","max_completion_tokens") if body.get(k) is not None}
    if any(type(n) is not int or n <= 0 for n in requested.values()) or len(set(requested.values())) > 1:
        raise HTTPException(400, "输出 token 额度需为一个正整数")
    configured = (configured_limits or {}).get(base, {}).get(model)
    advertised = route.get("output_limit")
    cap = route.get("capabilities") or capacity(base,model)
    advertised = min([n for n in (advertised,cap.get("max_output_tokens")) if n is not None],default=None)
    limit = min((n for n in (configured, advertised) if n is not None), default=None)
    if requested:
        value = next(iter(requested.values()))
        if limit is not None and value > limit:
            raise HTTPException(400, f"请求的输出 token 额度 {value} 超过当前模型上限 {limit}")
    else:
        value = limit
    limits = {**cap, **({"max_output_tokens":value} if value else {})}
    try:
        fitted = fit_output({**data, **({"max_tokens":value} if value else {})},limits)
    except ValueError as error:
        raise HTTPException(400,str(error))
    value = fitted.get("max_tokens")
    if value is None:
        return data
    if base == DEFAULT_BASE and PROVIDERS.get(model) == "GPT":
        parameter = "max_completion_tokens"
    elif (base == DEFAULT_BASE and model in PROVIDERS) or base in (AUTO_PROVIDERS["ark"][1], AUTO_PROVIDERS["deepseek"][1]):
        parameter = "max_tokens"
    else:
        parameter = next(iter(requested), "max_completion_tokens")
    data[parameter] = value
    return data


def credential(req):
    scheme, _, key = req.headers.get("authorization","").partition(" ")
    if scheme.lower() != "bearer" or not key:
        raise HTTPException(401,"需要登录")
    return key


def settings():
    cfg = json.loads(Path(os.environ["RELAY_CONFIG"]).read_text(encoding="utf-8-sig"))
    limits = cfg.get("specialist_output_limits", {})
    if not isinstance(limits, dict) or any(not isinstance(models, dict) or
            any(type(n) is not int or n <= 0 for n in models.values()) for models in limits.values()):
        raise ValueError("模型输出上限须按基站和实际模型配置为正整数")
    for r in cfg["rates"].values():
        tiers = [r]
        if "long_context" in r:
            tier = r["long_context"]
            if type(tier.get("above")) is not int or tier["above"] < 1:
                raise ValueError("长上下文档位阈值无效")
            tiers.append(tier)
        for tier in tiers:
            fields = ["input", "output", "cache_read", "cache_write"]
            if "cache_write_1h" in tier:
                fields.append("cache_write_1h")
            for field in fields:
                value = Decimal(str(tier[field]))
                if not value.is_finite() or value < 0 or (field in ("input","output") and value == 0):
                    raise ValueError("模型价格配置无效")
    if cfg.get("currency") != "CNY" or cfg.get("unit") != "million_tokens":
        raise ValueError("模型价格须配置为人民币 / 百万 token")
    for user in cfg["users"].values():
        if not user.get("id") or not user.get("name"):
            raise ValueError("用户映射缺少 id 或姓名")
    return cfg


async def send_alert(client, db, feishu, a):
    try:
        t = await client.post("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
              json={"app_id":feishu["FEISHU_APP_ID"],"app_secret":feishu["FEISHU_APP_SECRET"]})
        t.raise_for_status()
        token = t.json()["tenant_access_token"]
        headers = {"Authorization": "Bearer " + token}
        base = "https://open.feishu.cn/open-apis/im/v1/messages"
        message_id = a["message_id"]
        owner = feishu["FEISHU_OWNER_OPEN_ID"]
        if not message_id:
            msg = f"{a['day']} {a['name']} 的 AI 翻译与审校预估花费已达 ¥{a['amount']/1e6:.2f}。当日额度 ¥100，后续批次已暂停。"
            r = await client.post(base, params={"receive_id_type":"open_id"},headers=headers,
                json={"receive_id":owner,"msg_type":"text","content":json.dumps({"text":msg},ensure_ascii=False),"uuid":a["id"]})
            r.raise_for_status()
            receipt = r.json()
            if receipt.get("code") != 0 or not receipt.get("data",{}).get("message_id"):
                return
            message_id = receipt["data"]["message_id"]
            db.message_sent(a["id"], message_id, owner)
        elif a["recipient_id"] != owner:
            # The original DM and its urgency must share the configured recipient.
            return
        urgent = await client.patch(base+"/"+message_id+"/urgent_app", headers=headers,
            params={"user_id_type":"open_id"}, json={"user_id_list":[owner]})
        urgent.raise_for_status()
        receipt = urgent.json()
        if receipt.get("code") == 0 and isinstance(receipt.get("data"),dict) and not receipt["data"].get("invalid_user_id_list"):
            db.urgent_sent(a["id"])
    except (httpx.HTTPError,KeyError,ValueError,TypeError):
        return  # The next worker pass reads the last acknowledged stage.


def create_app():
    cfg = settings()
    master = os.environ["RELAY_HMAC_SECRET"]
    admin_key = os.environ["RELAY_ADMIN_TOKEN"]
    if len(master)<32 or len(admin_key)<32:
        raise ValueError("网关签名密钥和管理凭据各至少 32 字符")
    feishu = {k:os.environ[k] for k in ("FEISHU_APP_ID","FEISHU_APP_SECRET","FEISHU_OWNER_OPEN_ID")}
    if not feishu["FEISHU_OWNER_OPEN_ID"].startswith("ou_"):
        raise ValueError("需要配置负责人的飞书 open_id")
    db = Ledger(os.environ["RELAY_DB"])
    routing = Routing(db, master)
    routing.capacities = cfg.get("model_capabilities")
    registry = Catalog(db, PROVIDERS, cfg["rates"], routing=routing,capacities=cfg.get("model_capabilities"))
    directory = StaffAdmin(db, master, cfg["users"])
    sheet = StaffSheet(os.environ.get("RELAY_STAFF_SHEET"), feishu)

    async def sync_staff(client):
        while True:
            worked = await directory.sync_one(client, sheet)
            await asyncio.sleep(0.2 if worked else 3)

    async def alerts(client):
        while True:
            a = db.next_alert()
            if a:
                await send_alert(client, db, feishu, a)
            await asyncio.sleep(1 if a else 5)

    @asynccontextmanager
    async def life(app):
        db.recover_inflight()
        async with httpx.AsyncClient(timeout=150,follow_redirects=False) as client, httpx.AsyncClient(
            base_url="http://127.0.0.1:28481", trust_env=False, timeout=3, follow_redirects=False
        ) as monitor:
            app.state.monitor = monitor
            app.state.http=client
            worker=asyncio.create_task(alerts(client))
            sync=asyncio.create_task(sync_staff(client))
            try:
                yield
            finally:
                worker.cancel()
                sync.cancel()
                await asyncio.gather(worker,sync,return_exceptions=True)

    app=FastAPI(lifespan=life,docs_url=None,redoc_url=None,openapi_url=None)

    @app.get("/health")
    async def health():
        return {"service":"yeehe-model-relay","version":1}

    async def administrator(req):
        # Validate against the monitor itself so its password rotation takes effect immediately.
        if req.method in {"PUT","POST","DELETE"} and req.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
            raise HTTPException(415,"管理写操作需要 JSON")
        auth=req.headers.get("authorization","")
        if auth.lower().startswith("basic "):
            try:
                response = await app.state.monitor.get("/index.html", headers={"Authorization":auth})
            except httpx.RequestError:
                raise HTTPException(503, "监控登录服务暂时不可用")
            if response.status_code == 200:
                return
            if response.status_code not in (401, 403):
                raise HTTPException(503, "监控登录服务暂时不可用")
        elif auth.startswith("Bearer ") and secrets.compare_digest(auth[7:].encode(),admin_key.encode()):
            return
        raise HTTPException(401,"需要管理凭据",headers={"WWW-Authenticate":'Basic realm="Yeehe Monitor"'})

    from .distribution import install as install_distribution
    accounts = install_company_routes(app, db, credential, routing, cfg.get("model_capabilities"))

    install_distribution(app, administrator, lambda req: accounts.user(credential(req)))

    @app.get("/admin/auto")
    async def get_auto(req:Request):
        await administrator(req)
        return routing.describe()

    @app.put("/admin/auto")
    async def save_auto(req:Request):
        await administrator(req)
        return routing.save(await req.json())

    @app.get("/admin/staff")
    async def staff_list(req:Request):
        await administrator(req)
        from .staff_models import listing
        result = await asyncio.to_thread(listing, directory.listing())
        result["sheet_url"] = sheet.url()
        return result

    @app.put("/admin/staff/{uid}/model")
    async def staff_model(uid:str,req:Request):
        await administrator(req)
        return await asyncio.to_thread(directory.model,uid,await req.json())

    @app.post("/admin/staff/{uid}/password")
    async def staff_password(uid:str,req:Request):
        await administrator(req)
        result = await directory.reveal(app.state.http, sheet, uid)
        return JSONResponse(result, headers={"Cache-Control":"private, no-store", "Pragma":"no-cache"})

    @app.post("/admin/staff")
    async def staff_create(req:Request):
        await administrator(req)
        body = await req.json()
        return await asyncio.to_thread(directory.write,None,body)

    @app.put("/admin/staff/{uid}")
    async def staff_edit(uid:str,req:Request):
        await administrator(req)
        return await asyncio.to_thread(directory.write,uid,await req.json())

    @app.delete("/admin/staff/{uid}")
    async def staff_delete(uid:str,req:Request):
        await administrator(req)
        return await asyncio.to_thread(directory.write,uid,None,delete=True,revoke_model=True)


    def user(req):
        token = credential(req)
        if token.startswith("yh1_"):
            account = accounts.user(token)
            if account:
                return account
            raise HTTPException(401, "公司会话已失效，请重新登录")
        parts=token.split(".")
        if len(parts)==3:
            fp,exp,signature=parts
            if (len(exp)<13 and exp.isascii() and exp.isdigit() and int(exp)>time.time()
                and fp in cfg["users"] and not directory.managed(cfg["users"][fp]["id"])
                and hmac.compare_digest(signature.encode(),digest(master,"session:"+fp+"."+exp).encode())):
                return cfg["users"][fp]
        raise HTTPException(401,"网关会话无效")

    @app.post("/admin/discover")
    async def discover(req:Request):
        await administrator(req)
        body=await req.json()
        if not isinstance(body,dict):
            raise HTTPException(400,"来源配置无效")
        return await registry.discover(body,app.state.http)

    @app.post("/admin/publish")
    async def publish_models(req:Request):
        await administrator(req)
        body=await req.json()
        if not isinstance(body,dict):
            raise HTTPException(400,"模型配置无效")
        return registry.publish(body)

    @app.post("/v1/session")
    async def session(req:Request):
        fp=digest(master,"identity:"+credential(req))
        if fp not in cfg["users"] or directory.managed(cfg["users"][fp]["id"]):
            raise HTTPException(401,"此账号未登记使用托管模型")
        value=fp+"."+str(int(time.time())+900)
        return {"access_token":value+"."+digest(master,"session:"+value),"expires_in":900}

    @app.get("/v1/models")
    async def available(req:Request,purpose:str):
        user(req)
        if purpose not in PURPOSES:
            raise HTTPException(400,"用途无效")
        return {"object":"list","data":[{"id":m["id"],"object":"model",**{k:m[k] for k in ("context_window","max_output_tokens","max_input_tokens") if k in m}} for m in registry.models()
                    if m[purpose] and m["priced"] and m["configured"]]}

    @app.get("/admin")
    @app.get("/admin/")
    async def dashboard(req:Request):
        await administrator(req)
        return FileResponse(Path(__file__).with_name("dashboard.html"), headers={"Cache-Control":"no-store"})

    @app.get("/admin/models")
    async def catalog(req:Request):
        await administrator(req)
        return {"data":registry.models(),"sources":registry.sources(),"auto":routing.describe()}

    @app.put("/admin/models/{model:path}")
    async def update(model:str,req:Request):
        await administrator(req)
        opts=await req.json()
        if not isinstance(opts,dict) or set(opts)!=PURPOSES or any(type(b)!=bool for b in opts.values()):
            raise HTTPException(400,"模型或用途无效")
        with db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            route=registry.get(model)
            if not route:
                raise HTTPException(400,"模型或用途无效")
            # Turning off one purpose must work even when the active upstream is unavailable.
            if any(enabled and not route[purpose] for purpose,enabled in opts.items()) and (not route["rate"] or not route["key"]):
                raise HTTPException(409,"请先配置模型价格和服务端凭据")
            c.execute("INSERT OR REPLACE INTO switches VALUES(?,?,?)",(model,opts["translation"],opts["review"]))
            c.execute("UPDATE sources SET revision=revision+1 WHERE id=?",(route["source"],))
        return {"id":model,**opts}

    @app.get("/admin/usage")
    async def usage(req:Request,day:date=None,period:str="day"):
        await administrator(req)
        current = date.fromisoformat(today())
        anchor = day or current
        if period not in ("day", "week", "month", "year") or anchor > current:
            raise HTTPException(422,"请选择有效的统计周期和日期。")
        start = end = anchor
        if period == "week":
            start = anchor - timedelta(days=anchor.weekday())
            end = start + timedelta(days=6)
        elif period == "month":
            start = anchor.replace(day=1)
            end = anchor.replace(day=monthrange(anchor.year, anchor.month)[1])
        elif period == "year":
            start = anchor.replace(month=1, day=1)
            end = anchor.replace(month=12, day=31)
        end = min(end, current)
        result = await asyncio.to_thread(db.summary, anchor.isoformat(), start.isoformat(), end.isoformat())
        result.update(period=period,start_date=start.isoformat(),end_date=end.isoformat())
        names = {row["uid"]:row["name"] for row in directory.listing()["users"]}
        for row in result["users"]:
            row["name"] = names.get(row["id"],row["name"])
        return result

    @app.post("/v1/chat/completions")
    async def complete(req:Request):
        account=user(req)
        body=await req.json()
        if not isinstance(body,dict):
            raise HTTPException(400,"请求格式无效")
        model,purpose=body.get("model"),body.get("purpose")
        if not isinstance(model,str) or not isinstance(purpose,str) or purpose not in PURPOSES or body.get("stream"):
            raise HTTPException(400,"模型、用途或流式配置无效")
        messages=body.get("messages")
        if not isinstance(messages,list) or not messages:
            raise HTTPException(400,"缺少消息")
        if not all(isinstance(m,dict) and m.get("role") in ("system","user","assistant") and isinstance(m.get("content"),str) for m in messages):
            raise HTTPException(400,"托管模型只接受文本消息")
        key=req.headers.get("idempotency-key")
        if key is not None and not re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}",key):
            raise HTTPException(400,"请求编号无效")
        rid=digest(master,"request:"+account["id"]+"\x00"+key) if key else None
        route=registry.get(model)
        if not route or not route[purpose] or not route["rate"] or not route["key"]:
            raise HTTPException(403,"该模型已停用或未配置费率")
        data = specialist_payload(body, route, cfg.get("specialist_output_limits"))
        try:
            rid=db.begin(account["id"],account["name"],data["model"],purpose,today(),rid)
        except FileExistsError as exc:
            raise HTTPException(409,str(exc))
        except OverflowError as exc:
            raise HTTPException(429,str(exc))
        except RuntimeError as exc:
            raise HTTPException(503,str(exc))
        try:
            try_auto_trace("requested_model",db.model_identity,rid,model)
            try:
                started=time.monotonic()
                resp=await asyncio.wait_for(app.state.http.post(route["base"]+"/chat/completions",json=data,headers={
                    "Authorization":"Bearer "+route["key"]},follow_redirects=False,
                    timeout=httpx.Timeout(BATCH_DEADLINE_SECONDS, connect=15, write=30, pool=15)), BATCH_DEADLINE_SECONDS)
                latency_ms=round((time.monotonic()-started)*1000)
            except (httpx.HTTPError, asyncio.TimeoutError):
                raise HTTPException(502,"上游请求状态待核对 "+rid)
            if not resp.is_success:
                # A timeout or server failure can follow a billed completion.
                if resp.status_code in (400,401,402,403,404,422,429):
                    db.settle(rid,0,0,"rejected")
                raise HTTPException(502,f"模型服务返回 {resp.status_code}（{rid}）",
                                    headers={"X-Yeehe-Upstream-Status":str(resp.status_code)})
            try:
                result=resp.json()
                n,cost=price(result["usage"],route["rate"])
            except (ValueError,KeyError,TypeError):
                raise HTTPException(502,"上游未返回可计量用量，须核对 "+rid)
            reported=result.get("model")
            if not isinstance(reported,str) or len(reported)>256:
                reported=None
            try_auto_trace("reported_model",db.model_identity,rid,model,reported)
            db.settle(rid,n,cost,latency_ms=latency_ms,queue_ms=0)
            # Versioned aliases may be legitimate. A different published model
            # is an unambiguous mismatch and cannot be delivered as this selection.
            if reported and reported not in (model,data["model"]) and registry.get(reported):
                raise HTTPException(502,"请求模型 "+model+"，上游返回 "+reported+"，已停止交付；请求编号 "+rid,
                                    headers={"X-Yeehe-Model-Mismatch":"1"})
        except BaseException:
            db.await_receipt(rid)
            raise
        if model != data["model"]:
            result["model"] = model
        return result

    return app


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["fingerprint","pending","settle","trace"])
    parser.add_argument("--id")
    parser.add_argument("--tokens",type=int)
    parser.add_argument("--cny",type=Decimal)
    args=parser.parse_args()
    if args.action=="fingerprint":
        print(digest(os.environ["RELAY_HMAC_SECRET"],"identity:"+getpass.getpass("DeepSeek key: ")))
    else:
        db=Ledger(os.environ["RELAY_DB"])
        if args.action=="pending":
            with db.db() as c:
                for row in c.execute("SELECT id,day,uid,model,state,upstream_id FROM calls WHERE state IN ('pending','cancelled_pending')"):
                    print(*row)
        elif args.action=="trace":
            if not args.id:
                parser.error("supply --id <runId>")
            with db.db() as c:
                for row in c.execute("""SELECT started_at,finished_at,purpose,run_id,batch_no,packet_id,request_id,
                    provider,model,response_model,outcome,client_outcome FROM auto_batch_attempts
                    WHERE run_id=? ORDER BY started_at,id""",(args.id,)):
                    print(json.dumps(dict(row),ensure_ascii=False))
        elif args.id and args.tokens is not None and args.tokens>=0 and args.cny is not None and args.cny.is_finite() and args.cny>=0:
            db.settle(args.id,args.tokens,int(args.cny*1000000))
        else:
            parser.error("supply --id, --tokens, --cny")

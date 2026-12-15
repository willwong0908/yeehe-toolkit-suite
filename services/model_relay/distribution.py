"""Desktop downloads, release controls and Feishu receipts."""
import asyncio
import base64
import hashlib
import json
import re
import time
import unicodedata

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from . import releases

BASE = "IQzWbHaNSa0YS4s8TQ0cNwcjnig"
TABLE = "tbllz4fLlof3RPsf"
RECORDS = f"bitable/v1/apps/{BASE}/tables/{TABLE}/records"


def validate(payload):
    if not isinstance(payload, dict):
        raise ValueError()
    text = payload.get("feedback")
    version = payload.get("app_version", "source")
    if not isinstance(text, str) or not text.strip() or len(text) > 10000 or not re.fullmatch(r"[\w.-]{1,64}", version):
        raise ValueError()
    data = payload.get("log_attachment")
    attachment = None
    if data:
        name = data["filename"]
        raw = base64.b64decode(data["content_base64"], validate=True)
        if not re.fullmatch(r"[\w.-]{1,100}\.(patch|json)", name) or len(raw) != data["size_bytes"] or len(raw) > 524288:
            raise ValueError()
        attachment = (name, raw)
    marker = re.match(r"^\[译禾(产品建议|插件修复|工具故障) ([a-f0-9]{64})\]", text)
    if not marker:
        raise ValueError()
    category, digest = marker.groups()
    if category == "产品建议":
        fields = re.fullmatch(r"\n功能：([^\r\n]+)\n建议：([^\r\n]+)", text[marker.end():])
        if not fields or attachment:
            raise ValueError()
        values = [" ".join(unicodedata.normalize("NFKC", s).lower().split()) for s in fields.groups()]
        content = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError()
    elif category == "插件修复":
        fields = re.match(r"\n插件：([\w-]+)\n基线：([a-f0-9]{64})\n", text[marker.end():])
        if not fields or not attachment or name != f"{fields[1]}-{digest[:12]}.patch":
            raise ValueError()
        if hashlib.sha256(("\n".join(fields.groups())+"\n").encode()+raw).hexdigest() != digest:
            raise ValueError()
    elif not attachment or name != "tool-incident.json" or json.loads(raw).get("fingerprint") != digest:
        raise ValueError()
    return text, version, marker[0], digest, attachment


async def receipt(client, credentials, checked):
    text, version, marker, digest, attachment = checked
    auth = await client.post("auth/v3/tenant_access_token/internal", json=credentials)
    client.headers["Authorization"] = "Bearer " + auth.raise_for_status().json()["tenant_access_token"]
    async def post(path, **options):
        result = (await client.post(path, **options)).raise_for_status().json()
        if result["code"] != 0:
            raise ValueError("Feishu rejected operation")
        return result["data"]
    matches = await post(RECORDS+"/search", json={"field_names":["反馈"],"filter":{
        "conjunction":"and","conditions":[{"field_name":"反馈","operator":"contains","value":[marker]}]}})
    for row in matches.get("items") or []:
        saved = row["fields"]["反馈"]
        if isinstance(saved,list):
            saved = "".join(part.get("text","") for part in saved)
        if saved.partition("\n\n")[2].startswith(marker):
            return row["record_id"], True
    fields = {"反馈": f"Version: {version}\n\n{text}", "日期": int(time.time()*1000)}
    if attachment:
        name, raw = attachment
        uploaded = await post("drive/v1/medias/upload_all", data={"file_name":name,"size":str(len(raw)),
            "parent_type":"bitable_file","parent_node":BASE}, files={"file":(name,raw,"application/octet-stream")})
        fields["日志"] = [{"file_token":uploaded["file_token"]}]
    token = f"{digest[:8]}-{digest[8:12]}-4{digest[13:16]}-8{digest[17:20]}-{digest[20:32]}"
    result = await post(RECORDS, params={"client_token":token}, json={"fields":fields})
    return result["record"]["record_id"], False


def install(app, administrator, account):
    import os
    feedback_slots = asyncio.Semaphore(3)

    @app.get("/assistant-update")
    async def feed():
        state = releases.read()
        if not state["current"]:
            raise HTTPException(503)
        return JSONResponse(state["versions"][state["current"]],headers={"Cache-Control":"no-store"})

    @app.get("/downloads/{name}")
    async def download(name: str):
        for entry in releases.read()["versions"].values():
            if any(asset["asset_name"] == name for asset in [entry,*entry["patches"]]):
                return FileResponse(releases.ROOT/name, filename=name, media_type="application/octet-stream")
        raise HTTPException(404)

    @app.get("/admin/releases")
    async def status(req: Request):
        await administrator(req)
        state = releases.read()
        state["versions"] = [{"version":v,"notes":m["release_notes"],"installer":m["download_url"],
                              "base":m["installer_version"],"published":m["published_at"]}
                             for v,m in reversed(state["versions"].items())]
        return state

    @app.post("/admin/releases")
    async def publish(req: Request):
        await administrator(req)
        body = await req.json()
        version = body.get("version")
        if body != {"sync":True} and (not isinstance(version,str) or version not in releases.read()["versions"]):
            raise HTTPException(400,"请选择已同步版本")
        try:
            await asyncio.to_thread(releases.sync, select=version)
        except BlockingIOError:
            raise HTTPException(409,"同步正在进行")
        except Exception:
            raise HTTPException(503,"同步失败，请查看同步状态")
        return {"ok":True}

    @app.post("/feedback")
    async def feedback(req: Request):
        if not account(req):
            raise HTTPException(401,"请重新登录公司账号")
        if req.headers.get("content-type","").split(";")[0] != "application/json":
            raise HTTPException(415)
        raw = await req.body()
        if len(raw)>800000:
            raise HTTPException(413)
        try:
            checked = validate(json.loads(raw))
        except (KeyError, ValueError, TypeError, AttributeError):
            raise HTTPException(400,"反馈格式不正确")
        if feedback_slots.locked():
            raise HTTPException(429)
        try:
            credentials = {k:os.environ["FEISHU_"+k.upper()] for k in ("app_id","app_secret")}
            async with feedback_slots, httpx.AsyncClient(base_url="https://open.feishu.cn/open-apis/",timeout=18) as client:
                record, existing = await receipt(client,credentials,checked)
                if not re.fullmatch(r"rec[a-zA-Z0-9]+",record):
                    raise ValueError()
                return {"ok":True,"record_id":record,"existing":existing}
        except Exception:
            return JSONResponse({"ok":False,"stage":"record"},status_code=502)

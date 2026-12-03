"""Company-authorized Feishu transfer and group-owned documents."""
import asyncio
import base64
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import time
from uuid import UUID, uuid4
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from backend import private_dir, save_state, state, within
from table_templates import FIELD_TYPES, api_field, template_fields
from term_extractor_app import feishu_transfer as transfer
from term_extractor_app.ai_review import memoq_service as memoq
from term_extractor_app.ai_review.database import init_db


@contextmanager
def operation_lock(folder, identity):
    # SQLite releases the OS lock if a worker is killed during an upload.
    with closing(sqlite3.connect(folder / (str(UUID(identity)) + ".lock.sqlite"), timeout=0)) as db:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise ValueError("该任务正在执行，请查看进度") from exc
        try:
            yield
        finally:
            db.rollback()


def memo_token(credentials=None):
    credentials = credentials or memoq._load_credentials()
    if not credentials or credentials.get("base_url", "").rstrip("/") != memoq.DEFAULT_BASE_URL.rstrip("/"):
        raise ValueError("请先登录公司 memoQ 账号")
    client = memoq.MemoQClient(credentials)
    try:
        client.login()
        return client.token
    finally:
        client.close()


def previous_account(value):
    source = Path(value).expanduser().resolve(strict=True)
    if source.is_dir():
        source = source / "output/ai_review/data/app.sqlite3"
    if not source.is_file() or source.suffix.lower() not in (".db", ".sqlite", ".sqlite3"):
        raise ValueError("请选择含旧版 output 文件夹的程序目录")
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as db:
        row = db.execute("SELECT value_json FROM settings WHERE key=?", ("memoq_server_credentials",)).fetchone()
    if not row:
        raise ValueError("旧版没有已绑定的 memoQ 账号")
    try:
        protected = base64.b64decode(json.loads(row[0]), validate=True)
        info = json.loads(memoq._unprotect(protected).decode("utf8"))
    except Exception as exc:
        raise ValueError("此 Windows 用户无法恢复该账号，请手动登录 memoQ") from exc
    if info.get("base_url","").rstrip("/") != memoq.DEFAULT_BASE_URL.rstrip("/"):
        raise ValueError("请选择绑定了公司 memoQ 的旧版程序目录")
    return {k:info[k] for k in ("username","password","base_url")}


def draft(request):
    kind = request.get("kind")
    title = str(request.get("title", "")).strip()
    if kind not in ("docx", "bitable") or not title or len(title) > 180:
        raise ValueError("请填写文档或多维表格的标题，最多 180 字")
    item = {"id": str(uuid4()), "title": title, "kind": kind, "documentIdentity": "bot"}
    if kind == "docx":
        body = request.get("body")
        if not isinstance(body, str) or not body.strip() or len(body) > 60000:
            raise ValueError("请填写 1 至 60000 字的正文")
        item["body"] = body
    else:
        fields = request.get("fields")
        template = request.get("template")
        if template is not None:
            defaults = template_fields(template)
            item["template"] = template
            if fields is None:
                fields = defaults
        if not isinstance(fields, list) or not 1 <= len(fields) <= 100:
            raise ValueError("请为多维表格指定 1 至 100 个字段")
        normalized = []
        for field in fields:
            if not isinstance(field, dict):
                raise ValueError("字段格式无效")
            name = str(field.get("name", "")).strip()
            field_type = field.get("type", "text")
            if not name or len(name) > 100 or field_type not in FIELD_TYPES:
                raise ValueError("字段名称或类型无效")
            spec = {"name": name, "type": field_type}
            if field_type == "select":
                options = field.get("options")
                if (not isinstance(options, list) or not 1 <= len(options) <= 100
                        or not all(isinstance(v, str) and v.strip() and len(v) <= 100 for v in options)):
                    raise ValueError("单选字段需要 1 至 100 个有效选项")
                spec["options"] = [v.strip() for v in options]
                if len(set(spec["options"])) != len(options):
                    raise ValueError("单选选项重复")
            normalized.append(spec)
        if len({f["name"] for f in normalized}) != len(normalized):
            raise ValueError("字段名称重复")
        if normalized[0]["type"] not in ("text", "number", "date"):
            raise ValueError("首列请选择文本、数字或日期")
        item["fields"] = normalized
        rows = request.get("rows", [])
        if not isinstance(rows,list) or len(rows) > 500:
            raise ValueError("首次填充最多支持 500 行")
        types = {f["name"]: f["type"] for f in normalized}
        choices = {f["name"]: f["options"] for f in normalized if f["type"] == "select"}
        for row in rows:
            if not isinstance(row,dict) or not set(row).issubset(types):
                raise ValueError("表格记录包含未知字段")
            for key, value in row.items():
                valid = {"text":isinstance(value,str), "number":type(value) in (float,int),
                         "date":type(value) is int, "checkbox":type(value) is bool,
                         "select":value in choices.get(key, []), "attachment":False}
                if value is not None and not valid[types[key]]:
                    raise ValueError("记录值类型错误：" + key)
        item["rows"] = rows
    return item


def checkpoints(folder, item):
    def persist(**values):
        item.update(values)
        save_state(folder, item, item["id"])
    return persist


async def remove_blank_starter(api, tables_url, identity, starter_id, target_id):
    if not starter_id or starter_id == target_id:
        return
    tables = (await api.api("GET", tables_url, identity))["items"]
    starter = next((t for t in tables if t["table_id"] == starter_id), None)
    if not starter or starter.get("revision") != 0 or not any(t["table_id"] == target_id for t in tables):
        return
    url = tables_url + "/" + starter_id
    rows = await api.api("GET", url + "/records", identity, params={"page_size": 100})
    if rows.get("has_more") or any(row.get("fields") for row in rows["items"]):
        return
    await api.api("DELETE", url, identity)


async def materialize(api, folder, item):
    persist = checkpoints(folder, item)
    kind, title = item["kind"], item["title"]
    # Older drafts used the transfer account, including documents awaiting a retry.
    identity = item.get("documentIdentity", "user")
    if not item.get("resource"):
        if kind == "docx":
            result = await api.api("POST", "docx/v1/documents", identity, params={"client_token":item["id"]}, json={"title":title})
            persist(resource=result["document"]["document_id"])
        else:
            result = await api.api("POST", "bitable/v1/apps", identity, params={"client_token":item["id"]}, json={"name":title})
            app = result["app"]
            persist(resource=app["app_token"], url=app.get("url",""), starterId=app.get("default_table_id"))
    resource = item["resource"]
    if kind == "docx" and not item.get("filled"):
        lines = item["body"].splitlines()
        blocks = [{"block_type":2,"text":{"elements":[{"text_run":{"content":line[:2000]}}]}}
                  for full in lines for line in ([full[i:i+2000] for i in range(0,len(full),2000)] or [" "])]
        for start in range(item.get("nextBlock", 0),len(blocks),50):
            token = item.setdefault("blockTokens",{}).setdefault(str(start),str(uuid4()))
            persist()
            await api.api("POST", f"docx/v1/documents/{resource}/blocks/{resource}/children", identity,
                          params={"client_token":token}, json={"children":blocks[start:start+50]})
            persist(nextBlock=start+50)
        persist(filled=True)
    if kind == "bitable" and not item.get("filled"):
        tables_url = f"bitable/v1/apps/{resource}/tables"
        if not item.get("tableId"):
            name = {"buglist":"Buglist", "querysheet":"提问表"}.get(item.get("template"), "数据" if title != "数据" else "数据明细")
            tables = await api.api("GET",tables_url,identity)
            existing = next((t["table_id"] for t in tables.get("items",[]) if t["name"]==name),None)
            if not existing:
                initial = tables.get("items", [])
                if ("starterId" in item and not item["starterId"] and len(initial) == 1
                        and initial[0].get("name") in ("数据表", "Table") and initial[0].get("revision") == 0):
                    persist(starterId=initial[0]["table_id"])
                fields = [api_field(field) for field in item["fields"]]
                result = await api.api("POST", tables_url, identity, json={"table":{"name":name,"default_view_name":"全部记录","fields":fields}})
                existing = result["table_id"]
            persist(tableId=existing)
        if item.get("starterId"):
            await remove_blank_starter(api, tables_url, identity, item["starterId"], item["tableId"])
            persist(starterId=None)
        if item["rows"]:
            record_token = item.get("recordToken") or str(uuid4())
            persist(recordToken=record_token)
            await api.api("POST",tables_url+"/"+item["tableId"]+"/records/batch_create",identity,params={"client_token":record_token},
                          json={"records":[{"fields":{k:v for k,v in row.items() if v is not None}} for row in item["rows"]]})
        persist(filled=True)
    if not item.get("url"):
        result = await api.api("POST","drive/v1/metas/batch_query",identity,
                               json={"with_url":True,"request_docs":[{"doc_type":kind,"doc_token":resource}]})
        url = next((m["url"] for m in result.get("metas",[]) if m.get("doc_token")==resource and m.get("url")),None)
        if not url:
            raise ValueError("飞书未返回可分享的文档链接，请重试")
        persist(url=url)
    if kind == "bitable" and not item.get("message"):
        parts = urlsplit(item["url"])
        params = dict(parse_qsl(parts.query))
        if params.get("table") != item["tableId"]:
            params["table"] = item["tableId"]
            persist(url=urlunsplit(parts._replace(query=urlencode(params))))
    return item["url"]


async def publish(api, folder, item, chat):
    await materialize(api, folder, item)
    resource, kind, title = item["resource"], item["kind"], item["title"]
    identity = item.get("documentIdentity", "user")
    persist = checkpoints(folder, item)
    if not item.get("shared"):
        await api.api("POST", f"drive/v1/permissions/{resource}/members",identity,
                      params={"type":kind,"need_notification":"false"},json={"member_type":"openchat","member_id":chat,"perm":"edit"})
        persist(shared=True)
    if not item.get("message"):
        sent = await api.api("POST","im/v1/messages","bot",params={"receive_id_type":"chat_id"},
                             json={"receive_id":chat,"msg_type":"text","uuid":item["id"],
                                   "content":json.dumps({"text":title+"\n"+item["url"]},ensure_ascii=False)})
        persist(message=sent["message_id"])
    return {"id":item["id"],"url":item["url"],"title":title,"status":"sent"}


async def dispatch(request):
    init_db()
    op = request["op"]
    if op == "account":
        return memoq.credential_status()
    if op in ("login","restore_account"):
        credentials = previous_account(request["directory"]) if op=="restore_account" else {
            "username":request["username"],"password":request["password"],"base_url":memoq.DEFAULT_BASE_URL}
        token = memo_token(credentials)
        await transfer.forward("POST", "/access", token)
        memoq.save_credentials(**credentials)
        return {"bound":True,"username":credentials["username"]}
    if op == "logout":
        memoq.clear_credentials()
        return {"bound":False}
    if op == "groups":
        async with transfer.direct(memo_token()) as api:
            return {"groups":[{"id":g["id"],"name":g["name"]} for g in await api.groups()]}
    if not memoq.credential_status()["bound"]:
        raise ValueError("请先登录公司 memoQ 账号")
    workspace = Path(request["workspace"]).resolve(strict=True)
    folder = private_dir("feishu", workspace, request["sessionId"])
    chat = request.get("groupId")
    if not chat:
        raise ValueError("请先选择目标群")
    if op == "draft":
        item = draft(request)
        save_state(folder, item, item["id"], latest_task=True)
        return item
    if op == "status":
        identity = request.get("id") or state(folder).get("id")
        return state(folder,str(UUID(identity))) if identity else {}
    identity = str(UUID(request["id"]))
    with operation_lock(folder, identity):
        existing = state(folder,identity)
        if op == "send" and existing.get("status") == "sent" and existing.get("message"):
            return existing
        token = memo_token()
        async with transfer.direct(token) as api:
            group = next((g for g in await api.groups() if g["id"] == chat), None)
            if not group:
                raise ValueError("当前飞书传输账号不在所选群中")
            if op not in ("send", "publish"):
                raise ValueError("未知飞书操作")
            ready = await api.prepare(chat)
            if not ready.get("ready"):
                raise ValueError("已发出入群邀请，等待群管理员审批后可重试")
            if op == "publish":
                item = state(folder,identity)
                if not item or item.get("kind") not in ("bitable","docx"):
                    raise ValueError("未找到当前群会话中的草稿")
                return await publish(api, folder, item, chat)
            path = Path(request["stagedPath"]) if request.get("stagedPath") else within(workspace, request["file"])
            size = path.stat().st_size
            name = request.get("filename") or path.name
            began = time.monotonic()
            progress = {"name":name,"size":size,"uploaded":0,"speed":0,"status":"uploading"}
            save_state(folder,progress,identity,latest_task=True)
            def update(n):
                progress.update(uploaded=n, speed=round(n/max(.001,time.monotonic()-began)),status="finalizing" if n>=size else "uploading")
                save_state(folder,progress,identity)
            async def chunks():
                with path.open("rb") as src:
                    while block := src.read(256*1024):
                        yield block
            async def coordinate(entry):
                return await transfer.forward("POST",f"/groups/{chat}/document",token,json=entry)
            try:
                sent = await api.deliver(chat,group["name"],name,size,identity,chunks(),coordinate,update)
                progress.update(status="sent", message=sent["message_id"])
                return progress
            except Exception:
                progress["status"] = "failed"
                raise
            finally:
                save_state(folder,progress,identity)


def execute(request):
    return asyncio.run(dispatch(request))

"""Private line-oriented bridge. The desktop owns credentials and project bindings."""
import json
import os
import re
from pathlib import Path
import sqlite3
import sys
from contextlib import closing

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(Path(os.environ.get("YEEHE_DSH_REPO") or HERE.parents[1]))]
from term_extractor_app.ai_review import memoq_service as mq, memoq_references as refs
from term_extractor_app.ai_review.database import init_db
from webpm import WebPM, deadline_plan, apply_deadline, filtered_documents, guid, page


class Service:
    def __init__(self):
        self.identity = self.web = self.mqs = None

    def close(self):
        for client in (self.web, self.mqs):
            if client:
                client.close()
        self.identity = self.web = self.mqs = None

    def account(self):
        identity = mq._load_credentials()
        if self.identity != identity:
            self.close()
        if not identity:
            raise ValueError("请先在设置的「memoQ 账号」中登录")
        if identity["base_url"].rstrip("/") != mq.DEFAULT_BASE_URL:
            raise ValueError("请选择公司 memoQ 账号")
        if not self.identity:
            self.web = WebPM(identity)
            self.mqs = mq.MemoQClient(identity)
            self.mqs.client.follow_redirects = False
            self.identity = identity
        return identity["username"]

    def catalog(self, kind):
        if kind not in ("tb", "tm"):
            raise ValueError("请选择 tb 或 tm")
        raw = self.mqs.request("GET", "/" + kind + "s")
        return [refs.resource(r, kind) for r in (raw if isinstance(raw, list) else raw["Items"])]

    def libraries(self, args):
        source, target = args["source"], args["target"]
        if not source or not target or source == target:
            raise ValueError("请提供不同的 memoQ 源语种、目标语种代码")
        selected = {}
        for kind in ("tb", "tm"):
            ids = args.get(kind, [])
            if not isinstance(ids, list) or len(ids) > 16:
                raise ValueError("每类资源最多选择 16 个库")
            selected[kind] = []
            for key in dict.fromkeys(guid(v) for v in ids):
                r = self.mqs.request("GET", f"/{kind}s/{key}")
                library = refs.resource(r, kind)
                langs = library["languages"]
                if library["id"] != key or (kind == "tm" and langs != [source,target]) or not {source,target}.issubset(langs):
                    raise ValueError("所选库与语向不一致")
                selected[kind].append({"id": key, "name": library["name"]})
        return selected

    def api_request(self, args):
        service = args.get("service")
        method = str(args.get("method") or "GET").upper()
        path = args.get("path")
        if service not in ("resources", "webpm", "editor") or method not in ("GET", "POST", "PUT", "DELETE"):
            raise ValueError("请选择有效的 memoQ 接口和请求方法")
        if (not isinstance(path, str) or not re.fullmatch(r"/[A-Za-z0-9_./-]+", path)
                or any(part in (".", "..") for part in path.split("/"))
                or path.lower().startswith(("/auth/", "/account/"))):
            raise ValueError("请使用 memoQ 接口的相对路径，查询参数单独传入")
        query = args.get("query") or {}
        if not isinstance(query, dict) or len(query) > 30:
            raise ValueError("查询参数格式无效")
        kwargs = {"params": query}
        if "body" in args:
            kwargs["json"] = args["body"]
        if service == "resources":
            if not self.mqs.token:
                self.mqs.login()
            url = self.mqs.base_url + "/memoqserverhttpapi/v1" + path
            def request():
                return self.mqs.client.request(method, url, headers={"Authorization": "MQS-API " + self.mqs.token}, **kwargs)
            response = request()
            if response.status_code == 401 and method == "GET":
                self.mqs.login()
                response = request()
            if response.status_code >= 400:
                raise ValueError(f"memoQ Resources API 请求失败（HTTP {response.status_code}）")
        elif service == "webpm":
            response = self.web.request(method, path.lstrip("/"), **kwargs)
        else:
            if not self.web.logged_in:
                self.web.login()
            response = self.web.client.request(method, "editor/api/" + path.lstrip("/"), **kwargs)
            if response.status_code == 401 and method == "GET":
                self.web.login()
                response = self.web.client.request(method, "editor/api/" + path.lstrip("/"), **kwargs)
            self.web.check(response)
        if not response.content:
            return {"status": response.status_code, "data": None}
        try:
            return {"status": response.status_code, "data": response.json()}
        except ValueError:
            raise ValueError("接口返回了非 JSON 内容，需要使用对应的文件下载方式")

    def dispatch(self, req):
        op = req["op"]
        a = req.get("args", {})
        if op == "accountStatus":
            return mq.credential_status()
        if op == "accountLogout":
            self.close()
            mq.clear_credentials()
            return {"bound": False}
        if op == "accountLogin":
            cred = {"username": a["username"].strip(), "password": a["password"], "base_url": mq.DEFAULT_BASE_URL}
            candidate = mq.MemoQClient(cred)
            try:
                candidate.client.follow_redirects = False
                candidate.login()
            finally:
                candidate.close()
            mq.save_credentials(**cred)
            self.close()
            return mq.credential_status()
        username = self.account()
        session = req["sessionId"]
        if not session:
            raise ValueError("找不到当前通用会话")
        db_path = Path(os.environ["DSH_HOME"]) / "yeehe-memoq" / "bindings.sqlite"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS binding(account TEXT, session TEXT, project TEXT, name TEXT, PRIMARY KEY(account,session))")
            db.execute("CREATE TABLE IF NOT EXISTS libraries(account TEXT, session TEXT, project TEXT, src TEXT, tgt TEXT, selection TEXT, PRIMARY KEY(account,session,project,src,tgt))")
            key = (username,session)
            row = db.execute("SELECT project,name FROM binding WHERE account=? AND session=?", key).fetchone()
            project = {"id":row[0], "name":row[1]} if row else None
            if op == "context":
                saved = [] if not project else [
                    {"source":src,"target":tgt,**json.loads(selection)}
                    for src,tgt,selection in db.execute(
                        "SELECT src,tgt,selection FROM libraries WHERE account=? AND session=? AND project=?",
                        (*key,project["id"]))]
                return {"account":username,"project":project,"resources":saved}
            if op == "projects":
                needle = a.get("query","").casefold()
                return page([p for p in self.web.projects() if needle in p["name"].casefold()], a)
            if op == "apiRequest":
                return self.api_request(a)
            if op == "projectPlan":
                match = next((p for p in self.web.projects() if p["id"] == guid(a["projectId"])), None)
                if not match:
                    raise ValueError("当前账号无法找到该活动项目")
                return {"account": username, "project": {"id":match["id"], "name":match["name"]}}
            if op in ("bindProject","bindResources","changeDeadline") and req.get("account") != username:
                raise ValueError("memoQ 账号已切换，请重新选择")
            if op == "bindProject":
                target = a["project"]
                db.execute("INSERT OR REPLACE INTO binding VALUES(?,?,?,?)", (*key,target["id"],target["name"]))
                return target
            if not project:
                raise ValueError("请先查找并绑定本会话的线上项目")
            if op == "documents":
                return filtered_documents(self.web.documents(project["id"]), a)
            if op == "deadlinePlan":
                return {"account":username, "plan":deadline_plan(self.web,project,a)}
            if op == "changeDeadline":
                if a["plan"]["project"] != project:
                    raise ValueError("当前项目已切换，请重新确认")
                return apply_deadline(self.web,a["plan"])
            if op == "catalog":
                needle = a.get("query","").casefold()
                return page([r for r in self.catalog(a["kind"]) if needle in r["name"].casefold()], a)
            if op == "resourcePlan":
                return {"account":username,"project":project,"source":a["source"],"target":a["target"],
                        "selected":self.libraries(a)}
            resource_key = (*key,project["id"],a["source"],a["target"])
            if op == "bindResources":
                if a["project"] != project:
                    raise ValueError("当前项目已切换，请重新确认")
                db.execute("INSERT OR REPLACE INTO libraries VALUES(?,?,?,?,?,?)",
                           (*resource_key,json.dumps(a["selected"],ensure_ascii=False)))
                return a["selected"]
            bound = db.execute("SELECT selection FROM libraries WHERE account=? AND session=? AND project=? AND src=? AND tgt=?",resource_key).fetchone()
            if not bound:
                raise ValueError("该项目和语向尚未选择术语库或记忆库")
            selected = json.loads(bound[0])
            if op == "tmLookup":
                if not selected["tm"]:
                    raise ValueError("该语向未选择记忆库")
                return refs.lookup(self.mqs,{"tm":selected["tm"]},a["texts"],a["source"],a["target"])
            if op != "tbSearch":
                raise ValueError("未知的 memoQ 操作")
            if not selected["tb"]:
                raise ValueError("该语向未选择术语库")
            needle = a["query"].strip()
            if not needle:
                raise ValueError("请输入要搜索的术语")
            results = []
            for lib in selected["tb"]:
                path = "/tbs/" + guid(lib["id"])
                live = refs.resource(self.mqs.request("GET", path),"tb")
                if live["name"] != lib["name"] or not {a["source"],a["target"]}.issubset(live["languages"]):
                    raise ValueError("术语库已变更，请重新选择")
                data = self.mqs.request("POST", path+"/search", json={"SearchExpression":needle,"Condition":3,
                                        "TargetLanguage":a["source"],"Limit":20})
                entries = data if isinstance(data,list) else data["Items"]
                for entry in entries:
                    translations = {l["Language"]:[{"text":t["Text"],"forbidden":t.get("IsForbidden",False)}
                                    for t in l["TermItems"]] for l in entry["Languages"] if l["Language"] in (a["source"],a["target"])}
                    results.append({"library":lib["name"],"entry":str(entry["Id"]),"terms":translations})
            return {"items":results}


if __name__ == "__main__":
    init_db()
    service = Service()
    try:
        for line in sys.stdin:
            try:
                req = json.loads(line)
                reply = {"ok": True, "data":service.dispatch(req)}
            except Exception as exc:
                reply = {"ok": False, "error":str(exc)}
            print(json.dumps(reply, ensure_ascii=True), flush=True)
    finally:
        service.close()

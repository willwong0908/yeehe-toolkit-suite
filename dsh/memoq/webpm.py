"""Company WebPM client and document-level deadline operations."""
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

import httpx

BEIJING = timezone(timedelta(hours=8))
ROLES = {
    "translator": ("trAssignment", "translatorConfirmed"),
    "reviewer1": ("r1Assignment", "reviewer1Confirmed"),
    "reviewer2": ("r2Assignment", "reviewer2Confirmed"),
}


def guid(value):
    return str(UUID(str(value)))


def timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BEIJING)
    return dt


def utc(value):
    return timestamp(value).astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def local(value):
    return timestamp(value).astimezone(BEIJING).isoformat() if value else None


def rows(value):
    if isinstance(value, dict):
        return list(value.values())
    if isinstance(value, list):
        return value
    raise ValueError("memoQ 返回的清单结构无法识别")


def page(items, args):
    offset = args.get("offset", 0)
    limit = args.get("limit", 30)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("offset 须为非负整数，limit 范围为 1 至 100")
    end = offset + limit
    return {"total": len(items), "items": items[offset:end], "nextOffset": end if end < len(items) else None}


class WebPM:
    def __init__(self, credentials):
        self.credentials = credentials
        self.client = httpx.Client(base_url="https://memoq.iyeehe.com/memoqweb/", timeout=25)
        self.logged_in = False

    def close(self):
        try:
            if self.logged_in:
                self.client.post("api/account/logout", timeout=4)
        except httpx.HTTPError:
            pass
        finally:
            self.logged_in = False
            self.client.close()

    @staticmethod
    def check(response):
        if response.is_success:
            return
        if response.status_code == 403:
            try:
                info = response.json()["errorInfo"]
            except (ValueError, KeyError, TypeError):
                info = {}
            if info.get("errorCodeCode") == "noLicense" or "PoolEmpty" in (info.get("errorParams") or []):
                raise ValueError("公司 memoQ 的 WebPM 许可证暂不可用，请释放席位后重试")
            raise ValueError("当前 memoQ 账号缺少权限")
        raise ValueError(f"memoQ WebPM 请求失败（HTTP {response.status_code}）")

    def login(self):
        self.client.cookies.clear()
        self.client.headers.pop("X-CSRF-TOKEN", None)
        bootstrap = self.client.get("api/")
        if bootstrap.status_code != 401:
            self.check(bootstrap)
        csrf = self.client.cookies.get("X-CSRF-TOKEN")
        if not csrf:
            raise ValueError("无法初始化 memoQ WebPM 登录会话")
        self.client.headers["X-CSRF-TOKEN"] = csrf
        response = self.client.post("api/account/login", json={
            "userName": self.credentials["username"], "password": self.credentials["password"]})
        self.check(response)
        if response.json().get("accountInfo", {}).get("isLoggedIn") is not True:
            raise ValueError("memoQ WebPM 登录未成功")
        self.client.headers["X-CSRF-TOKEN"] = self.client.cookies.get("X-CSRF-TOKEN") or csrf
        self.logged_in = True

    def request(self, method, path, **kwargs):
        if not self.logged_in:
            self.login()
        response = self.client.request(method, "webpm/api/" + path, **kwargs)
        if response.status_code == 401:
            self.logged_in = False
            if method == "GET":
                self.login()
                response = self.client.get("webpm/api/" + path, **kwargs)
        self.check(response)
        return response

    def projects(self):
        data = self.request("GET", "projects/active").json()
        return [{"id": guid(p["projectGuid"]), "name": p["name"], "source": p.get("sourceLanguage"),
                 "targets": p.get("targetLanguages", [])} for p in rows(data)]

    def documents(self, project):
        data = self.request("GET", f"projects/{guid(project)}/translations").json()
        users = {str(u["id"]): u.get("fullName") or u.get("userName") for u in rows(data["users"])}
        documents = []
        for d in rows(data["documents"]):
            stages = {}
            for role, (field, metric) in ROLES.items():
                a = d.get(field) or {}
                user = a.get("assignedUser")
                stages[role] = {"assignmentType": a.get("assignmentType"), "userId": user,
                                "user": users.get(str(user)), "deadline": local(a.get("deadline")),
                                "confirmedPercent": (d.get("progress") or {}).get("words", {}).get(metric)}
            documents.append({"id": guid(d["id"]), "name": d["name"], "language": d["targetLanguage"],
                              "size": d.get("size"), "stages": stages, "divided": bool(d.get("divisions"))})
        return documents

    def change(self, project, changes):
        self.request("POST", f"projects/{guid(project)}/translations/assignment",
                     json={"docAssignmentChanges": changes})


def filtered_documents(documents, args):
    role = args.get("role")
    if role is not None and role not in ROLES:
        raise ValueError("未知的工作流角色")
    if (args.get("dueDate") or args.get("unfinished") or args.get("user")) and not role:
        raise ValueError("按交期、负责人或未完成筛选时须指定角色")
    day = args.get("dueDate")
    if day == "today":
        day = datetime.now(BEIJING).date().isoformat()
    elif day:
        day = date.fromisoformat(day).isoformat()
    items = []
    for d in documents:
        if args.get("language") and d["language"] != args["language"]:
            continue
        if args.get("query", "").casefold() not in d["name"].casefold():
            continue
        stage = d["stages"].get(role, {})
        if day and (stage["deadline"] or "")[:10] != day:
            continue
        if args.get("unfinished") and (stage["confirmedPercent"] is None or stage["confirmedPercent"] >= 100):
            continue
        if args.get("user") and args["user"].casefold() not in (stage["user"] or "").casefold():
            continue
        items.append(d)
    return page(items, args)


def deadline_plan(web, project, args):
    role = args.get("role")
    if role not in ROLES:
        raise ValueError("请选择 translator、reviewer1 或 reviewer2")
    raw = args.get("documentIds")
    if not isinstance(raw, list) or not raw or len(raw) > 100:
        raise ValueError("请明确选择 1 至 100 个目标文档")
    ids = list(dict.fromkeys(guid(v) for v in raw))
    value = args["deadline"]
    if not isinstance(value, str) or len(value) < 16:
        raise ValueError("请提供完整日期和时分，默认北京时间")
    deadline = utc(value)
    docs = {d["id"]: d for d in web.documents(project["id"])}
    items = []
    for key in ids:
        d = docs.get(key)
        if not d:
            raise ValueError("所选文档已不存在或不属于当前项目，请刷新")
        a = d["stages"][role]
        if d["divided"] or a["assignmentType"] != "singleUser" or not a["userId"]:
            raise ValueError(f"「{d['name']}」存在分段分配或该角色未分配给单人，无法单独改交期")
        items.append({"id": key, "name": d["name"], "user": a["user"], "userId": a["userId"],
                      "before": a["deadline"]})
    return {"project": project, "role": role, "deadline": local(deadline), "items": items}


def apply_deadline(web, plan):
    role, deadline, items = plan["role"], plan["deadline"], plan["items"]
    fresh = deadline_plan(web, plan["project"], {"role": role, "deadline": deadline,
                                                 "documentIds": [i["id"] for i in items]})
    if fresh != plan:
        raise ValueError("文档、负责人或原交期已改变，请重新确认")
    changes = [{"documentOrDivisionIds": [{"documentId": i["id"]}], "assignmentChanges": [
        {"role": role, "assignment": {"assignmentType": "singleUser", "assignedUser": i["userId"],
                                      "deadline": utc(deadline)}}]} for i in items if i["before"] != deadline]
    problem = None
    if changes:
        try:
            web.change(plan["project"]["id"], changes)
        except (httpx.HTTPError, ValueError) as exc:
            problem = str(exc)
    try:
        docs = {d["id"]: d for d in web.documents(plan["project"]["id"])}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {"verified": False, "error": problem or "回读未成功，请先查询现状", "items": [
            {"id": i["id"], "name": i["name"], "status": "未核实"} for i in items]}
    result = []
    for i in items:
        a = docs.get(i["id"], {}).get("stages", {}).get(role, {})
        ok = a.get("assignmentType") == "singleUser" and a.get("userId") == i["userId"] and a.get("deadline") == deadline
        result.append({"id": i["id"], "name": i["name"], "deadline": a.get("deadline"),
                       "user": a.get("user"), "status": "已核实" if ok else "不一致"})
    return {"verified": all(i["status"] == "已核实" for i in result), "requestError": problem, "items": result}

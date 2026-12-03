import copy
import importlib.util
import json
from pathlib import Path
import sys
from uuid import uuid4

import httpx
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from webpm import WebPM, apply_deadline, deadline_plan, filtered_documents
spec = importlib.util.spec_from_file_location("yeehe_memoq_backend", HERE/"backend.py")
backend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backend)

P, A, B, USER = [str(uuid4()) for _ in range(4)]
PROJECT = {"id": P, "name": "模拟项目"}
DEADLINE = "2026-12-02T18:00"


def test_native_resources_api_uses_saved_session_without_retrying_writes():
    requests = []
    def handle(req):
        requests.append(req)
        assert req.headers["Authorization"] == "MQS-API fixture-token"
        if req.method == "POST":
            return httpx.Response(401, json={"message":"expired"})
        return httpx.Response(200, json={"Id":17, "TargetSegment":"<seg>old</seg>"})
    service = backend.Service()
    service.mqs = backend.mq.MemoQClient({"username":"fixture","password":"fixture","base_url":"https://example.invalid"})
    service.mqs.client.close()
    service.mqs.client = httpx.Client(transport=httpx.MockTransport(handle))
    service.mqs.token = "fixture-token"
    path = "/tms/" + P + "/entries/17"
    result = service.api_request({"service":"resources","method":"GET","path":path})
    assert result["data"]["Id"] == 17
    with pytest.raises(ValueError, match="HTTP 401"):
        service.api_request({"service":"resources","method":"POST","path":path+"/update",
                             "body":{"TargetSegment":"<seg>new</seg>"}})
    assert len(requests) == 2
    with pytest.raises(ValueError, match="相对路径"):
        service.api_request({"service":"resources","path":"/../auth/login"})
    service.mqs.close()


def test_native_webpm_request_uses_authenticated_company_session(server):
    web, state = server
    service = backend.Service()
    service.web = web
    result = service.api_request({"service":"webpm","path":"/projects/"+P+"/translations"})
    assert A in result["data"]["documents"]
    assert state["logins"] == 1


@pytest.fixture
def server():
    state = {"writes": [], "gets": 0, "logins": 0, "fail": "", "timeout": False}
    def doc(key):
        return {"id": key, "name": key+".xlsx", "targetLanguage": "eng", "size": {"words":81},
                "trAssignment": {"assignmentType":"singleUser","assignedUser":USER,"role":"translator"},
                "r1Assignment": {"assignmentType":"singleUser","assignedUser":USER,"role":"reviewer1",
                                 "deadline":"2026-12-01T18:30:00Z"},
                "progress":{"words":{"translatorConfirmed":100, "reviewer1Confirmed":30}}}
    state["docs"] = {A:doc(A), B:doc(B)}
    def request(req):
        path = req.url.path
        if path == "/memoqweb/api/":
            return httpx.Response(401,headers={"set-cookie":"X-CSRF-TOKEN=mock; Path=/"})
        if path.endswith("/account/login"):
            state["logins"] += 1
            assert req.headers["X-CSRF-TOKEN"] == "mock"
            return httpx.Response(200,json={"accountInfo":{"isLoggedIn":True}})
        if path.endswith("/account/logout"):
            return httpx.Response(200)
        if path.endswith("/projects/active"):
            return httpx.Response(200,json=[{"projectGuid":P,"name":"模拟项目"}])
        if path.endswith("/translations"):
            state["gets"] += 1
            if state["fail"] == "expired":
                state["fail"] = ""
                return httpx.Response(401)
            if state["fail"] == "license":
                return httpx.Response(403,json={"errorInfo":{"errorCodeCode":"noLicense","errorParams":["PoolEmpty"]}})
            return httpx.Response(200,json={"documents":state["docs"],"users":{USER:{"id":USER,"fullName":"模拟审校员"}}})
        assert path.endswith("/assignment") and req.method == "POST"
        payload=json.loads(req.content)
        state["writes"].append(payload)
        for change in payload["docAssignmentChanges"]:
            key=change["documentOrDivisionIds"][0]["documentId"]
            assignment=change["assignmentChanges"][0]
            assert assignment["role"]=="reviewer1"
            if key != state.get("skip"):
                state["docs"][key]["r1Assignment"].update(assignment["assignment"])
        if state["timeout"]:
            raise httpx.ReadTimeout("模拟回执丢失")
        return httpx.Response(200,json=str(uuid4()))
    web = WebPM({"username":"模拟账号","password":"offline"})
    web.client.close()
    web.client = httpx.Client(base_url="https://example.invalid/memoqweb/",transport=httpx.MockTransport(request))
    yield web,state
    web.close()


def plan(web, ids=None):
    return deadline_plan(web,PROJECT,{"documentIds":ids or [A],"role":"reviewer1","deadline":DEADLINE})


def test_query_filters_by_role_local_date_and_pages(server):
    web,s=server
    s["fail"]="expired"
    docs=web.documents(P)
    assert s["logins"]==2
    assert filtered_documents(docs,{"dueDate":"2026-12-02","role":"reviewer1","user":"审校员","unfinished":True,"limit":1})["nextOffset"]==1
    assert filtered_documents(docs,{"role":"translator","unfinished":True})["total"]==0
    assert docs[0]["stages"]["reviewer1"]["deadline"]=="2026-12-02T02:30:00+08:00"
    s["fail"]="license"
    with pytest.raises(ValueError,match="许可证"):
        web.documents(P)
    assert s["logins"]==2


def test_change_reads_back_only_requested_document_even_when_reply_lost(server):
    web,s=server
    old=copy.deepcopy(s["docs"])
    preview=plan(web)
    assert not s["writes"]
    s["timeout"]=True
    result=apply_deadline(web,preview)
    assert result["verified"] and result["requestError"] and len(s["writes"])==1
    assert s["writes"][0]["docAssignmentChanges"]==[{
        "documentOrDivisionIds":[{"documentId":A}],"assignmentChanges":[{"role":"reviewer1","assignment":{
            "assignmentType":"singleUser","assignedUser":USER,"deadline":"2026-12-02T10:00:00.000Z"}}]}]
    assert s["docs"][B]==old[B] and s["docs"][A]["trAssignment"]==old[A]["trAssignment"]
    assert apply_deadline(web,plan(web))["verified"] and len(s["writes"])==1


def test_conflicting_or_partial_change_is_reported(server):
    web,s=server
    preview=plan(web,[A,B])
    s["docs"][B]["r1Assignment"]["deadline"]="2026-12-04T01:00:00Z"
    with pytest.raises(ValueError, match="已改变"):
        apply_deadline(web,preview)
    assert not s["writes"]
    s["skip"]=B
    result=apply_deadline(web,plan(web,[A,B]))
    assert not result["verified"]
    assert [i["status"] for i in result["items"]]==["已核实","不一致"]


def test_unknown_split_or_unassigned_document_cannot_be_changed(server):
    web,s=server
    with pytest.raises(ValueError):plan(web,[str(uuid4())])
    s["docs"][A]["divisions"]=[{}]
    with pytest.raises(ValueError):plan(web)
    s["docs"][A]["divisions"]=[]
    s["docs"][A]["r1Assignment"]={"assignmentType":"notDefined"}
    with pytest.raises(ValueError):plan(web)
    assert not s["writes"]


def test_confirmed_bindings_are_isolated_by_account_session_and_language(server, tmp_path, monkeypatch):
    web,s=server
    service=backend.Service()
    service.web=web
    account=["A"]
    monkeypatch.setenv("DSH_HOME",str(tmp_path))
    monkeypatch.setattr(service,"account",lambda:account[0])
    def call(op, args=None, owner=None, session="s1"):
        return service.dispatch(dict(op=op,args=args or {},account=owner,sessionId=session))
    p=call("projectPlan",{"projectId":P})
    call("bindProject",p,"A")
    assert call("context")["project"]==PROJECT and call("context",session="s2")["project"] is None
    call("bindResources",dict(project=PROJECT,source="zho-CN",target="eng",selected={"tb":[],"tm":[]}),"A")
    assert call("context")["resources"][0]["target"]=="eng"
    preview=call("deadlinePlan",{"role":"reviewer1","documentIds":[A],"deadline":DEADLINE})
    account[0]="B"
    assert call("context")["project"] is None
    with pytest.raises(ValueError,match="账号已切换"):call("changeDeadline",preview,"A")
    assert not s["writes"]

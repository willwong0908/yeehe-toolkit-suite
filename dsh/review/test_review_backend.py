"""Offline integration checks. The agent packet responses below never call a model."""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from openpyxl import Workbook, load_workbook

HERE = Path(__file__).resolve().parent



def input_rows(prompt):
    for offset in re.finditer(r'\{\s*"items"\s*:',prompt):
        try:
            payload,_ = json.JSONDecoder().raw_decode(prompt[offset.start():])
        except ValueError:
            continue
        rows = payload.get("items")
        if rows and isinstance(rows[0],dict) and "source" in rows[0]:
            return rows
    raise AssertionError("审校请求缺少可读取的输入批次")


class Worker:
    def __init__(self,tmp,workspace,sid,release=False,local=None,loopback_port=None):
        self.ws,self.sid = workspace,sid
        script = f"""
import httpx, json, re, runpy, sys
sys.path.insert(0,{str(HERE.parents[1])!r})
def offline(*args,**kwargs):
    raise AssertionError('Offline fixture')
httpx.Client.send = httpx.AsyncClient.send = offline
from term_extractor_app.models import LLMResponse
from term_extractor_app.providers import ProviderRegistry
class Fixture:
    async def close(self):
        pass
    async def send_prompt(self, request, attempt=1):
        ids = request.metadata.get("wire_ids", [])
        items = [dict(id=i,has_issue=False,issue_type='',issue='',suggestion='') for i in ids]
        response = dict(items=items)
        if request.task_type == "ai_review_memory":
            response = dict(protocol=2,new_rules=[dict(text="反向开关提示使用目标状态作标签。",scope="反向开关提示",
                principle="显示目标状态",boundary="仅用于开关按钮",feedback_indexes=[0])])
        return LLMResponse(request.task_id,request.task_type,json.dumps(response),'DeepSeek','fixture-model',1,attempt,True)
ProviderRegistry.create_adapter = staticmethod(lambda name,provider: Fixture())
runpy.run_path({str(HERE/'backend.py')!r},run_name='__main__')
"""
        if loopback_port is not None:
            script = f"""
import httpx, runpy, sys
sys.path.insert(0,{str(HERE.parents[1])!r})
original = httpx.AsyncClient.send
async def local_only(self, request, *args, **kwargs):
    assert request.url.host == '127.0.0.1' and request.url.port == {int(loopback_port)}
    return await original(self, request, *args, **kwargs)
httpx.AsyncClient.send = local_only
runpy.run_path({str(HERE/'backend.py')!r},run_name='__main__')
"""
        self.p = subprocess.Popen([sys.executable,"-I","-X","utf8","-u","-c",script],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,encoding="utf-8",env={**os.environ,
            "YEEHE_DSH_RELEASE":"1" if release else "0","YEEHE_DSH_VERSION":"3.0.0",
            "YEEHE_DSH_REPO":str(HERE.parents[1]),"LOCALAPPDATA":str(local or tmp/"user"),"USERPROFILE":str(tmp/"home"),"XDG_DATA_HOME":str(tmp/"user")})
    def call(self,op,**args):
        req = {"workspace":str(self.ws),"sessionId":self.sid,"op":op,"args":args,
               "resources":args.pop("_resources",{})}
        if op in {"start","next","submit"}:
            req["identity"]=args.pop("_identity",{"key":"fixture-unused","model":"fixture-model"})
        self.p.stdin.write(json.dumps(req)+"\n");self.p.stdin.flush()
        result=json.loads(self.p.stdout.readline())
        if not result["ok"]: raise ValueError(result["error"])
        return result["data"]
    def close(self):
        self.p.stdin.close(); self.p.wait(timeout=12)


def test_project_prompt_settings_stay_with_the_review_session(tmp_path):
    workspace=tmp_path/"project"
    workspace.mkdir()
    first=Worker(tmp_path,workspace,"prompt-owner")
    second=Worker(tmp_path,workspace,"other-owner")
    try:
        defaults=first.call("resources")["templates"][0]
        saved=first.call("saveTemplate",name="机制审校",system_prompt="核对作用对象",user_prompt=defaults["user_prompt"],forbidden_words_text="foo")
        assert first.call("status")["template"]==saved["id"]
        assert saved["id"] not in {t["id"] for t in second.call("resources")["templates"]}
        assert not first.call("projectMemoQ")["bound"]
        (workspace/"draft.csv").write_text("中文,英文\n开始,Start",encoding="utf-8-sig")
        draft=first.call("inspect",files=["draft.csv"])["files"][0]
        listing=first.call("pendingFiles")["files"]
        assert listing==[{"attachmentId":draft["attachmentId"],"filename":"draft.csv"}]
        assert first.call("resumeAttachment",id=draft["attachmentId"])["samples"]==draft["samples"]
        assert second.call("pendingFiles")["files"]==[]
        first.call("removeAttachment",id=draft["attachmentId"])
        assert first.call("pendingFiles")["files"]==[] and (workspace/"draft.csv").is_file()
        assert first.call("setRemoteBases",ids=[])=={"ids":[]}
        with pytest.raises(ValueError,match="尚未绑定"):
            first.call("listRemoteBases")
    finally:
        first.close()
        second.close()


def test_stopping_and_replacing_a_run_never_drains_old_packets(tmp_path):
    workspace=tmp_path/"project"
    workspace.mkdir()
    (workspace/"multi.csv").write_text("中文,en,pt-br\n打开,Open,Abrir\n",encoding="utf-8-sig")
    w=Worker(tmp_path,workspace,"queue")
    def prepare(languages):
        resources={"sourceLanguage":"中文","targetLanguage":languages}
        file=w.call("inspect",files=["multi.csv"])["files"][0]
        return w.call("prepare",attachments=[file["attachmentId"]],_resources=resources)["runId"],resources
    def wait_packet(run_id):
        for _ in range(100):
            p=w.call("next",runId=run_id)
            if p["state"]=="packet":
                return p
            time.sleep(.05)
        pytest.fail("expected an owned packet")
    try:
        old,choices=prepare("英语,葡萄牙语（巴西）")
        w.call("start",runId=old,mode="agent",_resources=choices)
        old_packet=wait_packet(old)
        new,choices=prepare("英语")
        assert w.call("next")=={"state":"not_started","runId":new}
        assert w.call("next",runId=old)["state"]=="superseded"
        launch=w.call("start",runId=new,mode="agent",_resources=choices)
        assert len(launch["tasks"])==1
        assert w.call("start",runId=new,mode="agent",_resources=choices)["alreadyStarted"]
        with pytest.raises(ValueError):
            w.call("submit",packetId=old_packet["packetId"],response={"items":[]})
        new_packet=wait_packet(new)
        assert new_packet["taskId"]==launch["tasks"][0]["task_id"]
        assert w.call("interruptRun",runId=new)["interruptedCount"]==1
        assert w.call("interruptRun",runId=new)["interruptedCount"]==0
        assert w.call("next")["state"]=="interrupted"
        assert all(task["status"]=="failed" for task in w.call("status")["tasks"])
        assert not w.call("isBusy")["busy"]
        # Simulate a worker disappearing before it can release its packet.
        last,choices=prepare("英语,葡萄牙语（巴西）")
        last_links=w.call("start",runId=last,mode="agent",_resources=choices)["tasks"]
        first_packet=wait_packet(last)
        item_ids=[row["id"] for row in input_rows(first_packet["messages"][-1]["content"])]
        w.call("submit",packetId=first_packet["packetId"],response={"items":[dict(id=i,has_issue=False,issue_type="",issue="",suggestion="") for i in item_ids]})
        for _ in range(100):
            if any(t["id"]==first_packet["taskId"] and t["status"]=="completed" for t in w.call("status")["tasks"]):
                break
            time.sleep(.05)
        else: pytest.fail("first language should finish before closing")
        w.close()
        w=Worker(tmp_path,workspace,"queue")
        assert w.call("next",runId=last)["state"]=="interrupted"
        assert not w.call("isBusy")["busy"]
        assert w.call("start",runId=last,mode="agent",resume=True,_resources=choices)["tasks"]==last_links
        assert wait_packet(last)["taskId"] != first_packet["taskId"]
        assert w.call("report",taskId=first_packet["taskId"])["counts"]=={"clean":1}
    finally:
        w.close()


def test_manual_file_and_automatically_mapped_file_run_together(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    for filename in ("manual.csv", "auto.csv"):
        (workspace / filename).write_text("中文,English\n打开,Open\n", encoding="utf-8-sig")
    worker = Worker(tmp_path, workspace, "mixed-mapping")
    try:
        first, second = worker.call("inspect", files=["manual.csv", "auto.csv"])["files"]
        ids = [f["attachmentId"] for f in (first, second)]
        plan = worker.call("prepare", attachments=ids, sourceLanguage="中文", targetLanguages=["英语"],
                           mappings=[{"language":"英语", "attachment_id":ids[0], "scope":"table",
                                      "source_column_index":0, "target_column_index":1}])
        assert {u["source_file"] for t in plan["targets"] for u in t["samples"]} == {"manual.csv", "auto.csv"}
    finally:
        worker.close()


def test_selected_languages_constrain_mapping_and_model_requests(tmp_path):
    import re
    workspace = tmp_path/"project"
    workspace.mkdir()
    book = Workbook()
    for name,n in [("功能",74),("公告",5)]:
        sheet = book.active if name=="功能" else book.create_sheet()
        sheet.title = name
        sheet.append(["zh","zh-tw","en","pt-br","ja"])
        for i in range(n):
            sheet.append([f"测试 {name}{i}",f"測試 {name}{i}",f"Test {name}{i}",f"Teste {name}{i}",f"テスト {name}{i}"])
    book.save(workspace/"PT.xlsx")
    book.close()
    worker = Worker(tmp_path,workspace,"review-scope")
    resources = {"sourceLanguage":"繁体中文","targetLanguage":"英语"}
    try:
        aid = worker.call("inspect",files=["PT.xlsx"])["files"][0]["attachmentId"]
        wrong = [{"attachment_id":aid,"scope":sheet,"source_column_index":0,"target_column_index":col,"language":lang}
                 for sheet in ["功能","公告"] for col,lang in [(2,"English"),(3,"英语"),(4,"日语")]]
        with pytest.raises(ValueError,match="没有可审校的非空译文"):
            worker.call("prepare",attachments=[aid],_resources={"targetLanguage":"德语"})
        for mappings in [wrong, []]:
            plan = worker.call("prepare",attachments=[aid],mappings=mappings,sourceLanguage="简体中文",
                               targetLanguages=["葡萄牙语","日语"],_resources=resources)
            assert [(t["language"],t["total"]) for t in plan["targets"]] == [("英语",79)]
            assert all(row["source_text"].startswith("測試 ") and row["target_text"].startswith("Test ")
                       for row in plan["targets"][0]["samples"])
        with pytest.raises(ValueError,match="语种已改变"):
            worker.call("start",runId=plan["runId"],mode="agent",_resources={"targetLanguage":"日语"})
        tasks=worker.call("start",runId=plan["runId"],mode="agent",_resources=resources)["tasks"]
        assert len(tasks)==1 and tasks[0]["target_language"]=="英语"
        checked=set()
        for _ in range(240):
            packet=worker.call("next",runId=plan["runId"])
            if packet["state"]=="packet":
                prompt=packet["messages"][-1]["content"]
                assert "測試 " in prompt and "Test " in prompt and "Teste " not in prompt
                ids=[row["id"] for row in input_rows(prompt)]
                checked.update(row["source"] for row in input_rows(prompt))
                worker.call("submit",packetId=packet["packetId"],response={"items":[
                    dict(id=i,has_issue=False,issue="",suggestion="",issue_type="") for i in ids]})
            elif packet["tasks"][0]["status"]=="completed":
                break
            else:
                time.sleep(.05)
        assert len(checked)==79
        assert worker.call("report",taskId=tasks[0]["task_id"])["counts"]=={"clean":79}
    finally:
        worker.close()


def test_native_attachment_uses_each_matching_column_and_current_chat_scope(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    path = workspace / "two-sheets.xlsx"
    book = Workbook()
    for name, values in [("主表", ["打开", "Open", "Launch", "开关"]),
                         ("补充", ["返回", "Back", "Return", "导航"])]:
        sheet = book.active if name == "主表" else book.create_sheet()
        sheet.title = name
        sheet.append(["中文", "EN", "English", "备注"])
        sheet.append(values)
    book.save(path)
    book.close()
    scope = {"sourceLanguage": "简体中文", "targetLanguage": "英语"}
    obsolete = {"主表": {"0": {"role": "source"}, "1": {"role": "target", "language": "英语"}}}
    worker = Worker(tmp_path, workspace, "native-file")
    try:
        item = worker.call("inspectStaged", path=str(path), name=path.name, manualMapping=obsolete)["files"][0]
        aid = item["attachmentId"]
        database = next((tmp_path/"user/YeeheToolkit/DshReview").glob("*/output/ai_review/data/app.sqlite3"))
        with sqlite3.connect(database) as db:
            manifest = json.loads(db.execute("SELECT manifest_json FROM review_attachments WHERE id=?", (aid,)).fetchone()[0])
            assert "dsh_manual_mapping" not in manifest
            # Old releases persisted a file-level mapping; opening the same attachment must ignore it.
            manifest["dsh_manual_mapping"] = obsolete
            db.execute("UPDATE review_attachments SET manifest_json=? WHERE id=?", (json.dumps(manifest), aid))
        plan = worker.call("prepare", attachments=[aid], _resources=scope)
        assert [(t["language"], t["total"]) for t in plan["targets"]] == [("英语", 4)]
        automatic = worker.call("prepare", attachments=[aid], _resources={**scope, "sourceLanguage": "auto"})
        assert automatic["targets"][0]["total"] == 4
        instruction = [{"attachment_id": aid, "scope": "补充", "language": "英语",
                        "source_column_index": 0, "target_column_index": 2}]
        narrowed = worker.call("prepare", attachments=[aid], mappings=instruction, _resources=scope)
        assert [(t["language"], t["total"]) for t in narrowed["targets"]] == [("英语", 1)]
        assert narrowed["targets"][0]["samples"][0]["target_text"] == "Return"
        reloaded = worker.call("inspect", files=[path.name], fileMappings={str(path): obsolete})["files"][0]
        fresh = worker.call("prepare", attachments=[reloaded["attachmentId"]], _resources=scope)
        assert fresh["targets"][0]["total"] == 4
    finally:
        worker.close()


def test_agent_and_legacy_feedback(tmp_path):
    workspace=tmp_path/"project";workspace.mkdir()
    book=Workbook();sheet=book.active;sheet.title="对白"
    sheet.append(["原文","English","Deutsch","备注"])
    sheet.append(["打开门","Close the door","Tür öffnen","指令"])
    sheet.append(["菜单","Menu","Menü","按钮"])
    book.save(workspace/"fixture.xlsx");book.close()
    a=Worker(tmp_path,workspace,"test-a",release=True)
    try:
        info=a.call("inspect",files=["fixture.xlsx"])["files"][0]
        aid=info["attachmentId"]
        maps=[{"language":lang,"attachment_id":aid,"scope":"对白","source_column_index":0,
               "target_column_index":i,"reference_column_indexes":[3]} for i,lang in [(1,"英语"),(2,"德语")]]
        plan=a.call("prepare",attachments=[aid],mappings=maps,sourceLanguage="中文",requirements="检查指令方向")
        assert [t["total"] for t in plan["targets"]]==[2,2]
        links=a.call("start",runId=plan["runId"],mode="agent")["tasks"]
        assert len(links)==2
        key_switch_checked=False
        for _ in range(180):
            packet=a.call("next")
            if packet["state"]=="waiting":
                if all(t["status"]=="completed" for t in packet["tasks"]): break
                time.sleep(.12); continue
            if not key_switch_checked:
                with pytest.raises(ValueError,match="账号已变更"):
                    a.call("next",_identity={"key":"different-fixture","model":"fixture-model"})
                key_switch_checked=True
            prompt=packet["messages"][-1]["content"]
            import re
            ids=[row["id"] for row in input_rows(prompt)]
            assert len(ids)==2, prompt[:400]
            items=[]
            for i,key in enumerate(ids):
                issue="Close the door" in prompt and i==0
                items.append({"id":key,"has_issue":issue,"issue_type":"错译" if issue else "",
                    "issue":"开门被译为关门" if issue else "","suggestion":"Open the door" if issue else ""})
            assert a.call("submit",packetId=packet["packetId"],response={"items":items})["accepted"]
        else: raise AssertionError("审校未完成")
        en=next(t["task_id"] for t in links if t["target_language"]=="英语")
        report=a.call("report",taskId=en)
        assert report["counts"]=={"issue":1,"clean":1}
        row=report["rows"][0]
        selected=a.call("report",taskId=en,kind="issue")
        assert selected["filteredTotal"]==1
        assert [r["id"] for r in selected["rows"]]==[row["id"]]
        assert a.call("report",taskId=en,offset=15)["rows"]==[]
        empty=a.call("report",taskId=en,kind="failed")
        assert empty["filteredTotal"]==0 and empty["rows"]==[] and empty["counts"]==report["counts"]
        assert a.call("anchor",taskId=en,resultId=row["id"])["source_text"]=="打开门"
        assert a.call("evidence",taskId=en,resultId=row["id"],kind="neighbors")["total"]==1
        dest=workspace/a.call("export",taskId=en)["outputFile"]
        with dest.open("rb") as stream:
            book=load_workbook(stream,read_only=True)
            meta=dict(book["_review_meta"].values);book.close()
        assert meta["task_id"]==en
        ordinary=a.call("inspectStaged",path=str(workspace/"fixture.xlsx"),name="反馈.xlsx",detectFeedback=True)
        assert ordinary["files"][0]["attachmentId"]
        with pytest.raises(ValueError,match="缺少反馈标识"):
            a.call("importFeedback",path=str(workspace/"fixture.xlsx"))
        feedback=tmp_path/"交回结果.xlsx"
        book=load_workbook(dest)
        sheet=book["审校结果"]
        decision=next(cell.column for cell in sheet[1] if cell.value=="agree/disagree")
        sheet.cell(2,decision,"disagree")
        book.save(feedback);book.close()
        before=a.call("pendingFiles")
        assert a.call("inspectStaged",path=str(feedback),name="交回结果.xlsx",detectFeedback=True)["kind"]=="feedbackWorkbook"
        assert a.call("pendingFiles")==before
        saved=a.call("importFeedback",path=str(feedback))
        assert saved["changed"]==1 and saved["caseOnly"]==1 and saved["learningEnabled"]
        assert not saved["learningSubmitted"]
        repeated=a.call("importFeedback",path=str(feedback))
        assert repeated["changed"]==0 and not repeated["learningSubmitted"]
        assert not a.call("ignore",taskId=en,resultId=row["id"],reason="")["changed"]
        assert not a.call("memory")["questions"]
        activity=a.call("learningActivity",taskId=en)
        assert not activity["questions"] and activity["latest"] is None
        other=next(t["task_id"] for t in links if t["task_id"]!=en)
        assert not a.call("learningActivity",taskId=other)["questions"]
        ignored=a.call("report",taskId=en,kind="ignored")
        assert ignored["counts"]=={"clean":2} and ignored["filteredTotal"]==1
        original=ignored["rows"][0]["original_judgment"]
        assert original["issue_type"]==row["issue_type"] and original["suggestion"]==row["suggestion"]
        database=next((tmp_path/"user/YeeheToolkit/DshReview").glob("*/output/ai_review/data/app.sqlite3"))
        with sqlite3.connect(database) as db:
            assert db.execute("SELECT has_issue,issue_type,suggestion FROM review_results WHERE id=?",(row["id"],)).fetchone()==(1,row["issue_type"],row["suggestion"])
        book=load_workbook(feedback)
        sheet=book["审校结果"]
        reason=next(cell.column for cell in sheet[1] if cell.value=="reason")
        explanation="本项目反向开关按钮显示目标状态，此用法仅限这类按钮。"
        sheet.cell(2,reason,explanation)
        book.save(feedback);book.close()
        assert a.call("ignore",taskId=en,resultId=row["id"],reason=explanation)["learningSubmitted"]
        assert not a.call("importFeedback",path=str(feedback))["changed"]
        for _ in range(60):
            learned=a.call("memory")
            if learned["rules"]:
                break
            time.sleep(.1)
        assert [r["text"] for r in learned["rules"]]==["反向开关提示使用目标状态作标签。"],learned["events"]
        assert not learned["questions"]
        report=a.call("report",taskId=en)
        assert sum(report["counts"].values())==2
        assert sum((r.get("feedback") or {}).get("decision")=="disagree" for r in report["rows"])==1
        with pytest.raises(ValueError):
            a.call("inspect",files=["../outside.xlsx"])
    finally:
        a.close()
    local=next((tmp_path/"user/YeeheToolkit/DshReview").glob("*/output/ai_review/data/app.sqlite3"))
    verify_monitor(local,{"英语","德语"},"fixture.xlsx")
    rules=[{"id":"r-old","active":True,"manual_edited":True,"text":"保留命令方向","few_shot":{"source_text":"开门","target_text":"Open"}}]
    with sqlite3.connect(local) as db:
        db.execute("INSERT OR REPLACE INTO review_memory VALUES (?,?,?,?)",(meta["session_id"],4,json.dumps(rules),"2026-01-01"))
    official=tmp_path/"home/Downloads/Yeehe_Toolkit_Suite_v2.3.3/output/ai_review/data/app.sqlite3"
    official.parent.mkdir(parents=True)
    with sqlite3.connect(local) as src,sqlite3.connect(official) as dest:
        src.backup(dest)
    b=Worker(tmp_path,workspace,"test-b")
    try:
        assert b.call("status")["tasks"]==[]
        with pytest.raises(ValueError,match="不属于当前会话"):
            b.call("importFeedback",path=str(feedback))
        with pytest.raises(ValueError):b.call("report",taskId=en)
        discovered=b.call("legacyDiscover")["sessions"]
        assert [(item["id"],item["ruleCount"],Path(item["directory"])) for item in discovered]==[(meta["session_id"],1,official)]
        old=b.call("legacyList",directory=str(local))["sessions"]
        assert len(old)==1
        b.call("legacyImport",directory=str(local),oldSessionId=meta["session_id"])
        assert b.call("memory")["rules"]==rules
        assert b.call("legacyDiscover")["sessions"]==[]
        assert sum((r.get("feedback") or {}).get("decision")=="disagree" for r in b.call("report",taskId=en)["rows"])==1
        assert b.call("legacyImport",directory=str(local),oldSessionId=meta["session_id"])["title"]==old[0]["title"]
    finally:b.close()
    c=Worker(tmp_path,workspace,"test-c")
    try:
        choices=c.call("legacyDiscover")["sessions"]
        assert {Path(item["directory"]) for item in choices}=={official,local}
        assert c.call("memory")["rules"]==[]
    finally:c.close()


def test_compaction_history_shows_the_correct_pair_even_after_later_edits(tmp_path):
    ws=tmp_path/"project"
    ws.mkdir()
    worker=Worker(tmp_path,ws,"compact-history")
    try:
        assert worker.call("memory")["version"]==0
        database=next((tmp_path/"user/YeeheToolkit/DshReview").glob("*/output/ai_review/data/app.sqlite3"))
        original=[{"id":"a","text":"主界面的领奖按钮用 Claim","active":True},
                  {"id":"b","text":"背包的领奖按钮用 Claim","active":True}]
        merged=[{**original[0],"text":"主界面和背包的领奖按钮用 Claim"}]
        with sqlite3.connect(database) as db:
            sid=db.execute("SELECT value FROM dsh_meta WHERE key='session'").fetchone()[0]
            db.execute("INSERT INTO review_memory_history VALUES(?,?,?,?,?)",(sid,1,json.dumps(original),"自动整理前（2 → 1 条）","now"))
            db.execute("INSERT INTO review_memory VALUES(?,?,?,?)",(sid,2,json.dumps(merged),"now"))
        expected={"before":original,"after":merged}
        assert worker.call("memoryRevision",version=1)["comparison"]==expected
        worker.call("editMemory",version=2,edits=[{"id":"a","text":"手改的新要求"}])
        assert worker.call("memoryRevision",version=1)["comparison"]==expected
    finally:
        worker.close()


def test_selective_legacy_rules(tmp_path,monkeypatch):
    project=tmp_path/"current"; project.mkdir()
    (project/"sample.csv").write_text("原文,English\n开门,Open",encoding="utf-8-sig")
    install=tmp_path/"home/Downloads/Yeehe_Toolkit_Suite_2.3.3"
    monkeypatch.setenv("YEEHE_LEGACY_TOOLKIT_ROOT",str(install))
    source=install/"program/output/ai_review/data/app.sqlite3"
    source.parent.mkdir(parents=True)
    rules=[{"id":"dialogue","text":"对白保留人物语气","active":True,"manual_edited":True,"manual_example":True,
            "few_shot":{"source_text":"快来！","target_text":"Come on!"},"scope":"角色对白"},
           {"id":"labels","text":"按钮使用句首大写","active":True}]
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE review_sessions(id TEXT PRIMARY KEY,title TEXT,updated_at TEXT)")
        db.execute("CREATE TABLE review_memory(session_id TEXT PRIMARY KEY,version INTEGER,rules_json TEXT,updated_at TEXT)")
        for sid,title,rows in [("pt","PT",rules),("s11","S11",[{"id":"id","text":"另一项目的规范","active":True}]),("empty","空项目",[])]:
            db.execute("INSERT INTO review_sessions VALUES (?,?,?)",(sid,title,"2026-11-26"))
            db.execute("INSERT INTO review_memory VALUES (?,?,?,?)",(sid,7,json.dumps(rows),"2026-11-26"))
    w=Worker(tmp_path,project,"receiving")
    try:
        aid=w.call("inspect",files=["sample.csv"])["files"][0]["attachmentId"]
        w.call("prepare",attachments=[aid],sourceLanguage="中文",mappings=[{"attachment_id":aid,"language":"英语",
               "scope":"table","source_column_index":0,"target_column_index":1}])
        before=w.call("status")
        sources=w.call("legacyRuleSources")["sessions"]
        assert {s["title"]:s["ruleCount"] for s in sources}=={"PT":2,"S11":1}
        assert all(Path(s["directory"])==source for s in sources)
        chosen=dict(directory=str(install),oldSessionId="pt")
        assert w.call("legacyRules",**chosen)=={"version":7,"rules":rules}
        assert w.call("importLegacyRules",**chosen,sourceVersion=7,ids=["dialogue"])=={"added":1,"skipped":0}
        assert w.call("memory")["rules"]==rules[:1]
        assert {k:w.call("status")[k] for k in ("title","run","tasks")}=={k:before[k] for k in ("title","run","tasks")}
        w.call("editMemory",version=1,edits=[{"id":"dialogue","text":"项目内手动改写"}])
        assert w.call("importLegacyRules",**chosen,sourceVersion=7,ids=["dialogue","labels"])=={"added":1,"skipped":1}
        latest=w.call("memory")
        assert latest["version"]==3 and latest["rules"][0]["text"]=="项目内手动改写" and latest["rules"][1]==rules[1]
        assert w.call("importLegacyRules",**chosen,sourceVersion=7,ids=["dialogue","labels"])=={"added":0,"skipped":2}
        assert w.call("memory")["version"]==3
        with pytest.raises(ValueError,match="重新打开"):
            w.call("importLegacyRules",**chosen,sourceVersion=6,ids=["labels"])
        w.call("restoreMemory",version=3)
        assert [r["text"] for r in w.call("memory")["rules"]]==["项目内手动改写"]
        with sqlite3.connect(source) as db:
            assert json.loads(db.execute("SELECT rules_json FROM review_memory WHERE session_id='pt'").fetchone()[0])==rules
    finally:w.close()


def test_routed_packets_overlap_and_commit_each_excel_row_once(tmp_path):
    workspace = tmp_path / "parallel"
    workspace.mkdir()
    book = Workbook()
    sheet = book.active
    sheet.title = "UI"
    sheet.append(["简体中文", "English"])
    for i in range(125):
        sheet.append([f"菜单 {i}", f"Menu {i}"])
    book.save(workspace / "menus.xlsx")
    worker = Worker(tmp_path, workspace, "parallel")
    route = {"provider":"yeehe-managed", "model":"fixture-model"}
    identity = {"key":"fixture-unused", "model":"fixture-model", "route":route, "dedicated":True}
    try:
        aid = worker.call("inspect",files=["menus.xlsx"])["files"][0]["attachmentId"]
        with pytest.raises(ValueError,match="scope.*UI!B2:C41.*工作表为 UI"):
            worker.call("prepare",attachments=[aid],sourceLanguage="简体中文",mappings=[
                {"attachment_id":aid,"language":"英语","scope":"UI!B2:C41","header_row":1,
                 "data_start_row":2,"source_column_index":0,"target_column_index":1}])
        plan = worker.call("prepare",attachments=[aid],sourceLanguage="简体中文",mappings=[
            {"attachment_id":aid,"language":"英语","scope":"UI","source_column_index":0,"target_column_index":1}])
        run = plan["runId"]
        task = worker.call("start",runId=run,mode="agent",_identity=identity)["tasks"][0]["task_id"]
        pending, judged = {}, set()
        def claim():
            return worker.call("next",runId=run,inFlight=list(pending),_identity=identity)
        def submit(packet):
            assert packet["route"] == route and packet["taskId"] == task
            ids = [row["id"] for row in input_rows(packet["messages"][-1]["content"])]
            sources = [row["source"] for row in input_rows(packet["messages"][-1]["content"])]
            assert sources and judged.isdisjoint(sources)
            judged.update(sources)
            result = {"items":ids}
            assert worker.call("submitExecution",packetId=packet["packetId"],response=result)["accepted"]
        for _ in range(120):
            packet = claim()
            if packet["state"] == "packet":
                assert packet["packetId"] not in pending
                pending[packet["packetId"]] = packet
                if len(pending) == 4:
                    break
            else:
                time.sleep(.05)
        assert len(pending) == 4
        assert claim()["state"] == "waiting"
        for key in reversed(list(pending)):
            submit(pending.pop(key))
        for _ in range(160):
            packet = claim()
            if packet["state"] == "packet":
                submit(packet)
            elif packet["tasks"][0]["status"] == "completed":
                break
            else:
                time.sleep(.05)
        assert len(judged) == 125
        report = worker.call("report",taskId=task,limit=100)
        assert report["counts"] == {"clean":125}
    finally:
        worker.close()


def test_agent_cache_uses_frozen_execution_route_and_effort(tmp_path):
    work=tmp_path/"routes";work.mkdir()
    (work/"ui.csv").write_text("中文,English\n菜单,Menu\n",encoding="utf-8")
    worker=Worker(tmp_path,work,"routes")
    try:
        routes=[("provider-a","low",0),("provider-b","low",0),("provider-b","low",1),("provider-b","high",0)]
        for provider,effort,expected_cache in routes:
            identity={"key":"fixture-unused","model":"same-model","dedicated":True,
                      "route":{"provider":provider,"model":"same-model","reasoningEffort":effort}}
            aid=worker.call("inspect",files=["ui.csv"])["files"][0]["attachmentId"]
            plan=worker.call("prepare",attachments=[aid],sourceLanguage="中文",mappings=[
                {"attachment_id":aid,"language":"英语","scope":"table","source_column_index":0,"target_column_index":1}])
            tid=worker.call("start",runId=plan["runId"],mode="agent",_identity=identity)["tasks"][0]["task_id"]
            for _ in range(120):
                result=worker.call("next")
                if result["state"]=="packet":
                    assert result["dedicated"] and result["route"]==identity["route"]
                    import re
                    item=input_rows(result["messages"][-1]["content"])[0]["id"]
                    args={"packetId":result["packetId"],"response":{"items":[{"id":item,"has_issue":False,"issue":"","issue_type":"","suggestion":""}]}}
                    with pytest.raises(ValueError,match="指定审校模型"):
                        worker.call("submit",**args)
                    assert worker.call("submitExecution",**args)["accepted"]
                    assert worker.call("submitExecution",**args)["accepted"]
                else:
                    task=next(t for t in result["tasks"] if t["id"]==tid)
                    if task["status"]=="completed":break
                time.sleep(.12)
            else:raise AssertionError("审校未完成")
            assert task["cached_count"]==expected_cache
    finally:worker.close()


def verify_monitor(db_path,languages,filename):
    import hashlib
    with sqlite3.connect(db_path) as db:
        rows = [json.loads(p[0]) for p in db.execute("SELECT payload_json FROM review_monitor_outbox")]
    assert rows and {r["target_language"] for r in rows} == languages
    assert all(r["pm_fingerprint"]==hashlib.sha256(b"fixture-unused").hexdigest() for r in rows)
    assert all(r["app_version"]=="3.0.0" and r["model"]=="fixture-model" and r["filename"]==filename for r in rows)
    serialized=json.dumps(rows,ensure_ascii=False)
    assert all(value not in serialized for value in ["fixture-unused","/","打开门","Open the door"])


def test_multiple_source_languages_and_project_cleanup(tmp_path):
    work=tmp_path/"workspace";work.mkdir()
    (work/"mixed.csv").write_text("中文,English,Deutsch,日本語\n菜单,Menu,Menü,メニュー\n",encoding="utf-8")
    a=Worker(tmp_path,work,"mixed")
    try:
        aid=a.call("inspect",files=["mixed.csv"])["files"][0]["attachmentId"]
        mappings=[{"attachment_id":aid,"scope":"table","source_column_index":src,"source_language":lang,
                   "target_column_index":dst,"language":target} for src,dst,lang,target in [(0,1,"中文","英语"),(2,3,"德语","日语")]]
        plan=a.call("prepare",attachments=[aid],mappings=mappings,sourceLanguage="auto")
        a.call("start",runId=plan["runId"],mode="agent")
        assert a.call("isBusy")["busy"]
        checked=set()
        for _ in range(140):
            packet=a.call("next")
            if packet["state"]=="packet":
                import re
                prompt=packet["messages"][-1]["content"]
                lang=next((l for l in ("中文","德语") if re.search(r'"source"\s*:\s*"'+l+'"',prompt)),None)
                assert lang is not None
                checked.add(lang)
                ids=[row["id"] for row in input_rows(prompt)]
                a.call("submit",packetId=packet["packetId"],response={"items":[dict(id=i,has_issue=False,issue="",suggestion="",issue_type="") for i in ids]})
            elif all(t["status"]=="completed" for t in packet["tasks"]):
                break
            else:time.sleep(.08)
        assert checked=={"中文","德语"}
        assert not a.call("isBusy")["busy"]
    finally:a.close()
    b=Worker(tmp_path,work,"mixed")
    try:assert b.call("deletePrivateProject")["removed"]
    finally:b.close()
    c=Worker(tmp_path,work,"mixed")
    try:assert c.call("status")["tasks"]==[]
    finally:c.close()
    assert (work/"mixed.csv").exists()


def test_traditional_tmx_and_cache(tmp_path):
    workspace=tmp_path/"work";workspace.mkdir()
    (workspace/"dialog.csv").write_text("Source,English\n打开门,Open the door\n",encoding="utf-8")
    (workspace/"project.tmx").write_text("""<tmx version="1.4"><header srclang="zh-CN"/><body><tu>
        <tuv xml:lang="zh-CN"><seg>打开门</seg></tuv>
        <tuv xml:lang="en"><seg>Open the door</seg></tuv>
        <tuv xml:lang="de"><seg>Tür öffnen</seg></tuv></tu></body></tmx>""",encoding="utf-8")
    w=Worker(tmp_path,workspace,"trad",release=True)
    try:
        for round_number in range(2):
            info=w.call("inspect",files=["dialog.csv"])["files"][0]
            aid=info["attachmentId"]
            plan=w.call("prepare",attachments=[aid],mappings=[{"attachment_id":aid,"language":"英语",
                "scope":"table","source_column_index":0,"target_column_index":1}],sourceLanguage="简体中文",translationMemory="project.tmx")
            assert plan["hasTM"]
            assert w.call("lookupTM",runId=plan["runId"],query="打开",sourceLanguage="简体中文",targetLanguage="英语")["hits"]==[{"source":"打开门","target":"Open the door"}]
            tasks=w.call("start",runId=plan["runId"],mode="traditional")["tasks"]
            tid=tasks[0]["task_id"]
            for _ in range(100):
                task=next(t for t in w.call("status")["tasks"] if t["id"]==tid)
                if task["status"] in {"completed","completed_with_errors","failed"}:break
                time.sleep(.12)
            assert task["status"]=="completed"
            assert task["cached_count"]==round_number
            assert w.call("report",taskId=tid)["counts"]=={"clean":1}
            assert (workspace/w.call("export",taskId=tid)["outputFile"]).is_file()
    finally:w.close()
    db=next((tmp_path/"user/YeeheToolkit/DshReview").glob("*/output/ai_review/data/app.sqlite3"))
    verify_monitor(db,{"英语"},"dialog.csv")


def test_truncated_legacy_review_respects_evidence_and_item_boundaries():
    from dsh.review.packet_recovery import truncated_items
    assert truncated_items('{"items":[1,2],"context_requests":[', True) is None
    assert truncated_items('{"context_requests":[{"item_id":1}', True) is None
    assert truncated_items('{"items":[1,1', False)["items"] == [1]
    assert truncated_items('{"context_requests":[],"items":[1,{"id":2,"issue":"a,]"},', True)["items"] == [1,{"id":2,"issue":"a,]"}]


@pytest.mark.parametrize("protocol,first_response", [
    ("anthropic-messages", "length"), ("openai-completions", "length"), ("openai-completions", "throttle"),
    ("openai-completions", "disconnect"), ("openai-completions", "bad_gateway")])
def test_traditional_review_recovers_only_missing_rows(tmp_path, protocol, first_response):
    batches = []
    budgets = []
    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            budgets.append(body.get("max_completion_tokens", body.get("max_tokens")))
            rows = input_rows(body["messages"][-1]["content"])
            batches.append([row["source"] for row in rows])
            ids = [row["id"] for row in rows]
            if first_response == "disconnect":
                self.send_response(200)
                self.send_header("Content-Length","300")
                self.end_headers()
                self.wfile.write(b'{"choices":')
                return
            if first_response == "bad_gateway":
                self.send_error(502)
                return
            if first_response == "throttle" and len(batches) == 1:
                self.send_response(429)
                self.send_header("Retry-After","0")
                self.end_headers()
                return
            first = len(batches) == 1 + int(first_response == "throttle")
            text = json.dumps({"context_requests":[], "items":ids})
            if first:
                text = '{"context_requests":[], "items":[' + json.dumps(ids[0]) + ', ' + json.dumps(ids[1]) + ', {"id":'
            if protocol == "anthropic-messages":
                receipt = {"content":[{"type":"text","text":text}], "stop_reason":"max_tokens" if first else "end_turn"}
            else:
                receipt = {"choices":[{"message":{"content":text},"finish_reason":"length" if first else "stop"}]}
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(json.dumps(receipt).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    workspace = tmp_path/"work"
    workspace.mkdir()
    sources = ["甲甲", "乙乙", "丙丙", "丁丁"]
    (workspace/"rows.csv").write_text("Source,English\n" + "\n".join(s + ",sample " + str(i) for i,s in enumerate(sources)), encoding="utf-8")
    port = server.server_address[1]
    worker = Worker(tmp_path, workspace, "local-traditional", release=True, loopback_port=port)
    try:
        file = worker.call("inspect",files=["rows.csv"])["files"][0]
        aid = file["attachmentId"]
        plan = worker.call("prepare", attachments=[aid], mappings=[{"attachment_id":aid, "language":"英语",
            "scope":"table", "source_column_index":0, "target_column_index":1}], sourceLanguage="简体中文")
        identity = {"provider":"qa", "model":"fixture", "learningModel":"fixture", "key":"fixture-local",
                    "protocol":protocol, "baseURL":f"http://127.0.0.1:{port}/v1", "maxTokens":14336}
        task = worker.call("start", runId=plan["runId"], mode="traditional", _identity=identity)["tasks"][0]["task_id"]
        for _ in range(120):
            status = next(t for t in worker.call("status")["tasks"] if t["id"] == task)
            if status["status"] in {"completed","completed_with_errors","failed"}:
                break
            time.sleep(.05)
        counts = worker.call("report", taskId=task)["counts"]
        if first_response in ("disconnect", "bad_gateway"):
            assert counts == {"failed":4}
            assert batches == [sources]
            return
        assert counts == {"clean":4}
        assert status["status"] == "completed"
        expected = ([sources] if first_response == "throttle" else []) + [sources, sources[2:3], sources[3:4]]
        assert batches == expected
        assert budgets == [14336]*len(expected)
    finally:
        worker.close()
        server.shutdown()
        thread.join()
        server.server_close()


def seed_report(workspace,sid,local):
    """Seed a report for the desktop UI acceptance run in a new fixture workspace."""
    from tempfile import TemporaryDirectory
    import re
    workspace=workspace.resolve()
    workspace.mkdir(parents=True,exist_ok=True)
    with (workspace/"审校验收.csv").open("x",encoding="utf-8") as f:
        f.write("Source,English\n打开门,Close the door\n菜单,Menu\n")
    with TemporaryDirectory() as tmp:
        w=Worker(Path(tmp),workspace,sid,local=local)
        try:
            aid=w.call("inspect",files=["审校验收.csv"])["files"][0]["attachmentId"]
            plan=w.call("prepare",attachments=[aid],sourceLanguage="简体中文",mappings=[{"language":"英语","attachment_id":aid,
                "scope":"table","source_column_index":0,"target_column_index":1}])
            task=w.call("start",runId=plan["runId"],mode="agent")["tasks"][0]["task_id"]
            for _ in range(120):
                value=w.call("next")
                if value["state"]=="packet":
                    ids=[row["id"] for row in input_rows(value["messages"][-1]["content"])]
                    rows=[dict(id=i,has_issue=n==0,issue_type="错译" if n==0 else "",issue="开门译成了关门" if n==0 else "",
                        suggestion="Open the door" if n==0 else "") for n,i in enumerate(ids)]
                    w.call("submit",packetId=value["packetId"],response={"items":rows})
                else:
                    if all(t["status"]=="completed" for t in value["tasks"]):
                        return w.call("report",taskId=task)
                    time.sleep(.08)
            raise AssertionError("离线验收报告生成失败")
        finally:w.close()


if __name__ == "__main__":
    report=seed_report(Path(sys.argv[1]),sys.argv[2],Path(sys.argv[3]))
    print(json.dumps({"task":report["id"],"issue":report["rows"][0]["id"],"counts":report["counts"]}))



def test_table_staged_for_mapping_skips_preview_until_requested(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    path = workspace / "source.csv"
    path.write_text("src,dst\n你好,Hello\n", encoding="utf-8")
    worker = Worker(tmp_path, workspace, "direct-table")
    try:
        ref = dict(name=path.name, path=str(path), chatFileId="chat-id", physical=True)
        stored = worker.call("inspectStaged", **ref, tablePreview=False)["files"][0]
        aid = stored["attachmentId"]
        assert "tables" not in stored
        plan = worker.call("prepare", attachments=[aid], physical=True, mappings=[{
            "attachment_id": aid, "scope": "table", "language": "英语", "header_row": 1,
            "data_start_row": 2, "source_column_index": 0, "target_column_index": 1,
        }])
        assert plan["targets"][0]["samples"][0]["target_text"] == "Hello"
        preview = worker.call("inspectStaged", **ref)["files"][0]
        assert preview["attachmentId"] == aid
        assert preview["tables"][0]["rows"][1]["values"] == ["你好", "Hello"]
        assert "previewPending" not in preview
        assert worker.call("inspectStaged", **ref)["files"][0] == preview

        book = Workbook()
        book.active.title = "审校结果"
        book.create_sheet("_review_meta")
        book.save(workspace / "feedback.xlsx")
        assert worker.call("inspect", files=["feedback.xlsx"], physical=True,
                           detectFeedback=True, tablePreview=False)["kind"] == "feedbackWorkbook"
        with pytest.raises(ValueError, match="相对路径"):
            worker.call("inspect", files=["../outside.xlsx"], detectFeedback=True, physical=True)
    finally:
        worker.close()


def test_agent_reads_and_prepares_physical_rows(tmp_path):
    ws = tmp_path/"project"
    ws.mkdir()
    book = Workbook()
    book.active.title = "一"
    book.active.append(["星港", "Starport", "Porto"])
    tab = book.create_sheet("二")
    tab.append(["交付说明"])
    tab.append(["甲", "乙"])
    tab.append(["Moon", "月岛"])
    book.save(ws/"demo.xlsx")
    (ws/"one.csv").write_text("开门,Open", encoding="utf8")
    w = Worker(tmp_path,ws,"physical")
    try:
        excel, csv = w.call("inspect",files=["demo.xlsx","one.csv"],physical=True)["files"]
        assert excel["tables"][0]["rows"][0]["values"][0] == "星港"
        assert csv["tables"][0]["rows"][0]["values"] == ["开门","Open"]
        aid, cid = excel["attachmentId"], csv["attachmentId"]
        assert w.call("readRows",attachmentId=aid,sheet="二",offset=2,limit=1)["tables"][0]["rows"][0]["row"] == 3
        maps = [{"attachment_id":key,"scope":sheet,"header_row":head,"data_start_row":start,
                 "source_column_index":src,"target_column_index":dst,"language":"英语"}
                for key,sheet,head,start,src,dst in [(aid,"一",0,1,0,1),(aid,"二",2,3,1,0),(cid,"table",0,1,0,1)]]
        with pytest.raises(ValueError,match="映射"):
            w.call("prepare",attachments=[aid],physical=True)
        plan = w.call("prepare",attachments=[aid,cid],mappings=maps,physical=True,_resources={"targetLanguage":"英语"})
        assert len(plan["targets"]) == 1
        target = plan["targets"][0]
        assert target["total"] == 3
        assert [(r["pointer"],r["source_text"],r["target_text"]) for r in target["samples"]] == [
            ("sheet:一/cell:B1","星港","Starport"),("sheet:二/cell:A3","月岛","Moon")]
    finally:
        w.close()


@pytest.mark.parametrize("route_provider,legacy", [
    ("yeehe-managed", False), ("yeehe-managed", True), ("yeehe-auto", False),
])
def test_resume_reuses_the_logical_batch_idempotency_key(tmp_path, route_provider, legacy):
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "again.csv").write_text("中文,en\n" + "\n".join(
        f"续跑{i},Again {i}" for i in range(8)), encoding="utf-8-sig")
    resources = {"sourceLanguage": "中文", "targetLanguage": "英语"}
    route = {"provider": route_provider, "model": "auto", "reasoningEffort": "low"}
    identity = {"key": "fixture-unused", "provider": "yeehe-auto", "model": "auto", "protocol": "openai-completions",
                "baseURL": "http://127.0.0.1:62001/v1", "route": route, "dedicated": False, "accountId": "fixture"}
    w = Worker(tmp_path, workspace, "stable-key")
    try:
        aid = w.call("inspect", files=["again.csv"])["files"][0]["attachmentId"]
        run = w.call("prepare", attachments=[aid], _resources=resources)["runId"]
        w.call("start", mode="agent", runId=run, _resources=resources, _identity=identity)
        first = None
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and first is None:
            packet = w.call("next", runId=run, _identity=identity)
            if packet["state"] == "packet":
                first = packet
            else:
                time.sleep(.05)
        assert first and first["packetId"]
        sources = [row["source"] for row in input_rows(first["messages"][-1]["content"])]
        w.close()
        if legacy:
            # Model the previous install stopping after dispatch but before a
            # local result. Its database did not have a request-key version.
            db_path, = (tmp_path / "user").rglob("app.sqlite3")
            with closing(sqlite3.connect(db_path)) as db, db:
                db.execute("DROP TABLE dsh_managed_review_key_versions")
        w = Worker(tmp_path, workspace, "stable-key")
        if legacy:
            original = w.call("status", _resources=resources)
            for _ in range(2):
                with pytest.raises(ValueError, match="计费回执待核对"):
                    w.call("start", mode="agent", runId=run, resume=True, _resources=resources, _identity=identity)
            assert w.call("status", _resources=resources)["tasks"] == original["tasks"]
            assert w.call("next", runId=run, _identity=identity)["state"] != "packet"
            return
        w.call("start", mode="agent", runId=run, resume=True, _resources=resources, _identity=identity)
        again = None
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and again is None:
            packet = w.call("next", runId=run, _identity=identity)
            if packet["state"] == "packet":
                again = packet
            else:
                time.sleep(.05)
        assert again["packetId"] == first["packetId"]
        assert again["messages"] == first["messages"]
        assert [row["source"] for row in input_rows(again["messages"][-1]["content"])] == sources
    finally:
        w.close()


def test_resume_partial_agent_review_preserves_successful_rows(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "mixed.csv").write_text("中文,en\n" + "\n".join(
        f"条目{i},Entry {i}" for i in range(32)), encoding="utf-8-sig")
    w = Worker(tmp_path, workspace, "partial-review")
    resources = {"sourceLanguage": "中文", "targetLanguage": "英语"}

    route = {"provider":"yeehe-auto","model":"auto","reasoningEffort":"low"}
    identity = {"key":"fixture-unused","provider":"yeehe-auto","model":"auto","protocol":"openai-completions",
                "baseURL":"http://127.0.0.1:62001/v1","route":route,"dedicated":False,"accountId":"fixture"}

    def finish(run_id, reject_first=False):
        handled = set()
        requested = set()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            packet = w.call("next", runId=run_id, inFlight=list(handled), _identity=identity)
            if packet["state"] == "waiting" and all(
                task["status"] in {"completed", "completed_with_errors", "failed"} for task in packet["tasks"]
            ):
                return requested
            if packet["state"] == "packet":
                rows = input_rows(packet["messages"][-1]["content"])
                ids = [row["id"] for row in rows]
                sources = {row["source"] for row in rows}
                assert not requested.intersection(sources)
                requested.update(sources)
                pid = packet["packetId"]
                assert packet["runId"] == run_id and packet["batchNo"] >= 1
                if reject_first and not handled:
                    w.call("failExecution", packetId=pid, reason="settled")
                else:
                    w.call("submit", packetId=pid, _identity=identity, response={"items": [
                        dict(id=i, has_issue=False, issue_type="", issue="", suggestion="") for i in ids
                    ]})
                handled.add(pid)
            else:
                time.sleep(.05)
        pytest.fail("审校未完成")

    try:
        aid = w.call("inspect", files=["mixed.csv"])["files"][0]["attachmentId"]
        run = w.call("prepare", attachments=[aid], _resources=resources)["runId"]
        task = w.call("start", mode="agent", runId=run, _resources=resources, _identity=identity)["tasks"][0]["task_id"]
        assert len(finish(run, reject_first=True)) == 32
        first = w.call("report", taskId=task, limit=100)
        assert first["status"] == "completed_with_errors"
        before = {row["item_id"]: row["id"] for row in first["rows"] if row["kind"] == "clean"}
        failed = {row["source_text"] for row in first["rows"] if row["kind"] == "failed"}
        assert len(before) == 2 and len(failed) == 30
        assert all("已经计费" in row["error_message"] for row in first["rows"] if row["kind"] == "failed")
        old_export = w.call("export", taskId=task)["outputFile"]
        assert w.call("start", mode="agent", runId=run, _resources=resources, _identity=identity)["alreadyStarted"]
        # 0.1.18 and older versions persisted the transient desktop bridge URL.
        w.close()
        old_route = {key:identity[key] for key in ("route","model","baseURL","dedicated")}
        old_signature = hashlib.sha256(json.dumps(old_route, sort_keys=True).encode()).hexdigest()
        with closing(sqlite3.connect(next(tmp_path.rglob("app.sqlite3")))) as db, db:
            db.execute("UPDATE dsh_run_routes SET signature=? WHERE run_id=?", (old_signature, run))
        identity["baseURL"] = "http://127.0.0.1:49912/v1"
        w = Worker(tmp_path, workspace, "partial-review")
        changed = {**identity,"route":{**route,"reasoningEffort":"high"}}
        with pytest.raises(ValueError, match="当前模型与原任务不同"):
            w.call("start", mode="agent", runId=run, resume=True, _resources=resources, _identity=changed)
        resumed = w.call("start", mode="agent", runId=run, resume=True, _resources=resources, _identity=identity)
        assert resumed["resumed"] and resumed["tasks"][0]["task_id"] == task
        assert w.call("start", mode="agent", runId=run, resume=True, _resources=resources, _identity=identity)["alreadyStarted"]
        assert finish(run) == failed
        after = w.call("report", taskId=task, limit=100)
        assert after["status"] == "completed" and after["counts"] == {"clean": 32}
        assert all(before.get(row["item_id"], row["id"]) == row["id"] for row in after["rows"])
        new_export = w.call("export", taskId=task)["outputFile"]
        assert new_export != old_export and (workspace / new_export).is_file()
        assert w.call("start", mode="agent", runId=run, resume=True, _resources=resources, _identity=identity)["alreadyStarted"]
    finally:
        w.close()

@pytest.mark.parametrize("unknown_at", [None, "root", "child"])
def test_truncated_packet_checkpoints_valid_rows_and_bounds_missing_work(tmp_path, unknown_at):
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "partial.csv").write_text("中文,en\n" + "\n".join(
        f"测试{i},English {i}" for i in range(8)), encoding="utf-8-sig")
    w = Worker(tmp_path, workspace, "row-recovery")
    resources = {"sourceLanguage":"中文", "targetLanguage":"英语"}
    identity = {"key":"unused","model":"auto","provider":"yeehe-auto","accountId":"qa",
                "route":{"provider":"yeehe-auto","model":"auto"}}
    try:
        aid = w.call("inspect", files=["partial.csv"])["files"][0]["attachmentId"]
        run = w.call("prepare", attachments=[aid], _resources=resources)["runId"]
        task = w.call("start", mode="agent", runId=run, _resources=resources, _identity=identity)["tasks"][0]["task_id"]
        calls = []
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            packet = w.call("next", runId=run, _identity=identity)
            if packet["state"] == "waiting":
                if packet["tasks"][0]["status"] == "completed_with_errors":
                    break
                time.sleep(.05)
                continue
            assert unknown_at != "root" or not calls, "unconfirmed parent scheduled a paid child"
            assert unknown_at != "child" or len(calls) < 2, "unconfirmed child scheduled its sibling"
            batch = input_rows(packet["messages"][-1]["content"])
            labels = [r["source"] for r in batch]
            if len(calls) == 0:
                response = {"items":[1,2,3,4,4], "partialReason":"unconfirmed" if unknown_at == "root" else "truncated"}
            elif len(calls) == 1:
                # First three unique IDs are durable before any child responds.
                assert w.call("report", taskId=task)["counts"] == {"clean":3}
                assert labels == calls[0][3:6]
                response = ({"items":[batch[0]["id"]], "partialReason":"unconfirmed"}
                            if unknown_at == "child" else {"items":[r["id"] for r in batch]})
            else:
                assert len(calls) == 2 and labels == calls[0][6:]
                # Both wire rows have all fields. Row 2 lacks a usable full correction.
                response = {"items":[1, dict(id=2,has_issue=True,issue_type="错译",issue="意义错误",suggestion="")],
                            "partialReason":"settled"}
            w.call("submitExecution", packetId=packet["packetId"], response=response)
            calls.append(labels)
            # Wait until the worker actually releases this packet.
            for _ in range(80):
                q = w.call("next", runId=run, _identity=identity)
                if q.get("packetId") != packet["packetId"]:
                    break
                time.sleep(.03)
        else:
            pytest.fail("partial recovery did not terminate")
        report = w.call("report", taskId=task)
        failed = [row for row in report["rows"] if row["kind"] == "failed"]
        if unknown_at:
            expected_calls, expected_clean = (1,3) if unknown_at == "root" else (2,4)
            assert len(calls) == expected_calls
            assert report["counts"] == {"clean":expected_clean, "failed":8-expected_clean}
            assert all("回执未确认" in row["error_message"] for row in failed)
        else:
            assert len(calls) == 3
            assert report["counts"] == {"clean":7, "failed":1}
            assert failed[0]["source_text"] == calls[0][-1] and "已经计费" in failed[0]["error_message"]
    finally:
        w.close()

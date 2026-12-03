import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

from conftest import complete_review

import pytest
from openpyxl import Workbook,load_workbook

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import classic
spec=importlib.util.spec_from_file_location("preprocessing_backend",HERE/"backend.py")
worker=importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


def test_multi_format_agent_and_project_tag_learning(tmp_path,monkeypatch):
    root=tmp_path/"project"
    root.mkdir()
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"user"))
    (root/"items.csv").write_text('编号,原文\rA,"星蚀门 [星键#24]\n连接远端"\rB,点击进入\r',encoding="utf-8-sig")
    (root/"units.xlf").write_text('<xliff version="2.0" xmlns="urn:oasis:names:tc:xliff:document:2.0"><file id="F"><unit id="u"><segment id="U-9"><source>星蚀门</source></segment></unit></file></xliff>',encoding="utf8")
    def call(op,session="test",**args):
        return worker.dispatch(dict(workspace=str(root),sessionId=session,op=op,**args))
    metadata=call("inspect_source",path=".")
    assert {x["path"] for x in metadata["files"]}=={"items.csv","units.xlf"}
    task=call("preview",file="items.csv")["taskId"]
    call("confirm",taskId=task,scope="提取机关名，并识别项目标记")
    assert call("batch",taskId=task)["rows"][0]["row"]==2
    pattern=r"\[星键#\d+\]"
    result=call("tag_learn",taskId=task,name="星键标记",elementType="bracket",pattern=pattern,examples=[{"text":"[星键#24]","row":2}])
    assert result["added"]==1
    assert any(x["pattern"]==pattern for x in call("tag_library")["rules"])
    assert not any(x["pattern"]==pattern for x in call("tag_library",session="other")["rules"])
    with pytest.raises(ValueError):call("tag_learn",taskId=task,name="无效",elementType="brace",pattern="unused",examples=[{"text":"{foo}","row":3}])
    result = complete_review(call, call("advance",taskId=task,offset=0,terms=[{"term":"星蚀门","row":2}]))
    assert result["termCount"]==1
    task=call("preview",file="units.xlf")["taskId"]
    call("confirm",taskId=task,scope="机关名")
    page=call("batch",taskId=task)
    result = complete_review(call, call("advance",taskId=task,offset=0,terms=[{"row":page["rows"][0]["row"],"term":"星蚀门"}]))
    book=load_workbook(root/result["outputFile"],read_only=True)
    assert list(book["来源"].values)[1][-1]=="U-9"
    book.close()
    assert call("classic_status")["status"]=="empty" and call("status")["taskId"]==task
    historical=call("history")["items"]
    assert len(historical)==2 and all((root/r["outputFile"]).exists() for r in historical)
    assert call("history",session="other")["items"]==[]
    assert call("status",taskId=historical[0]["taskId"])["outputFile"]==historical[0]["outputFile"]


def test_archived_classic_job_reopens_by_its_own_id(tmp_path):
    root=tmp_path/"store";root.mkdir()
    first,second=uuid4().hex,uuid4().hex
    with classic.closing(classic.db_open(root)) as db, db:
        classic.write(db,dict(job=first,status="finished",input={"input_files":["first.csv"]},outputFile="first.xlsx",total=1))
        classic.write(db,dict(job=second,status="finished",input={"input_files":["second.csv"]},outputFile="second.xlsx",total=2))
    assert classic.read_status(root,first)["outputFile"]=="first.xlsx"
    assert classic.read_status(root)["outputFile"]=="second.xlsx"
    assert classic.read_status(root,second)["file"]=="second.csv"
    with pytest.raises(ValueError):classic.read_status(root,uuid4().hex)


def test_classic_worker_exports_local_nontrans(tmp_path,monkeypatch):
    # This fixture contains no tag candidates. Any unexpected model call fails.
    from term_extractor_app import storage
    from term_extractor_app.providers import ProviderRegistry
    from term_extractor_app import recovery_supervisor
    monkeypatch.setattr(ProviderRegistry,"create_adapter",lambda *a,**k: (_ for _ in ()).throw(AssertionError("unexpected live model call")))
    monkeypatch.setattr(recovery_supervisor,"request_terminal_recovery_sync",lambda *a,**k: None)
    monkeypatch.setattr(storage,"get_app_root",storage.get_app_root)
    monkeypatch.setenv("YEEHE_NONTRANS_PROJECT_LIBRARY","")
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"user"))
    workspace=tmp_path/"project";workspace.mkdir()
    book=Workbook();book.active.append(["原文","说明"]);book.active.append(["普通文字","界面"]);book.save(workspace/"Case.xlsx");book.close()
    root=tmp_path/"task";root.mkdir()
    item=classic.mapped_input(workspace,dict(path="Case.xlsx",mode="nontrans",headers=["原文"]))
    job=uuid4().hex
    current=dict(status="running",job=job,started=0,mode="nontrans",workspace=str(workspace),scope="",stop=False,input=item.to_dict())
    with classic.closing(classic.db_open(root)) as db,db:classic.write(db,current)
    classic.worker(dict(root=str(root),job=job,identity={"key":"test-fixture-only","model":"fixture"},resume=False))
    result=classic.read_status(root)
    assert result["status"]=="finished", result
    opened=[]
    monkeypatch.setattr("term_extractor_app.open_utils.open_path", opened.append)
    assert classic.dispatch({"op":"classic_open", "job":job},workspace,root)=={"opened":True}
    assert opened==[workspace/result["outputFile"]]
    out=load_workbook(workspace/result["outputFile"],read_only=True)
    assert out.sheetnames and len(list(out.active.values))>=1
    out.close()
    assert b"test-fixture-only" not in (root/"classic.sqlite").read_bytes()


def test_physical_rows_shared_by_term_and_tag_workflows(tmp_path, monkeypatch):
    from term_extractor_app.core import read_source_records
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path/"state"))
    root = tmp_path/"project"
    root.mkdir()
    path = root/"game.xlsx"
    book = Workbook()
    book.active.title = "开场"
    book.active.append(["前往星港 {city}", "Go to {city}"])
    tab = book.create_sheet("次章")
    tab.append(["本周交付说明"])
    tab.append(["甲", "乙"])
    tab.append(["不要提取", "月岛 <b>"])
    book.save(path)
    layouts = {"开场": {"headerRow":0,"dataStartRow":1,"columns":["A"]},
               "次章": {"headerRow":2,"dataStartRow":3,"columns":["B"]}}
    def call(op, **args):
        return worker.dispatch(dict(workspace=str(root),sessionId="rows",op=op,**args))
    for sheet, layout in layouts.items():
        first = layout["dataStartRow"]
        contents = call("read_rows",file=path.name,sheet=sheet,offset=first-1,limit=1)
        assert contents["rows"][0]["row"] == first
        task = call("preview",file=path.name,sheet=sheet,column=layout["columns"][0],
                    headerRow=layout["headerRow"],dataStartRow=first)
        call("confirm",taskId=task["taskId"],scope="收录地名和标记")
        rows = call("batch",taskId=task["taskId"])["rows"]
        assert [r["row"] for r in rows] == [first]
        term = "星港" if first == 1 else "月岛"
        pending = call("advance",taskId=task["taskId"],offset=0,terms=[{"term":term,"row":first,"category":"地名"}])
        receipt = complete_review(call,pending)
        with open(root/receipt["outputFile"],"rb") as handle:
            out = load_workbook(handle,read_only=True)
            source = list(out["来源"].values)[1]
            assert first in source and term in source
            out.close()
    config = classic.mapped_input(root, {"files":[{"path":path.name,"layouts":layouts}],"mode":"nontrans"})
    records,_ = read_source_records(str(root),"excel","",input_files=config.input_files,file_layouts=config.file_layouts)
    assert [(r.row_index,r.text) for r in records] == [(1,"前往星港 {city}"),(3,"月岛 <b>")]

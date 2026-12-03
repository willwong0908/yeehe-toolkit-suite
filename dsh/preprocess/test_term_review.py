import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from openpyxl import Workbook, load_workbook

import backend
import classic
import classic_term_review
import term_review


def answer(rows, changes=(), checked=None):
    decisions = []
    for change in changes:
        decision = {"id": change["id"], "term": change["term"], "quote": change["term"]}
        if change["op"] == "remove":
            decision["exclude"] = True
        else:
            decision["category"] = change["category"]
        decisions.append(decision)
    value = {"checked": [r["id"] for r in rows] if checked is None else checked, "decisions": decisions}
    return {"choices":[{"finish_reason":"stop","message":{"content":json.dumps(value)}}],
            "usage":{"prompt_tokens":31,"completion_tokens":11,"total_tokens":42}}


def test_amber_compass_admission_is_derived_from_final_category():
    row = {"id":12,"source":"获得琥珀罗盘后，可在背包中查看这件道具。","context":"类型=任务奖励",
           "initial":{},"verify":["琥珀罗盘"]}
    # Actual failure from the initial paired run: a requested addition was put under kept.
    old = {"checked":[12],"changes":[],"kept":[{"id":12,"term":"琥珀罗盘",
           "reason":"原文明确为道具专名，初提为空应补，但本行 verify 要求处理；已在 changes 外说明：应 add"}]}
    def parse(value):
        result = {"choices":[{"finish_reason":"stop","message":{"content":json.dumps(value)}}]}
        return term_review.parse(result, [row])
    decision = {"id":12,"term":"琥珀罗盘","category":"道具","quote":"在背包中查看这件道具"}
    excluded = {"id":12,"term":"琥珀罗盘","exclude":True,"quote":"琥珀罗盘"}
    with pytest.raises(ValueError):
        parse(old)
    for invalid in ([], [decision, excluded], [{**decision, "exclude":True}],
                    [{**decision, "quote":"并未出现在原文的证据"}], [{**excluded, "exclude":"应补入"}]):
        with pytest.raises(ValueError):
            parse({"checked":[12],"decisions":invalid})
    result = {"checked":[12],"decisions":[decision]}
    with pytest.raises(ValueError,match="已提取"):
        parse(result)
    row["initial"]["琥珀罗盘"] = "地点"
    assert parse(result)[0][:5] == (12,"reclassify","琥珀罗盘","地点","道具")
    row["initial"]["琥珀罗盘"] = "道具"
    assert parse(result) == []
    assert parse({"checked":[12],"decisions":[excluded]})[0][:5] == (12,"remove","琥珀罗盘","道具","")


def test_legacy_focused_setting_reviews_all_deliverable_candidates():
    data = [(i, f"获得道具{i}号，然后打开列表。", "", {}, 1, "表一") for i in range(1,101)]
    data[0] = (1,"获得星钥匙。","",{"星钥匙":"道具"},1,"表一")
    data[1] = (2,"使用星钥匙。","",{"星钥匙":"道具"},1,"表一")
    data[97] = (98,"获得星钥匙后请打开列表。","",{},1,"表一")
    with closing(sqlite3.connect(":memory:")) as db:
        stats = term_review.plan(db,data,"focused")
        assert stats["planned"] == stats["total"] == 2
        first = term_review.page(db)
        assert [r["id"] for r in first] == [1,2]
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(term_review,"model_call",lambda *_: answer(first))
            term_review.run_page(db,stats,"道具",{"model":"mock"})
        assert stats["checked"] == 2 and stats["added"] == 0


def test_changed_model_reviews_only_unfinished_rows(monkeypatch):
    calls = []
    def respond(identity, scope, rows, feedback):
        calls.append((identity["model"], [r["id"] for r in rows]))
        return answer(rows)
    monkeypatch.setattr(term_review, "model_call", respond)
    with closing(sqlite3.connect(":memory:")) as db:
        stats = term_review.plan(db, [(i,"星钥匙","",{"星钥匙":"道具"},1,"表一") for i in (1,2)], "full")
        stats["nextLimit"] = 1
        term_review.run_page(db, stats, "道具", {"model":"first"})
        term_review.run_page(db, stats, "道具", {"model":"second"})
        assert calls == [("first", [1]), ("second", [2])]
        assert stats["reviewModels"] == ["first", "second"] and stats["checked"] == 2


@pytest.mark.parametrize("preferences", [{}, {"reviewMode":"focused"}, {"reviewMode":"auto"}])
def test_large_export_review_is_always_full(tmp_path, monkeypatch, preferences):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"state"))
    (tmp_path/"样例.csv").write_text("原文\n"+"\n".join("前往第"+str(i)+"座采石场，登记委托后等待出发。" for i in range(160)),encoding="utf8")
    def call(op, **args):
        return backend.dispatch(dict(workspace=str(tmp_path),sessionId="s",op=op,**args))
    task = {"taskId":call("preview",file="样例.csv")["taskId"]}
    current = call("confirm", **task, scope="道具", **preferences)
    while current["offset"] < current["total"]:
        chunk = call("batch", **task, limit=50)
        current = call("commit", **task, offset=chunk["offset"], terms=[])
    review = call("finish", **task)["review"]
    assert review["mode"] == "full"
    assert review["planned"] == review["total"] == 0


def test_paid_failed_reply_does_not_export_or_double_apply(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"state"))
    workspace=tmp_path/"项目"; workspace.mkdir()
    (workspace/"样例.csv").write_text("原文\n获得星钥匙。\n获得星钥匙。\n",encoding="utf8")
    def call(op,**args):
        return backend.dispatch(dict(workspace=str(workspace),sessionId="s",op=op,**args))
    task={"taskId":call("preview",file="样例.csv")["taskId"]}
    call("confirm",**task,scope="道具",reviewMode="full")
    call("batch",**task)
    pending=call("advance",**task,offset=0,terms=[{"row":2,"term":"星钥匙","category":"地点"}])
    assert pending["status"]=="reviewing" and not (workspace/"译禾输出").exists()
    monkeypatch.setattr(term_review,"model_call",lambda ident,scope,rows,feedback: answer(rows,checked=[]))
    ident={"_identity":{"model":"offline"}}
    attempt=call("review_step",**task,**ident,cursor=0)
    assert attempt["review"]["checked"]==0 and attempt["review"]["totalTokens"]==42
    with pytest.raises(ValueError,match="缺少"):
        call("review_step",**task,**ident,cursor=0)
    assert not (workspace/"译禾输出").exists()
    calls=[]
    def good(ident,scope,rows,feedback):
        calls.append(feedback)
        return answer(rows,[{"id":2,"op":"add","term":"星钥匙","category":"道具","reason":"道具名称"}])
    monkeypatch.setattr(term_review,"model_call",good)
    result=call("review_step",**task,**ident,cursor=0)
    assert calls and result["status"]=="finished" and result["review"]["totalTokens"]==126
    assert call("review_step",**task,**ident,cursor=0)==result and len(calls)==1
    with closing(load_workbook(workspace/result["outputFile"],read_only=True)) as book:
        assert [r[5] for r in list(book["来源"].values)[1:]]==[2,3]
        assert [r[1] for r in list(book["复核变更"].values)[1:]]==["改分类"]


def test_classic_reconcile_preserves_locations_and_reuses_checkpoints(tmp_path, monkeypatch):
    from term_extractor_app.models import ReviewedTerm
    records=[dict(file_name="样例.csv",sheet_or_unit="CSV",column_name="文本",row_index=i,text=text)
             for i,text in enumerate(("前往镜海港。","点击按钮领取星钥匙。","镜海港已解锁。"),2)]
    initial=[ReviewedTerm("1","镜海港","地点","approved",[records[0],records[2]],"原有理由",[],2),
             ReviewedTerm("2","点击","道具","approved",[records[1]],"初提",[],1)]
    changes=[dict(id=2,op="remove",term="点击",reason="动作")]
    count=[]
    def respond(identity,scope,rows,feedback):
        count.append(1)
        return answer(rows,changes)
    monkeypatch.setattr(term_review,"model_call",respond)
    args=(SimpleNamespace(source_records=records),initial,tmp_path,"job","道具地点","full",{"model":"offline"},lambda _:None,lambda:None)
    updated,stats,ledger=classic_term_review.reconcile(*args)
    assert [(r.surface_form,r.occurrence_count) for r in updated]==[("镜海港",2)]
    assert stats["checked"]==3 and stats["removed"]==1
    assert classic_term_review.reconcile(*args)[1]==stats and len(count)==1
    book=Workbook()
    classic_term_review.append_audit(book,ledger,records,stats)
    assert book["复核变更"]["C2"].value==3
    book.close()


def test_classic_duplicate_context_fans_out_only_to_matching_rows(tmp_path, monkeypatch):
    rows = [dict(file_name="文本.xlsx",sheet_or_unit="页一",column_name="原文",row_index=i+2,
                 record_id=str(i),text="信标") for i in range(3)]
    runtime = SimpleNamespace(source_records=rows,segments=[
        {"source_record_id":str(i),"context_text":ctx} for i,ctx in enumerate(("道具名","道具名","通用词"))])
    def respond(identity, scope, inputs, feedback):
        assert [r["id"] for r in inputs] == [1,3]
        return answer(inputs,[{"id":1,"op":"reclassify","term":"信标","category":"道具"},{"id":3,"op":"remove","term":"信标"}])
    monkeypatch.setattr(term_review,"model_call",respond)
    from term_extractor_app.models import ReviewedTerm
    initial = [ReviewedTerm("1","信标","其他","approved",rows,"初提",[],3)]
    terms, stats, _ = classic_term_review.reconcile(runtime,initial,tmp_path,"job","道具","full",
                                                     {"model":"offline"},lambda _:None,lambda:None)
    assert stats["checked"] == 2 and stats["coveredRows"] == 3
    assert [term.source_locations[0]["row_index"] for term in terms] == [2,3]


@pytest.mark.parametrize("mode",["term","both"])
def test_classic_worker_skips_model_review_for_empty_delivery(tmp_path,monkeypatch,mode):
    from uuid import uuid4
    from term_extractor_app import recovery_supervisor
    from term_extractor_app.pipeline import TermExtractionService
    from term_extractor_app.providers import ProviderRegistry
    from term_extractor_app import storage
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"state"))
    monkeypatch.setattr(storage,"get_app_root",storage.get_app_root)
    monkeypatch.setattr(recovery_supervisor,"request_terminal_recovery_sync",lambda *a,**k:None)
    monkeypatch.setattr(ProviderRegistry,"create_adapter",lambda *a,**k: (_ for _ in ()).throw(AssertionError("unexpected model")))
    async def no_candidates(self,*args,**kwargs):
        return None
    async def no_tags(self,*args,**kwargs):
        return {"sheet_rows":[],"regex_rows":[]}
    monkeypatch.setattr(TermExtractionService,"_run_chunk_candidate_recall_stage",no_candidates)
    monkeypatch.setattr(TermExtractionService,"_run_nontrans_regex_stage",no_tags)
    monkeypatch.setattr(term_review,"model_call",lambda ident,scope,rows,feedback: answer(rows,
        [{"id":1,"op":"add","term":"星钥匙","category":"道具","reason":"道具名"}]))
    workspace=tmp_path/"project";workspace.mkdir()
    file=workspace/"items.csv";file.write_text("原文\n使用星钥匙。\n",encoding="utf8")
    root=tmp_path/"jobs";root.mkdir();job=uuid4().hex
    item=classic.mapped_input(workspace,dict(path=file.name,headers=["原文"],mode=mode))
    with closing(classic.db_open(root)) as db, db:
        classic.write(db,dict(job=job,status="running",started=0,mode=mode,workspace=str(workspace),scope="道具",stop=False,input=item.to_dict()))
    classic.worker(dict(root=str(root),job=job,identity={"key":"fixture","model":"offline"},resume=False))
    status=classic.read_status(root)
    assert status["status"]=="finished",status
    assert status["review"]["planned"]==status["review"]["calls"]==0
    with closing(load_workbook(workspace/status["outputFile"],read_only=True)) as book:
        assert book["术语库"]["A2"].value is None and book["复核变更"]["F2"].value is None

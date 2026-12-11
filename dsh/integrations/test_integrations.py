import asyncio
from contextlib import asynccontextmanager
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from openpyxl import Workbook, load_workbook

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
# Other DSH packages also have a backend.py; load exactly this plugin module.
import importlib.util
spec = importlib.util.spec_from_file_location("yeehe_excel_backend", HERE/"backend.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


def test_installed_plugin_loads_feishu_account(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parent))
    from launch import install_sources

    install_sources(tmp_path, ["integrations"], scoped=True)
    backend = tmp_path / "node_modules/@yeehe/dsh-integrations/backend.py"
    env = {**os.environ, "YEEHE_DSH_REPO":str(HERE.parents[1]),
           "YEEHE_AI_REVIEW_DATA_ROOT":str(tmp_path / "account")}
    result = subprocess.run([sys.executable, "-I", "-X", "utf8", str(backend)],
                            input=json.dumps({"module":"feishu","op":"account"}),
                            env=env, cwd=tmp_path, capture_output=True, text=True,
                            encoding="utf8", check=True)
    reply = json.loads(result.stdout)
    assert reply["ok"], reply
    assert reply["data"]["bound"] is False


def make_book(path,rows):
    book=Workbook()
    for row in rows:
        book.active.append(row)
    book.save(path)
    book.close()


def test_two_workbook_project(tmp_path,monkeypatch):
    monkeypatch.setenv("DSH_HOME",str(tmp_path/"profile"))
    workspace=tmp_path/"project"
    workspace.mkdir()
    make_book(workspace/"A.xlsx",[["键","文本"],["s1","冰霜"],["s2","返回"]])
    make_book(workspace/"B.xlsx",[["键","文本"],["s1","冰盾"],["s3","离开"]])
    def call(module,op,session="one",**args):
        return bridge.dispatch(dict(module=module,op=op,workspace=str(workspace),sessionId=session,**args))
    assert call("diff","headers",left="A.xlsx",right="B.xlsx")["common_headers"]==["文本","键"]
    result=call("diff","compare",left="A.xlsx",right="B.xlsx",mode="field_match",reference="键",fields=["文本"],unmatched=True)
    preview=call("diff","page",query="冰盾")
    assert preview["matched_count"]==1 and preview["records"][0]["value_b"]=="冰盾"
    assert call("diff","page",offset=200)["records"]==[]
    with pytest.raises(ValueError):
        call("diff","page",session="two",resultId=result["resultId"])
    exported=call("diff","export",query="冰盾")
    with_rows=load_workbook(workspace/exported["outputFile"],read_only=True)
    assert list(with_rows.active.values)[1][5]=="冰盾"
    with_rows.close()
    assert call("diff","highlight",query="冰盾",side="B",color="#ffaa00")["changed"]==1
    book=load_workbook(workspace/"B.xlsx"); assert book.active["B2"].fill.fgColor.rgb=="FFFFAA00"; book.close()
    assert len(call("search","scan")["files"])==2
    assert call("search","search",query="冰盾")["items"][0]["row_index"]==2
    merged=call("search","merge",headers=["文本","键"],keepFormat=True)
    assert merged["rowCount"]==4 and len(call("search","scan")["files"])==2
    book=load_workbook(workspace/merged["outputFile"]); assert list(book.active.values)[0][-2:]==("文本","键"); book.close()
    with pytest.raises(ValueError):
        call("search","scan",folder="..")


class FeishuFixture:
    def __init__(self):
        self.operations=[]
        self.fail_once=True

    async def api(self,method,path,identity="user",**options):
        self.operations.append((method,path,identity,options))
        if path=="docx/v1/documents": return {"document":{"document_id":"doc-test"}}
        if path=="bitable/v1/apps": return {"app":{"app_token":"app-test","url":"https://example.invalid/base"}}
        if method=="GET" and path.endswith("/tables"):return {"items":[]}
        if path.endswith("/tables"):return {"table_id":"table-test"}
        if path.endswith("batch_query"):return {"metas":[{"doc_token":"doc-test","url":"https://example.invalid/doc"}]}
        if path=="im/v1/messages":
            if self.fail_once:
                self.fail_once=False
                raise RuntimeError("simulated offline")
            return {"message_id":"receipt"}
        return {}


def test_desktop_diff_keeps_legacy_choices_but_flags_old_results(tmp_path,monkeypatch):
    import sqlite3
    profile=tmp_path/"dsh-home"
    monkeypatch.setenv("DSH_HOME",str(profile))
    folder=profile/"yeehe-excel-desktop"/"diff"
    folder.mkdir(parents=True)
    result_id="a"*32
    legacy={"resultId":result_id,"total":0,"meta":{"matched_pairs":1,"diff_count":0},
            "left":"old-a.xlsx","right":"old-b.xlsx","mode":"position","ignoreCase":True,"trim":False}
    with sqlite3.connect(folder/"tasks.sqlite") as conn:
        conn.execute("CREATE TABLE state (id TEXT PRIMARY KEY,value TEXT NOT NULL)")
        conn.executemany("INSERT INTO state VALUES (?,?)",[(key,json.dumps(legacy)) for key in ("latest",result_id)])
    restored=bridge.dispatch(dict(entry="excel-desktop",module="diff",op="status"))
    assert restored=={**legacy,"requiresRecompare":True}
    assert bridge.state(folder,result_id)==legacy


def test_sidebar_excel_tools_without_session(tmp_path,monkeypatch):
    profile=tmp_path/"dsh-home"
    monkeypatch.setenv("DSH_HOME",str(profile))
    old=tmp_path/"old"/"技能.xlsx"
    new=tmp_path/"new"/"技能.xlsx"
    old.parent.mkdir()
    new.parent.mkdir()
    make_book(old,[["ID","原文"],["A","冰盾持续 5 秒"],["B","准备"]])
    make_book(new,[["ID","原文"],["B","准备"],["A","冰盾持续 6 秒"]])
    def call(module,op,**args):
        return bridge.dispatch(dict(entry="excel-desktop",module=module,op=op,**args))
    assert call("diff","headers",left=str(old),right=str(new))["common_headers"]==["ID","原文"]
    result=call("diff","compare",left=str(old.parent),right=str(new.parent),mode="field_match",reference="ID",fields=["原文"])
    assert result["total"]==1
    row=call("diff","page",resultId=result["resultId"])["records"][0]
    assert (row["cell_address_a"],row["cell_address_b"])==("B2","B3")
    assert (row["value_a"],row["value_b"])==("冰盾持续 5 秒","冰盾持续 6 秒")
    saved=Path(call("diff","export",resultId=result["resultId"])["outputFile"])
    assert saved.is_file() and saved.parent==profile/"output/excel_diff"
    call("diff","clear",resultId=result["resultId"])
    assert not call("diff","status") and saved.is_file()
    assert len(call("search","scan",folder=str(tmp_path))["files"])==2
    hits=call("search","search",folder=str(tmp_path),query="冰盾")
    assert {m["path"] for m in hits["items"]}=={str(old),str(new)}
    assert {m["relative_path"]:m["cell"] for m in hits["items"]}=={"old/技能.xlsx":"B2","new/技能.xlsx":"B3"}
    assert hits["sheet_headers"]=={f:{"Sheet":["ID","原文"]} for f in ("old/技能.xlsx","new/技能.xlsx")}
    merged=Path(call("search","merge",folder=str(tmp_path),headers=["原文"])["outputFile"])
    assert merged.is_file() and merged.parent==profile/"output/cross_excel_merge"
    from term_extractor_app import open_utils
    opened=[]
    monkeypatch.setattr(open_utils,"open_folder",lambda path:opened.append(path))
    monkeypatch.setattr(open_utils,"open_path",lambda path:opened.append(path))
    monkeypatch.setattr(open_utils,"open_spreadsheet_cell",lambda *address:opened.append(address))
    call("search","openFolder",path=str(merged))
    call("diff","open",path=str(saved))
    call("diff","open",path=str(new),sheet="Sheet",cell="B3")
    for item in hits["items"]:
        call("search","open",path=item["path"],sheet=item["sheet_name"],cell=item["cell"])
    assert opened[:3]==[merged.parent,saved,(new,"Sheet","B3")]
    assert set(opened[3:])=={(old,"Sheet","B2"),(new,"Sheet","B3")}
    assert not (profile/"yeehe-workbench/projects.sqlite").exists()
    with pytest.raises(ValueError):
        call("search","scan",folder=".")
    with pytest.raises(ValueError):
        bridge.dispatch(dict(module="diff",op="page",sessionId="native:chat",workspace=str(tmp_path),resultId=result["resultId"]))


def test_desktop_search_limit(tmp_path,monkeypatch):
    monkeypatch.setenv("DSH_HOME",str(tmp_path/"profile"))
    make_book(tmp_path/"任务.xlsx",[["任务"]]+[["查找"]]*620)
    def search(limit):
        return bridge.dispatch({"entry":"excel-desktop","module":"search","op":"search","folder":str(tmp_path),"query":"查找","limit":limit})["items"]
    assert len(search(600))==600
    assert len(search(2000))==620


def test_table_template_field_types_and_select_validation(monkeypatch):
    monkeypatch.setitem(sys.modules,"backend",bridge)
    module=importlib.import_module("feishu")
    request={"kind":"bitable","title":"验收","template":"buglist"}
    item=module.draft(request)
    fields={f["name"]:module.api_field(f) for f in item["fields"]}
    assert fields["Screenshot"]["type"]==17
    choices = [o["name"].split(" / ")[0] for o in fields["Type"]["property"]["options"]]
    assert fields["Type"]["type"]==3 and len(choices)==len(set(choices))==16
    assert {"功能问题","代码露出","翻译缺失"} <= set(choices)
    assert item["rows"]==[]
    with pytest.raises(ValueError,match="记录值类型错误"):
        module.draft({**request,"rows":[{"Type":"项目偶然出现的译文"}]})
    query=module.draft({**request,"template":"querysheet"})
    assert [f["name"] for f in query["fields"]]==["Key / strID","原文","译文","问题","回答","是否解决","追加问题","追加回答"]
    assert query["fields"][5]["type"]=="checkbox"


@pytest.mark.parametrize("edited", [False, True])
def test_new_base_keeps_only_the_template_unless_starter_was_edited(tmp_path, monkeypatch, edited):
    monkeypatch.setitem(sys.modules, "backend", bridge)
    module = importlib.import_module("feishu")

    class StarterBase(FeishuFixture):
        def __init__(self):
            super().__init__()
            self.tables = [{"table_id":"starter", "name":"数据表", "revision":0}]

        async def api(self, method, path, identity="bot", **opts):
            if path.endswith("/tables"):
                if method == "GET":
                    return {"items":list(self.tables)}
                self.tables.append({"table_id":"template", "name":opts["json"]["table"]["name"]})
                return {"table_id":"template"}
            if path.endswith("/starter/records"):
                return {"items":[{"fields":{"文本":"有人填了内容"} if edited else {}}]}
            if method == "DELETE":
                assert path.endswith("/tables/starter")
                self.tables = [t for t in self.tables if t["table_id"] != "starter"]
                return {}
            return await super().api(method, path, identity, **opts)

    api = StarterBase()
    item = module.draft({"kind":"bitable", "template":"buglist", "title":"验收"})
    for _ in range(2):
        asyncio.run(module.materialize(api, tmp_path, item))
    assert [t["name"] for t in api.tables] == (["数据表", "Buglist"] if edited else ["Buglist"])


@pytest.mark.parametrize("kind",["bitable","docx"])
@pytest.mark.parametrize("owner",["bot","user"])
def test_group_creation_resumes_after_send_error(tmp_path,monkeypatch,kind,owner):
    monkeypatch.setenv("DSH_HOME",str(tmp_path/"profile"))
    monkeypatch.setitem(sys.modules,"backend",bridge)
    module=importlib.import_module("feishu")
    api=FeishuFixture()
    item=module.draft(dict(kind=kind,title="验收",fields=[{"name":"数量","type":"number"}],rows=[{"数量":2}],body="正文\n下一段"))
    if owner=="user":
        del item["documentIdentity"]  # Existing draft from the previous desktop version.
    bridge.save_state(tmp_path,item,item["id"])
    with pytest.raises(RuntimeError):
        asyncio.run(module.publish(api,tmp_path,item,"group-test"))
    saved=bridge.state(tmp_path,item["id"])
    assert saved["filled"] and saved["shared"] and not saved.get("message")
    completed=asyncio.run(module.publish(api,tmp_path,saved,"group-test"))
    assert completed["status"]=="sent"
    if kind == "bitable":
        assert completed["url"].endswith("?table=table-test")
    creates=[p for m,p,i,opts in api.operations if m=="POST" and p in ("bitable/v1/apps","docx/v1/documents")]
    assert len(creates)==1
    assert all(identity==owner for _,path,identity,_ in api.operations if path!="im/v1/messages")
    assert all(opts["json"]["perm"]=="edit" and opts["json"]["member_id"]=="group-test" for _,path,_,opts in api.operations if path.endswith("/members"))
    deliveries=[(i,opt["json"]["uuid"]) for _,p,i,opt in api.operations if p=="im/v1/messages"]
    assert deliveries==[("bot",item["id"])]*2


def test_reopening_group_after_sending_shows_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "profile"))
    monkeypatch.setitem(sys.modules, "backend", bridge)
    module = importlib.import_module("feishu")
    monkeypatch.setattr(module, "init_db", lambda: None)
    monkeypatch.setattr(module.memoq, "credential_status", lambda: {"bound": True})
    monkeypatch.setattr(module, "memo_token", lambda: "offline")
    deliveries = []

    class Receiver:
        async def groups(self):
            return [{"id": "oc_test", "name": "验收群"}]

        async def prepare(self, chat):
            return {"ready": True}

        async def deliver(self, chat, group, filename, size, identity, chunks, coordinate, progress):
            data = b"".join([chunk async for chunk in chunks])
            assert data == b"local fixture" and len(data) == size
            progress(size)
            deliveries.append(identity)
            return {"message_id": "offline-receipt"}

    @asynccontextmanager
    async def direct(token):
        yield Receiver()

    monkeypatch.setattr(module.transfer, "direct", direct)
    def call(op, **kwargs):
        return asyncio.run(module.dispatch(dict(op=op, groupId="oc_test", workspace=str(tmp_path), sessionId="s", **kwargs)))

    draft = call("draft", kind="docx", title="早先的草稿", body="正文")
    (tmp_path / "验收.txt").write_bytes(b"local fixture")
    key = str(uuid4())
    sent = call("send", id=key, file="验收.txt")
    assert call("status") == sent
    assert call("status", id=draft["id"])["title"] == "早先的草稿"
    assert call("send", id=key, file="验收.txt") == sent
    assert deliveries == [key]
    monkeypatch.setattr(module.memoq, "credential_status", lambda: {"bound": False})
    with pytest.raises(ValueError, match="memoQ"):
        call("status", id=key)


def test_open_matching_cell_in_nested_books_and_project_cleanup(tmp_path,monkeypatch):
    monkeypatch.setenv("DSH_HOME",str(tmp_path/"profile"))
    root=tmp_path/"project"
    for folder in ("A","B"):
        (root/folder).mkdir(parents=True)
        make_book(root/folder/"UI.xlsx",[["英文","中文"],["start","启动"]])
    def call(op,session="one",**args):
        return bridge.dispatch(dict(module="search",op=op,workspace=str(root),sessionId=session,**args))
    matches=call("search",query="启动")["items"]
    assert [(m["path"],m["cell"]) for m in matches]==[("A/UI.xlsx","B2"),("B/UI.xlsx","B2")]
    first=call("merge",headers=["中文"])
    second=call("merge",session="two",headers=["英文"])
    assert call("status",taskId=first["outputFile"])==first
    call("_remove")
    assert call("status")=={} and call("status",session="two")==second
    assert (root/first["outputFile"]).is_file()


def test_general_table_reader_preserves_first_record_and_scopes_paths(tmp_path):
    root = tmp_path/"workspace"
    root.mkdir()
    sheet = root/"scene.tsv"
    sheet.write_bytes('开门\tOpen\r\n"两行\r\n内容"\tTwo lines'.encode("utf-16"))
    args = dict(module="table",op="read",workspace=str(root),file=sheet.name,limit=1)
    first = bridge.dispatch(args)["tables"][0]
    assert first["rows"] == [{"row":1,"values":["开门","Open"]}]
    second = bridge.dispatch({**args,"offset":first["nextOffset"]})["tables"][0]
    assert second["rows"] == [{"row":2,"values":["两行\r\n内容","Two lines"]}]
    assert second["nextOffset"] is None
    with pytest.raises(ValueError):
        bridge.dispatch({**args,"file":"../outside.tsv"})


def test_preview_keeps_physical_coordinates_but_omits_formatting_only_cells(tmp_path):
    book=Workbook()
    sheet=book.active
    sheet.title="UI"
    sheet["B2"]="开"*300
    sheet["N9"]=0
    sheet["A16"]=False
    sheet["T200"].number_format="0.0"
    book.create_sheet("Story")["A1"]="another sheet"
    path=tmp_path/"sample.xlsx"
    book.save(path)
    book.close()
    def read(**kwargs):
        return bridge.dispatch(dict(module="table",op="read",workspace=tmp_path,file=path.name,
                                    view="preview",**kwargs))
    doc=read(limit=2)
    assert doc["sheets"]==["UI","Story"] and len(doc["tables"])==1
    first=doc["tables"][0]
    assert [r["row"] for r in first["rows"]]==[2,9]
    assert first["rows"][0]["values"]==[None,"开"*256]
    assert first["clippedCells"]==[[2,2]]
    assert read(cellOffset=first["nextCellOffset"])["tables"][0]["rows"][0]["values"][1]=="开"*44
    assert read(columnOffset=first["nextColumnOffset"])["tables"][0]["rows"][1]["values"]==[None,0]
    last=read(offset=first["nextOffset"])["tables"][0]
    assert last["rows"]==[{"row":16,"values":[False]}] and last["nextOffset"] is None
    assert read(sheetOffset=1)["tables"][0]["name"]=="Story"
    assert read(sheetOffset=2)["tables"]==[]


def test_semicolon_csv_coordinates_match_preprocessing(tmp_path):
    from term_extractor_app.excel_streaming import source_table_rows
    path=tmp_path/"source.csv"
    path.write_bytes('ID;原文\r\n1;"长\r\n文本"\r\n2;短句\r\n'.encode("utf-16"))
    preview=bridge.dispatch(dict(module="table",op="read",workspace=tmp_path,file=path.name,view="preview"))
    with source_table_rows(path,"CSV") as (_, _, rows):
        physical=[{"row":n,"values":values} for n, values in rows]
    assert physical==preview["tables"][0]["rows"]
    assert physical[1]=={"row":2,"values":["1","长\r\n文本"]}

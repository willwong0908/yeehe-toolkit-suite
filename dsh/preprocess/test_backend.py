import importlib.util
import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from conftest import complete_review

import pytest
from openpyxl import Workbook, load_workbook


SCRIPT = Path(__file__).with_name("backend.py")
spec = importlib.util.spec_from_file_location("yeehe_preprocess_backend", SCRIPT)
backend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backend)


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    workspace = tmp_path / "项目"
    workspace.mkdir()
    path = workspace / "词表.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "技能"
    sheet.append(["ID", "原文", "备注"])
    sheet.append(["a", "使用星之门。", "开门"])
    sheet.append(["b", "同意", None])
    sheet.append(["c", None, None])
    sheet.append(["d", "在星之门旁获得 Moonstone。", ""])
    sheet.append(["e", "=星之门", "文本格式"])
    sheet["B6"].data_type = "s"
    workbook.create_sheet("对白").append(["聊天"])
    workbook.save(path)
    workbook.close()

    def call(op, **args):
        return backend.dispatch({"op": op, "workspace": str(workspace), "sessionId": "PT", **args})

    return workspace, path, call


def test_snapshot_pages_and_xlsx_export(case, monkeypatch):
    workspace, path, call = case
    original = path.read_bytes()
    preview = call("preview", file=path.name)
    task = {"taskId": preview["taskId"]}
    assert preview["sheets"] == ["技能", "对白"]
    assert preview["column"] == "B"
    assert preview["columns"][1] == {"column": "B", "header": "原文"}
    assert [item["row"] for item in preview["samples"]] == [2, 3, 5, 6]
    assert preview["total"] == 4
    with pytest.raises(ValueError, match="确认"):
        call("batch", **task)
    call("confirm", **task, scope="收录项目专有名词")
    with pytest.raises(ValueError, match="固定"):
        call("confirm", **task, scope="所有名词")
    first = call("batch", **task, limit=2)
    assert first == call("batch", **task, limit=1)
    assert first["nextOffset"] == 2
    with pytest.raises(ValueError, match="尚有"):
        call("finish", **task)
    with pytest.raises(ValueError, match="逐字引用"):
        call("commit", **task, offset=0, terms=[{"row": 2, "term": "星之城"}])
    with pytest.raises(ValueError, match="当前批次"):
        call("commit", **task, offset=0, terms=[{"row": 5, "term": "Moonstone"}])
    def commit_first():
        return call("commit", **task, offset=0, terms=[{"row": 2, "term": "星之门", "category": "地点"}])

    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(commit_first) for _ in range(2)]
        assert all(f.result()["offset"] == 2 for f in results)
    with pytest.raises(ValueError, match="不一致"):
        call("commit", **task, offset=0, terms=[])
    last = call("batch", **task)["rows"][-1]
    assert (last["row"], last["text"]) == (6, "=星之门")
    assert "备注=文本格式" in last["context"]
    call("commit", **task, offset=2, terms=[{"row": 5, "term": "星之门"},
                                            {"row": 6, "term": "=星之门", "category": "=分类"}])
    result = complete_review(call, call("finish", **task))
    assert result == call("finish", **task) == call("status", **task)
    assert result["termCount"] == 2
    assert path.read_bytes() == original
    opened = []
    monkeypatch.setattr("term_extractor_app.open_utils.open_path", opened.append)
    assert call("open_result", **task) == {"opened": True}
    assert opened == [workspace / result["outputFile"]]
    out = load_workbook(workspace / result["outputFile"], read_only=True)
    try:
        terms = list(out["术语"].values)
        assert terms[1] == ("星之门", "地点", 2)
        assert out["术语"]["A3"].data_type == "s"
        assert out["来源"]["B2"].data_type == "s"
        assert [r[5] for r in list(out["来源"].values)[1:]] == [6, 2, 5]
    finally:
        out.close()


def test_session_isolation_and_empty_terms(case):
    workspace, path, call = case
    assert call("status") == {"status": "empty"}
    preview = call("preview", file=path.name)
    assert call("status") == preview
    assert call("status", sessionId="未创建任务的会话") == {"status": "empty"}
    task = {"taskId": preview["taskId"]}
    with pytest.raises(ValueError, match="当前会话"):
        call("status", sessionId="另一会话", **task)
    with pytest.raises(ValueError, match="当前会话"):
        call("status", workspace=str(workspace.parent), **task)
    with pytest.raises(ValueError):
        call("preview", file=str(path))
    with pytest.raises(ValueError):
        call("preview", file="../外部.xlsx")
    call("confirm", scope="排除所有样例", **task)
    path.rename(workspace / "已移动.xlsx")
    assert len(call("batch", **task)["rows"]) == 4
    call("commit", offset=0, terms=[], **task)
    result = call("finish", **task)
    assert result["status"] == "finished" and result["review"]["calls"] == 0
    assert result["termCount"] == 0
    assert (workspace / result["outputFile"]).is_file()


def test_standalone_utf8_subprocess_envelope(case, monkeypatch):
    workspace, path, _ = case
    request = {"op": "preview", "workspace": str(workspace), "sessionId": "项目", "file": path.name,
               "sheet": "对白", "column": "A"}
    packaged = workspace / "插件"
    packaged.mkdir()
    shutil.copyfile(SCRIPT, packaged / "backend.py")
    shutil.copyfile(SCRIPT.with_name("document_sources.py"), packaged / "document_sources.py")
    shutil.copyfile(SCRIPT.resolve().parents[2] / "term_extractor_app/excel_streaming.py",
                    packaged / "excel_streaming.py")
    monkeypatch.setenv("YEEHE_DSH_REPO", str(workspace / "missing"))
    run = subprocess.run([sys.executable, "-I", "-X", "utf8", str(packaged / "backend.py")],
                         input=json.dumps(request, ensure_ascii=False).encode(),
                         capture_output=True, check=True)
    data = json.loads(run.stdout)
    assert data["ok"] and data["data"]["total"] == 0
    assert run.stderr == b""


def test_rare_sample_and_conservative_deduplication(case):
    workspace, _, call = case
    book = Workbook()
    sheet = book.active
    sheet.append(["ID", "Chinese (Simplified)", "类型"])
    for i in range(61):
        sheet.append([f"text_{i}", "开启霜月之门 {count}" if i == 31 else "继续", "界面"])
    book.save(workspace / "UI.xlsx")
    book.close()
    p = call("preview", file="UI.xlsx")
    assert p["column"] == "B"
    assert [(s["row"], s["text"]) for s in p["samples"]] == [(2, "继续"), (33, "开启霜月之门 {count}")]
    task = {"taskId": p["taskId"]}
    confirmed = call("confirm", **task, scope="收录按钮文字和机关名")
    assert (confirmed["sourceCount"], confirmed["total"]) == (61, 2)
    page = call("batch", **task)
    assert page["rows"] == [{"row": 2, "text": "继续", "context": "类型=界面", "occurrences": 60},
                            {"row": 33, "text": "开启霜月之门 {count}", "context": "类型=界面"}]
    with pytest.raises(ValueError, match="当前批次"):
        call("advance", **task, offset=0, terms=[{"row": 3, "term": "继续"}])
    terms = [{"row": 2, "term": "继续"}, {"row": 33, "term": "霜月之门"}]
    result = complete_review(call, call("advance", **task, offset=0, terms=terms))
    assert call("advance", **task, offset=0, terms=terms) == result
    with backend.closing(load_workbook(workspace / result["outputFile"], read_only=True)) as out:
        assert list(out["术语"].values)[1:] == [("继续", None, 60), ("霜月之门", None, 1)]
        locations = list(out["来源"].values)[1:]
        assert sorted(r[5] for r in locations) == list(range(2, 63))
        assert list(out["任务"].values)[1][3] == 61


def test_column_choice_and_context_boundaries(case):
    workspace, _, call = case
    path = workspace / "双语.csv"
    path.write_text("ID,English,日本語,备注\n1,Charge,チャージ,技能\n2,Charge,チャージ,付费\n"
                    "3,Charge,チャージ,技能\nui.charge,Charge,チャージ,技能\n", encoding="utf-8")
    preview = call("preview", file=path.name)
    assert not preview["column"] and not preview["samples"]
    assert preview["columnExamples"]["B"] == ["Charge"]
    with pytest.raises(ValueError, match="选择原文列"):
        call("confirm", taskId=preview["taskId"], scope="技能")
    p = call("preview", file=path.name, column="B")
    task = {"taskId": p["taskId"]}
    assert call("confirm", **task, scope="技能名")["total"] == 3
    first = call("batch", **task, limit=1)
    assert first["rows"][0]["occurrences"] == 2
    next_page = call("advance", **task, offset=0, terms=[{"term": "Charge", "row": 2}])
    assert [row["row"] for row in next_page["rows"]] == [3, 5]
    assert "付费" in next_page["rows"][0]["context"]
    assert "ui.charge" in next_page["rows"][1]["context"]
    result = complete_review(call, call("advance", **task, offset=1, terms=[]))
    with backend.closing(load_workbook(workspace / result["outputFile"], read_only=True)) as out:
        assert [r[5] for r in list(out["来源"].values)[1:]] == [2, 4]


def test_source_metadata_and_empty_language_columns(case):
    workspace, _, call = case
    path = workspace / "columns.csv"
    path.write_text("Source ID,Source Language,Chinese (Simplified),备注\nUI_START,zh,继续,主界面\n", encoding="utf-8")
    assert call("preview", file=path.name)["column"] == "C"
    path.write_text("ID,zh-CN,en-US\n12,,Start\n", encoding="utf-8")
    assert not call("preview", file=path.name)["column"]


def test_large_preview_reads_prefix_then_snapshot_covers_tail(case, monkeypatch):
    workspace, _, call = case
    path = workspace / "large.csv"
    count = 10000
    path.write_text("ID,原文\n" + "".join(f"{i},继续\n" for i in range(count-1)) + "9999,终章之门\n", encoding="utf-8")
    reads = []
    stream = backend.source_rows
    @backend.contextmanager
    def measured(file, sheet):
        with stream(file, sheet) as (names, name, iterator):
            reads.append(0)
            def rows():
                for row in iterator:
                    reads[-1] += 1
                    yield row
            yield names, name, rows()
    monkeypatch.setattr(backend, "source_rows", measured)
    p = call("preview", file=path.name)
    assert p["previewLimited"] and p["previewRows"] == p["total"] == 256
    assert reads == [258]  # Header and one lookahead row.
    task = {"taskId": p["taskId"]}
    scope = {"scope": "机关名"}
    result = call("confirm", **task, **scope)
    assert call("confirm", **task, **scope) == result
    assert result["sourceCount"] == count and result["total"] == 2
    page = call("batch", **task)
    assert page["rows"][-1] == {"row": 10001, "text": "终章之门"}
    assert reads == [258, 10001]
    # If the opening sample cannot establish scope, the Agent can ask for wider evidence.
    deep = call("preview", file=path.name, column="B", fullSample=True)
    assert not deep["previewLimited"] and deep["total"] == count
    assert [s["text"] for s in deep["samples"]] == ["继续", "终章之门"]
    assert deep["samples"][1]["row"] == 10001
    assert reads == [258, 10001, 10001]


def test_preview_change_rejected_and_recoverable(case):
    workspace, _, call = case
    path = workspace / "change.csv"
    path.write_text("原文\n冰盾\n", encoding="utf-8")
    initial = call("preview", file=path.name)
    path.write_text("原文\n寒冰之盾\n", encoding="utf-8")
    with pytest.raises(ValueError, match="重新预览"):
        call("confirm", taskId=initial["taskId"], scope="技能")
    assert call("status", taskId=initial["taskId"])["status"] == "preview"
    p = call("preview", file=path.name)
    call("confirm", taskId=p["taskId"], scope="技能")
    assert call("batch", taskId=p["taskId"])["rows"] == [{"row": 2, "text": "寒冰之盾"}]


def test_project_folder_listing_and_explicit_input(case):
    workspace, _, call = case
    for folder in ("对白/第二章", "译禾输出/文件预处理", ".hidden"):
        p = workspace / folder
        p.mkdir(parents=True)
        (p / "文本.csv").write_text("原文,备注\n星门,机关\n", encoding="utf-16")
    (workspace / "~$lock.xlsx").touch()
    (workspace / "对白" / "另一个.xlsx").write_bytes(b"invalid")
    listed = call("inspect_source", includeHeaders=False)
    assert {r["path"] for r in listed["files"]} == {"词表.xlsx", "对白/第二章/文本.csv", "对白/另一个.xlsx"}
    one = call("inspect_source", path="对白/第二章")
    assert one["files"][0]["headers"] == ["原文", "备注"]
    # A selected input must not open a sibling workbook.
    import classic
    item = classic.mapped_input(workspace, {"path": "对白", "files": [{"path": "对白/第二章/文本.csv", "headers": ["原文"]}]})
    assert len(item.input_files) == 1 and item.file_type == "csv"


def test_previous_task_without_schema_version_still_finishes(case):
    workspace, path, call = case
    task = call("preview", file=path.name)
    db_path = backend.scoped_directory(workspace.resolve(), "PT") / (task["taskId"] + ".sqlite")
    old = {k: task[k] for k in ("taskId", "file", "sheet", "sheets", "samples", "columns", "column", "offset", "scope", "status")}
    old["total"] = 2
    with backend.closing(backend.sqlite3.connect(db_path)) as db, db:
        backend.store_meta(db, old)
        db.executescript("CREATE TABLE source (seq INTEGER PRIMARY KEY,row_num INTEGER UNIQUE,value TEXT);"
                         "CREATE TABLE batches(offset INTEGER PRIMARY KEY,size INTEGER,digest TEXT);"
                         "CREATE TABLE terms(term TEXT,row_num INTEGER,category TEXT,PRIMARY KEY(term,row_num));")
        db.executemany("INSERT INTO source VALUES (?,?,?)", [(0, 2, "冰盾"), (1, 3, "冰盾")])
    path.unlink()
    args = {"taskId": old["taskId"]}
    call("confirm", **args, scope="技能")
    assert call("batch", **args)["rows"] == [{"row": 2, "text": "冰盾"}, {"row": 3, "text": "冰盾"}]
    result = complete_review(call, call("advance", **args, offset=0, terms=[{"row": 2, "term": "冰盾"}, {"row": 3, "term": "冰盾"}]))
    assert result["status"] == "finished" and result["termCount"] == 1


@pytest.mark.parametrize("version,body", [
    ("1.2", '<body><trans-unit id="1"><target>留空</target></trans-unit>'
            '<trans-unit id="2"><source>使用 <ph id="1"/> 技能</source></trans-unit></body>'),
    ("2.0", '<unit id="F"><segment><target>留空</target></segment>'
            '<segment><source>使用 <ph id="1"/> 技能</source></segment></unit>'),
])
def test_xliff_stream_matches_review_segments(case, version, body):
    from term_extractor_app.ai_review.xliff_reader import read_xliff_items
    workspace, _, call = case
    path = workspace / "mixed.xlf"
    path.write_text(f'<xliff version="{version}"><file>{body}</file></xliff>', encoding="utf-8")
    review = read_xliff_items(path, path.name)
    p = call("preview", file=path.name)
    args = {"taskId": p["taskId"]}
    call("confirm", **args, scope="技能")
    row = call("batch", **args)["rows"][0]
    assert row["row"] == 2 and row["text"] == review[1]["source_text"]
    result = complete_review(call, call("advance", **args, offset=0, terms=[{"row": 2, "term": "技能"}]))
    with backend.closing(load_workbook(workspace / result["outputFile"], read_only=True)) as out:
        assert list(out["来源"].values)[1][-1] == review[1]["segment_id"]

def test_chat_inputs_use_host_ids_and_preserve_workspace_boundaries(case, tmp_path):
    workspace, _, call = case
    blobs = tmp_path / "native-inputs"
    blobs.mkdir()
    first, second = blobs / "one", blobs / "two"
    first.write_text("Text\nAlpha\n", encoding="utf8")
    second.write_text("Text\nBeta\n", encoding="utf8")
    refs = [{"id":key,"path":str(blob),"name":"same.csv"} for key,blob in [("one",first),("two",second)]]
    items = call("inspect_source", _attachments=refs, includeHeaders=False)["files"]
    assert [v["fileId"] for v in items] == ["one","two"]
    assert call("read_rows", file="two", _attachments=refs)["rows"][1]["values"] == ["Beta"]
    pre = call("preview",file="one",column="A",headerRow=1,dataStartRow=2,_attachments=refs)
    call("confirm",taskId=pre["taskId"],scope="Names")
    assert call("batch",taskId=pre["taskId"])["rows"][0]["text"] == "Alpha"
    with pytest.raises(ValueError):
        call("read_rows",file=str(second))
    assert not (workspace/"same.csv").exists()

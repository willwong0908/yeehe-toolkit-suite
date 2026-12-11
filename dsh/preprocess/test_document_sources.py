import json
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import backend
import classic
from term_extractor_app.core import read_source_records


def attachment(path, name):
    suffix = Path(name).suffix
    xml = '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2"><file source-language="en" target-language="fr"><body><trans-unit id="x7"><source>Moon Harbor</source><target>Port Lunaire</target></trans-unit></body></file></xliff>'
    samples = {".txt":"Moon Harbor", ".md":"# Moon Harbor", ".srt":"1\n00:00:00,000 --> 00:00:01,000\n<b>Moon Harbor</b>",
               ".vtt":"WEBVTT\n\n00:00.000 --> 00:01.000\nMoon Harbor", ".json":'[{"code":"MT01","body":"Moon Harbor"}]',
               ".jsonl":'{"code":"MT01","body":"Moon Harbor"}', ".html":"<section>Moon Harbor</section>",
               ".xml":"<ui><title>Moon Harbor</title><key>MT01</key></ui>",
               ".resx":"<root><data name='city'><value>Moon Harbor</value></data></root>",
               ".po":'msgid "Moon Harbor"\nmsgstr "Port Lunaire"\n', ".pot":'msgid "Moon Harbor"\nmsgstr ""\n'}
    if suffix in {".xliff",".xlf",".sdlxliff",".mqxliff"}:
        path.write_text(xml,"utf-8")
    elif suffix == ".docx":
        with ZipFile(path, "w") as z:
            z.writestr("word/document.xml",'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Moon Harbor</w:t></w:r></w:p></w:body></w:document>')
    elif suffix == ".pptx":
        with ZipFile(path,"w") as z:
            z.writestr("ppt/presentation.xml","<presentation/>")
            z.writestr("ppt/slides/slide1.xml",'<slide xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>Moon Harbor</a:t></a:r></a:p></slide>')
    elif suffix == ".pdf":
        pdf = PdfWriter()
        page = pdf.add_blank_page(width=200, height=200)
        font = DictionaryObject({NameObject("/Type"):NameObject("/Font"),NameObject("/Subtype"):NameObject("/Type1"),NameObject("/BaseFont"):NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 10 Tf 10 100 Td (Moon Harbor) Tj ET")
        page[NameObject("/Contents")] = pdf._add_object(stream)
        pdf.write(path)
    else:
        path.write_text(samples[suffix],"utf-8")


@pytest.mark.parametrize("suffix", [".docx",".txt",".pptx",".pdf",".md",".srt",".vtt",".json",".jsonl",
                                    ".html",".resx",".xml",".xliff",".xlf",".sdlxliff",".mqxliff",".po",".pot"])
def test_preprocess_attachments_cover_agent_and_batch_paths(tmp_path,monkeypatch,suffix):
    root = tmp_path/"project"
    root.mkdir()
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"state"))
    name = "sample"+suffix
    blob = tmp_path/"extensionless"
    attachment(blob,name)
    refs = [{"id":"file-1","path":str(blob),"name":name}]
    def call(op,**args):
        return backend.dispatch(dict(op=op,workspace=str(root),sessionId="case",_attachments=refs,**args))
    assert call("inspect_source",includeHeaders=False)["files"][0]["path"] == "file-1"
    result = call("read_rows",file="file-1")
    options = {}
    if suffix in {".json",".jsonl",".xml"}:
        assert result["state"] == "needs_selection"
        field = next(item["path"] for item in result["fields"] if item["path"].endswith(("/body","/title")))
        options = {"fields":[field]}
        result = call("read_rows",file="file-1",**options)
    row, = result["rows"][1:]
    assert "Moon Harbor" in row["values"][0] and row["values"][1]
    if suffix == ".srt":
        assert row["values"][0] == "<b>Moon Harbor</b>"
    preview = call("preview",file="file-1",**options)
    call("confirm",taskId=preview["taskId"],scope="地名")
    entries = call("batch",taskId=preview["taskId"])["rows"]
    assert [r["text"] for r in entries] == [row["values"][0]]
    directory = backend.scoped_directory(root,"case")
    cfg = classic.mapped_input(root,dict(files=[{"path":"file-1",**options}],_attachments=refs,mode="nontrans"),directory)
    records, names = read_source_records(str(root),cfg.file_type,"",input_files=cfg.input_files)
    assert names == [name]
    assert [(r.text,r.sheet_or_unit) for r in records] == [(row["values"][0],row["values"][1])]
    assert list(root.iterdir()) == []


def test_tsv_layout_and_stable_private_document_snapshot(tmp_path,monkeypatch):
    workspace = tmp_path/"project"
    workspace.mkdir()
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"state"))
    tsv = workspace/"list.tsv"
    tsv.write_text('id\tsource\n1\t"one\ntwo"\n',encoding="utf-16")
    note = workspace/"note.txt"
    note.write_text("First text",encoding="utf-8")
    job = {"files":[{"path":"note.txt"},{"path":tsv.name,"layouts":{"TSV":{"headerRow":1,"dataStartRow":2,"columns":["B"]}}}]}
    old = classic.mapped_input(workspace,job,tmp_path/"cache")
    note.write_text("Second text",encoding="utf-8")
    new = classic.mapped_input(workspace,job,tmp_path/"cache")
    assert old.input_files != new.input_files
    for config,expected in [(old,"First text"),(new,"Second text")]:
        rows,_ = read_source_records(str(workspace),"mixed","",input_files=config.input_files,file_layouts=config.file_layouts)
        assert {r.text for r in rows} == {expected,"one two"}


def test_classic_start_with_attachment_completes_in_detached_worker(tmp_path,monkeypatch):
    project = tmp_path/"project"
    project.mkdir()
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"state"))
    monkeypatch.setenv("YEEHE_DSH_REPO",str(Path(__file__).resolve().parents[2]))
    blob = tmp_path/"document-without-extension"
    attachment(blob,"job.docx")
    request = {"workspace":str(project),"sessionId":"detached",
               "_attachments":[{"id":"file-1","name":"job.docx","path":str(blob)}]}
    created = backend.dispatch({**request,"op":"classic_start","mode":"nontrans","files":[{"path":"file-1"}],
               "_identity":{"key":"local-fixture","model":"local-fixture","provider":"offline",
                            "baseURL":"http://127.0.0.1:1","protocol":"openai-completions"}})
    deadline = time.monotonic()+25
    while time.monotonic() < deadline:
        status = backend.dispatch({**request,"op":"classic_status","job":created["job"]})
        if status["status"] != "running":
            break
        time.sleep(0.15)
    assert status["status"] == "finished", status
    assert (project/status["outputFile"]).is_file()
    assert [p.name for p in project.iterdir()] == ["译禾输出"]


def test_installed_neighbor_loader(tmp_path):
    here = Path(__file__).resolve().parent
    scope = tmp_path/"node_modules/@yeehe"
    plugin, adapters = scope/"dsh-preprocess",scope/"dsh-translation-preview"
    plugin.mkdir(parents=True)
    adapters.mkdir()
    for name in ["backend.py","document_sources.py"]:
        shutil.copy(here/name, plugin/name)
    shutil.copy(here.parents[1]/"term_extractor_app/excel_streaming.py",plugin)
    shutil.copy(here.parent/"translation-preview/text_io.py",adapters)
    workspace = tmp_path/"project"
    workspace.mkdir()
    (workspace/"one.txt").write_text("One selected input",encoding="utf-8")
    env = {**os.environ,"YEEHE_DSH_REPO":str(tmp_path/"missing"),"LOCALAPPDATA":str(tmp_path/"private")}
    req = dict(op="read_rows",file="one.txt",workspace=str(workspace),sessionId="installed")
    result = subprocess.run([sys.executable,"-I","-X","utf8",str(plugin/"backend.py")],input=json.dumps(req).encode(),
                            capture_output=True,env=env,check=True)
    assert json.loads(result.stdout)["data"]["rows"][1]["values"][0] == "One selected input"


def test_window_page_does_not_repeat_a_zero_numbered_header_row():
    from term_extractor_app.excel_streaming import page
    rows = [(number, (f"row-{number}",)) for number in range(13)]
    def numbers(offset):
        result = page(iter(rows), offset, 5, column_offset=0)
        return [row["row"] for row in result["rows"]], result["nextOffset"]
    assert numbers(0) == ([0, 1, 2, 3, 4], 5)
    assert numbers(5) == ([5, 6, 7, 8, 9], 10)
    assert numbers(10) == ([10, 11, 12], None)
    excel = [(number, (f"row-{number}",)) for number in range(1, 14)]
    def excel_numbers(offset):
        result = page(iter(excel), offset, 5, column_offset=0)
        return [row["row"] for row in result["rows"]], result["nextOffset"]
    assert excel_numbers(0) == ([1, 2, 3, 4, 5], 5)
    assert excel_numbers(5) == ([6, 7, 8, 9, 10], 10)


def test_document_snapshot_pages_do_not_repeat_the_last_row(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "state"))
    (project / "lines.txt").write_text("\n".join(f"段落 {i}" for i in range(1, 13)), encoding="utf-8")
    def call(**args):
        return backend.dispatch(dict(op="read_rows", workspace=str(project), sessionId="s", file="lines.txt", limit=5, **args))
    first = call()
    assert [row["row"] for row in first["rows"]] == [0, 1, 2, 3, 4]
    second = call(offset=first["nextOffset"])
    assert [row["row"] for row in second["rows"]] == [5, 6, 7, 8, 9]
    assert second["rows"][0]["values"][0] == "段落 5"


def test_read_rows_pages_columns_and_cell_text_without_changing_processing(tmp_path, monkeypatch):
    project = tmp_path/"project"
    project.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path/"state"))
    name = "wide.tsv"
    records = [[f"row{r}column{c}"+"z"*1200 for c in range(19)] for r in range(20)]
    (project/name).write_text("\n".join("\t".join(values) for values in records), encoding="utf-8")
    def call(op, **args):
        return backend.dispatch(dict(op=op,workspace=str(project),sessionId="s",file=name,**args))
    data = call("read_rows")
    assert sum(len(v) for row in data["rows"] for v in row["values"]) <= 8192
    assert data["nextOffset"] == 2 and data["nextColumnOffset"] == 12
    assert [1, 1] in data["clippedCells"] and data["nextCellOffset"] == 256
    assert call("read_rows",offset=data["nextOffset"])["rows"][0]["values"][0] == records[2][0][:256]
    assert call("read_rows",columnOffset=12)["rows"][0]["values"][0] == records[0][12][:256]
    parts = []
    offset = 0
    while True:
        excerpt = call("read_rows",offset=19,limit=1,columnOffset=18,cellOffset=offset)
        parts.extend(excerpt["rows"][0]["values"])
        if "nextCellOffset" not in excerpt:
            break
        offset = excerpt["nextCellOffset"]
    assert "".join(parts) == records[19][18]
    preview = call("preview",sheet="TSV",column="S",headerRow=0,dataStartRow=1)
    assert call("confirm",taskId=preview["taskId"],scope="地名")["total"] == len(records)
    assert call("batch",taskId=preview["taskId"])["rows"][0]["text"] == records[0][18]


@pytest.mark.parametrize("suffix,modern",[(".doc",".docx"),(".odt",".docx"),(".ppt",".pptx"),(".odp",".pptx"),(".ods",".xlsx")])
def test_converted_legacy_input_preserves_original_and_reports_changes(tmp_path,monkeypatch,suffix,modern):
    workspace = tmp_path/"project"
    workspace.mkdir()
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"state"))
    original_name = "chapter"+suffix
    original = workspace/original_name
    original.write_bytes(b"original data supplied to OfficeKit")
    converted = tmp_path/"converted"
    if modern == ".xlsx":
        from openpyxl import Workbook
        book=Workbook()
        book.active.append(["source"])
        book.active.append(["Moon Harbor"])
        book.save(converted)
        book.close()
    else:
        attachment(converted,"output"+modern)
    (workspace/"other.txt").write_text("Second item",encoding="utf-8")
    refs = [{"id":original_name,"name":original_name,"path":str(converted),"adapterName":"chapter"+modern,
             "projectSource":True,"originalPath":str(original),"version":hashlib.sha256(original.read_bytes()).hexdigest()}]
    req = {"sessionId":"s","workspace":str(workspace),"_attachments":refs}
    def run(op,**args):
        return backend.dispatch(dict(op=op,**req,**args))
    manifest = run("inspect_source")
    assert {f["path"] for f in manifest["files"]} == {original_name,"other.txt"}
    assert all("fileId" not in f for f in manifest["files"])
    assert "Moon Harbor" in [v for row in run("read_rows",file=original_name)["rows"] for v in row["values"]]
    preview = run("preview",file=original_name)
    assert preview["file"] == original_name
    assert run("confirm",taskId=preview["taskId"],scope="地名")["total"]==1
    f = {"path":original_name}
    if modern==".xlsx":
        f["layouts"] = {"Sheet":{"columns":["A"],"headerRow":1,"dataStartRow":2}}
    cfg = classic.mapped_input(workspace,dict(req,files=[f]),backend.scoped_directory(workspace,"s"))
    rows,names = read_source_records(str(workspace),cfg.file_type,"",input_files=cfg.input_files,
                                     file_layouts=cfg.file_layouts,source_names=cfg.source_names)
    assert names == [original_name] and rows[0].file_name == original_name and rows[0].text == "Moon Harbor"
    old = run("preview",file=original_name)
    original.write_bytes(b"changed after preview")
    with pytest.raises(ValueError,match="已变化"):
        run("confirm",taskId=old["taskId"],scope="地名")

import time
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook

from test_review_backend import Worker


@pytest.mark.parametrize("filename", ["quest.odt", "quest.po"])
def test_review_report_after_restarting_document_worker(tmp_path, filename):
    workspace = tmp_path / "project"
    workspace.mkdir()
    worker = Worker(tmp_path, workspace, "reopen-and-export")
    source = tmp_path / "staged"
    options = {"name": filename, "chatFileId": "attachment", "path": str(source)}
    if filename.endswith(".odt"):
        options.update(originalVersion="fixture-source-hash", adapterName="quest.docx")
        with ZipFile(source, "w") as out:
            out.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         '<w:body><w:p><w:r><w:t>Claim reward</w:t></w:r></w:p></w:body></w:document>')
    else:
        source.write_text('msgid ""\nmsgstr "Language: en\\n"\n\nmsgid "领取奖励"\nmsgstr "Claim reward"\n', encoding="utf-8")
    try:
        item, = worker.call("inspectStaged", **options)["files"]
        worker.close()
        worker = Worker(tmp_path, workspace, "reopen-and-export")
        attachment_id = item["attachmentId"]
        assert worker.call("resumeAttachment", id=attachment_id)["filename"] == filename
        run = worker.call("prepare", attachments=[attachment_id], _resources={"targetLanguage":"英语"})
        target, = run["targets"]
        sample, = target["samples"]
        assert sample["source_file"] == filename and sample["target_text"] == "Claim reward"
        assert sample["source_text"] == ("领取奖励" if filename.endswith(".po") else "")
        task, = worker.call("start", runId=run["runId"], mode="traditional", _resources={"targetLanguage":"英语"})["tasks"]
        for _ in range(100):
            if any(s["id"] == task["task_id"] and s["status"] == "completed" for s in worker.call("status")["tasks"]):
                break
            time.sleep(.05)
        assert worker.call("report", taskId=task["task_id"])["counts"] == {"clean":1}
        receipt = worker.call("export", taskId=task["task_id"])
        book = load_workbook(workspace / receipt["outputFile"], read_only=True)
        try:
            assert any(filename in row and "Claim reward" in row for row in book.active.values)
        finally:
            book.close()
    finally:
        worker.close()


def test_attached_monolingual_and_field_paired_documents(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    worker = Worker(tmp_path, workspace, "review-docs")
    en = {"targetLanguage": "英语"}
    try:
        def attach(name, content):
            cache = tmp_path / ("cache-" + name.replace(".", "-"))
            cache.write_text(content, encoding="utf-8")
            return worker.call("inspectStaged", name=name, path=str(cache), chatFileId="local:" + name)["files"][0]

        for name, content in [
            ("lines.srt", "1\n00:00:00,300 --> 00:00:02,000\n<b>Hello</b>\n"),
            ("lines.vtt", "WEBVTT\n\nNOTE\ncomment\n\none\n00:00.300 --> 00:02.000\n<b>Hello</b>"),
            ("text.htm", '<!doctype html><p>Hello</p><script>ignoreMe()</script>'),
            ("text.html", '<style>.secret { color: red; }</style><p>Hello</p>'),
        ]:
            doc = attach(name, content)
            prepared = worker.call("prepare", attachments=[doc["attachmentId"]], _resources=en)
            target, = prepared["targets"]
            sample, = target["samples"]
            assert target["language"] == "英语" and target["total"] == 1
            assert sample["source_text"] == "" and "Hello" in sample["target_text"]
            if name.endswith((".srt", ".vtt")):
                assert sample["target_text"] == "<b>Hello</b>"
        for ext in ("jsonl", "ndjson"):
            doc = attach("sets." + ext, '{"id":"a","src":"开始", "copy":{"en":"Start"}}\n'
                         '{"copy":{"en":"Save"},"src":"保存","id":"b"}\n{"id":"c","src":"空","copy":{"en":""}}')
            key = doc["attachmentId"]
            assert doc["structure"]["headers"] == ["/id", "/src", "/copy/en"]
            page = worker.call("readRows", attachmentId=key, offset=1, limit=1)
            assert page["tables"][0]["rows"] == [{"row": 2, "values": ["b", "保存", "Save"]}]
            with pytest.raises(ValueError, match="指定待审译文字段"):
                worker.call("prepare", attachments=[key], _resources=en)
            mapped = worker.call("prepare", attachments=[key], _resources=en, mappings=[
                {"attachment_id":key,"scope":"table","language":"英语","source_column_index":1,"target_column_index":2}])
            target, = mapped["targets"]
            assert [(row["source_text"], row["target_text"]) for row in target["samples"]] == [("开始","Start"),("保存","Save")]
            assert target["total"] == 2

        po = attach("ui.po", 'msgid ""\nmsgstr "Language: en\\n"\n\nmsgid "打开"\nmsgstr "Open"\n\nmsgid "空"\nmsgstr ""\n')
        gettext = worker.call("prepare", attachments=[po["attachmentId"]], _resources=en)["targets"][0]
        assert [(r["source_text"],r["target_text"]) for r in gettext["samples"]] == [("打开","Open")]
        long = attach("long.po", 'msgid "' + "甲"*327 + '"\nmsgstr "' + "X"*330 + ' tail"\n')
        sample, = long["samples"]
        assert sample["nextTextOffset"] == 320 and len(sample["text"]) == 320
        page = worker.call("readRows", attachmentId=long["attachmentId"], offset=0, limit=1, textOffset=320)
        last, = page["blocks"]
        assert last["text"] == "X"*10+" tail" and last["metadata"]["source_text"] == "甲"*7
        assert page["nextOffset"] is None and "nextTextOffset" not in last
        with pytest.raises(ValueError, match="没有可审校"):
            attach("ui.pot",'msgid "Untranslated"\nmsgstr ""\n')
        ns = 'urn:oasis:names:tc:xliff:document:1.2'
        xml = (f'<xliff xmlns="{ns}" version="1.2"><file source-language="zh-CN" target-language="en-US"><body>'
               '<trans-unit id="r"><source>开始 保存</source><seg-source><mrk mtype="seg" mid="4">开始</mrk>'
               '<mrk mtype="seg" mid="9">保存</mrk></seg-source><target><mrk mtype="seg" mid="9">Save</mrk>'
               '<mrk mtype="seg" mid="4">Start</mrk></target></trans-unit><trans-unit id="skip"><source>空</source>'
               '<target/></trans-unit></body></file></xliff>')
        for ext in ("sdlxliff", "mqxliff"):
            doc = attach("review." + ext, xml)
            key = doc["attachmentId"]
            assert doc["structure"]["target_language"] == "en-US"
            with pytest.raises(ValueError, match="没有可审校"):
                worker.call("prepare", attachments=[key], _resources={"targetLanguage":"日语"})
            with pytest.raises(ValueError, match="没有可审校"):
                worker.call("prepare", attachments=[key], targetLanguages=["en-GB"])
            mapped = worker.call("prepare", attachments=[key], _resources={**en, "sourceLanguage":"中文"})
            target, = mapped["targets"]
            assert target["language"] == "英语" and target["total"] == 2
            assert [(row["source_text"], row["target_text"]) for row in target["samples"]] == [("开始","Start"),("保存","Save")]
        task, = worker.call("start", runId=mapped["runId"], mode="traditional", _resources={**en,"sourceLanguage":"中文"})["tasks"]
        for _ in range(70):
            status = worker.call("status")["tasks"]
            if any(s["id"] == task["task_id"] and s["status"] == "completed" for s in status):
                break
            time.sleep(.06)
        assert worker.call("report", taskId=task["task_id"])["counts"] == {"clean":2}
        report = worker.call("export", taskId=task["task_id"])
        assert (workspace / report["outputFile"]).is_file()
    finally:
        worker.close()

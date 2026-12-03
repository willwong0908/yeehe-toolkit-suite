from __future__ import annotations

import tempfile
import json
import time
import threading
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

from term_extractor_app.ai_review import cache_service, config, database, session_store, workspace_service
from term_extractor_app.ai_review.conversation_routes import router


workspace_prompts: list[str] = []


def _workspace_response(messages: list[dict[str, str]], on_delta=None) -> str:
    prompt = messages[-1]["content"]
    workspace_prompts.append(prompt)
    if "用户直接输入（其中可能混有操作说明；只提取真正待审校的正文）" in prompt:
        direct_text = prompt.split("\n---\n", 1)[1].rsplit("\n---", 1)[0].strip()
        cleaned = direct_text.split("：", 1)[-1].strip() if "：" in direct_text else direct_text
        response = json.dumps({
            "source_language": "none",
            "targets": [{"language": "英语", "mappings": [{
                "attachment_id": "__direct_text__", "target_pointer": "direct:1", "target_text": cleaned,
            }]}],
            "assumptions": ["已分离操作说明与正文。"], "warnings": [], "confidence": 0.97,
            "needs_input": False, "question": "",
        }, ensure_ascii=False)
        if on_delta:
            on_delta("正在整理直接输入。", "reasoning")
            on_delta(response, "content")
        return response
    manifests = json.loads(prompt.split("结构清单：\n", 1)[1])
    attachment_id = next(iter(manifests))
    if "没有原文" in prompt:
        targets = [{"language": "简体中文", "mappings": [{"attachment_id": attachment_id, "scope": "table", "source_column_index": None, "target_column_index": 1}]}]
    else:
        targets = [
            {"language": "简体中文", "mappings": [{"attachment_id": attachment_id, "scope": "table", "source_column_index": 0, "target_column_index": 1}]},
            {"language": "日语", "mappings": [{"attachment_id": attachment_id, "scope": "table", "source_column_index": 0, "target_column_index": 2}]},
        ]
    response = json.dumps({
        "source_language": "英语", "targets": targets, "assumptions": ["Workspace Agent 已确认映射。"],
        "warnings": [], "confidence": 0.97, "needs_input": False, "question": "",
    }, ensure_ascii=False)
    if on_delta:
        on_delta("正在判断文件与列之间的关系。", "reasoning")
        on_delta(response, "content")
    return response


class ConversationApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.initial_threads = set(threading.enumerate())
        workspace_prompts.clear()
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.db_path = root / "data" / "app.sqlite3"
        self.db_path.parent.mkdir(parents=True)
        self.uploads = root / "uploads"
        self.uploads.mkdir()
        self.patches = [
            patch.object(database, "DB_PATH", self.db_path),
            patch.object(config, "DB_PATH", self.db_path),
            patch.object(cache_service, "UPLOADS_DIR", self.uploads),
            patch.object(session_store, "UPLOADS_DIR", self.uploads),
            patch.object(workspace_service, "get_shared_ai_settings", return_value={"selected_model": "configured-model", "api_key": "test-key"}),
            patch.object(workspace_service, "workspace_chat", side_effect=_workspace_response),
        ]
        for item in self.patches:
            item.start()
        database.init_db()
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        for thread in set(threading.enumerate()) - self.initial_threads:
            if getattr(thread, '_target', None) is workspace_service._run_inspection:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive(), 'Workspace worker must stop before removing its test database')
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def test_stream_attachment_uses_bounded_reads_and_preserves_exact_bytes(self) -> None:
        import hashlib
        sid = session_store.create_session()["id"]
        content = (b"source,target\n" * 400000) + b"last-row"
        class BoundedStream(BytesIO):
            def read(self, size=-1):
                self_test.assertGreater(size, 0)
                self_test.assertLessEqual(size, 1024 * 1024)
                return super().read(size)
        self_test = self
        attachment = session_store.add_attachment_stream(sid, "large.csv", BoundedStream(content))
        self.assertEqual(attachment["size_bytes"], len(content))
        self.assertEqual(attachment["file_hash"], hashlib.sha256(content).hexdigest())
        self.assertEqual(Path(attachment["stored_path"]).read_bytes(), content)
        self.assertEqual(attachment["status"], "uploaded")
        self.assertEqual(session_store.get_session(sid)["title"], "large.csv")

    def test_reopen_with_drafts_and_remove_one(self):
        sid = session_store.create_session()["id"]
        url = f"/api/ai-review/conversations/{sid}"
        sent = session_store.add_attachment(sid, "sent.csv", b"sent")
        session_store.mark_attachments_sent(sid, [sent["id"]])
        drafts = [session_store.add_attachment(sid, f"{i}.csv", b"draft") for i in range(24)]
        snapshot = self.client.get(url, params={"composer": True}).json()
        self.assertEqual({a["id"] for a in snapshot["attachments"]}, {a["id"] for a in drafts})
        self.assertNotIn("manifest", snapshot["attachments"][0])
        self.assertEqual(session_store.get_events(sid, snapshot["event_cursor"]), [])
        self.assertEqual(self.client.delete(url + "/attachments/" + drafts[0]["id"]).status_code, 200)
        self.assertTrue(Path(sent["stored_path"]).exists())
        self.assertFalse(Path(drafts[0]["stored_path"]).exists())
        self.assertEqual(len(self.client.get(url, params={"composer": True}).json()["attachments"]), 23)

    def test_failed_stream_does_not_leave_partial_file_or_attachment(self) -> None:
        sid = session_store.create_session()["id"]
        class BrokenStream:
            calls = 0
            def read(self, size):
                self.calls += 1
                if self.calls == 1:
                    return b"partial-data"
                raise OSError("simulated copy failure")
        for stream, error in [(BrokenStream(), OSError), (BytesIO(), ValueError)]:
            with self.assertRaises(error):
                session_store.add_attachment_stream(sid, "broken.xlsx", stream)
            self.assertFalse(list(self.uploads.iterdir()))
            self.assertEqual(session_store.get_pending_attachments(sid), [])

    def test_slow_upload_does_not_block_other_requests_or_parse_document(self) -> None:
        import asyncio
        import httpx
        from term_extractor_app.ai_review import conversation_routes
        sid = session_store.create_session()["id"]
        entered, release = threading.Event(), threading.Event()
        original = session_store.add_attachment_stream
        def slow_copy(*args):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("Upload held the request loop")
            return original(*args)
        app = FastAPI(); app.include_router(router)
        async def verify():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                upload = asyncio.create_task(client.post(f"/api/ai-review/conversations/{sid}/attachments", files={"files": ("large.csv", b"source,target\na,b")}))
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                    response = await asyncio.wait_for(client.get(f"/api/ai-review/conversations/{sid}"), timeout=.8)
                    self.assertEqual(response.status_code, 200)
                finally:
                    release.set()
                    completed = await upload
                self.assertEqual(completed.status_code, 200, completed.text)
                self.assertEqual(completed.json()["attachments"][0]["status"], "uploaded")
        with patch.object(conversation_routes, "add_attachment_stream", side_effect=slow_copy), patch.object(conversation_routes, "build_default_registry", side_effect=AssertionError("Upload must not parse workbook")):
            asyncio.run(verify())

    def test_deleted_conversation_during_inspection_does_not_raise_from_error_handler(self) -> None:
        sid = session_store.create_session()["id"]
        run = session_store.create_workspace_run(sid, model="test", input_signature="test")
        session_store.delete_session(sid)
        with patch.object(workspace_service, "_inspect", side_effect=ValueError("审校会话不存在")):
            workspace_service._run_inspection(sid, run["id"], "", "", [], "")
        self.assertIsNone(session_store.get_session(sid))

    def test_legacy_workbook_manual_mapping_and_original_content_type(self) -> None:
        fixture=Path(__file__).parent/'tests'/'fixtures'/'legacy_review.xls'
        for filename in ('legacy.xls','mislabeled.xlsx'):
            sid=session_store.create_session()["id"]
            response=self.client.post(f"/api/ai-review/conversations/{sid}/attachments",files={"files":(filename,fixture.read_bytes(),'application/octet-stream')})
            self.assertEqual(response.status_code,200,response.text)
            aid=response.json()['attachments'][0]['id']
            route=f"/api/ai-review/conversations/{sid}/attachments/{aid}"
            structure=self.client.get(route+'/structure')
            self.assertEqual(structure.status_code,200,structure.text)
            self.assertEqual(structure.json()['manifest']['structure']['sheets'][0]['name'],'日语')
            mapping={'sheets':[{'sheet_name':'日语','mappings':[{'source_column':0,'target_column':1,'source_language':'英语','target_language':'日语','info_columns':[{'column':2,'category':'备注'}]}]}]}
            configured=self.client.patch(route,json={'mode':'preset','mapping':mapping})
            self.assertEqual(configured.status_code,200,configured.text)
            with patch.object(workspace_service,'workspace_chat',side_effect=AssertionError('Manual mapping must not call model')):
                plan=workspace_service.inspect_workspace_sync(sid)
            self.assertFalse(plan['needs_input'])
            self.assertEqual(len(plan['targets'][0]['units']),3)
            self.assertEqual(plan['targets'][0]['units'][0]['target_text'],'こんにちは\n{player}')

    def test_inline_mapping_preserves_multiple_targets_and_column_languages(self) -> None:
        sid = self.client.post("/api/ai-review/conversations", json={"source_language": "日语", "target_languages": ["日语"]}).json()["session"]["id"]
        workbook = Workbook(); sheet = workbook.active
        sheet.append(["中文", "English", "Portuguese_Brazil", "Custom", "备注"])
        sheet.append(["你好", "Hello", "Olá", "Salut", "问候"])
        buffer = BytesIO(); workbook.save(buffer); workbook.close()
        response = self.client.post(f"/api/ai-review/conversations/{sid}/attachments", files={"files": ("multi.xlsx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        aid = response.json()["attachments"][0]["id"]
        mapping = {"sheets": [{"sheet_name": "Sheet", "mappings": [
            {"source_column": 0, "target_column": 1, "source_language": "简体中文", "target_language": "英语", "info_columns": [{"column": 4, "category": "背景"}]},
            {"source_column": 0, "target_column": 2, "source_language": "简体中文", "target_language": "葡萄牙语（巴西）"},
            {"source_column": 1, "target_column": 3, "source_language": "英语", "target_language": "自定义语种"},
        ]}]}
        route = f"/api/ai-review/conversations/{sid}/attachments/{aid}"
        configured = self.client.patch(route, json={"mode": "preset", "mapping": mapping})
        self.assertEqual(configured.status_code, 200, configured.text)
        for _ in range(2):
            structure = self.client.get(route + "/structure").json()
            self.assertEqual(len(structure["attachment"]["manifest"]["manual_mapping"]["sheets"][0]["mappings"]), 3)
        with patch.object(workspace_service, "workspace_chat", side_effect=AssertionError("Manual mapping must not invoke AI")):
            plan = workspace_service.inspect_workspace_sync(sid)
        targets = {target["language"]: target["units"] for target in plan["targets"]}
        self.assertEqual(set(targets), {"英语", "葡萄牙语（巴西）", "自定义语种"})
        self.assertEqual(targets["英语"][0]["source_text"], "你好")
        self.assertEqual(targets["自定义语种"][0]["source_text"], "Hello")
        self.assertEqual(targets["自定义语种"][0]["metadata"]["source_language"], "英语")
        self.assertEqual(targets["英语"][0]["references"][0]["value"], "问候")
        from term_extractor_app.ai_review.review_service import _build_request_payload
        item = {"id": "test", "source_text": "Hello", "target_text": "Salut", "location": targets["自定义语种"][0]["metadata"]}
        payload = _build_request_payload([item], {"source_language": "日语", "target_language": "日语"})
        self.assertEqual(payload["items"][0]["language"], {"source": "英语", "target": "自定义语种"})

    def test_create_upload_inspect_and_delete_conversation(self) -> None:
        created = self.client.post(
            "/api/ai-review/conversations",
            json={"target_languages": ["简体中文", "日语"]},
        )
        self.assertEqual(created.status_code, 200)
        session_id = created.json()["session"]["id"]
        upload = self.client.post(
            f"/api/ai-review/conversations/{session_id}/attachments",
            files={"files": ("translations.csv", "Source,简体中文,日本語\nHello,你好,こんにちは\n", "text/csv")},
        )
        self.assertEqual(upload.status_code, 200)
        uploaded_id = upload.json()["attachments"][0]["id"]
        self.assertEqual(
            self.client.get(f"/api/ai-review/conversations/{session_id}").json()["session"]["title"],
            "translations.csv",
        )
        renamed = self.client.patch(
            f"/api/ai-review/conversations/{session_id}", json={"title": "每日测验审校"}
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertTrue(renamed.json()["session"]["title_custom"])
        sent = self.client.post(
            f"/api/ai-review/conversations/{session_id}/messages",
            json={
                "text": "",
                "source_language": "英语",
                "target_languages": ["简体中文", "日语"],
                "auto_start": False,
            },
        )
        self.assertEqual(sent.status_code, 200)
        snapshot = None
        for _ in range(40):
            response = self.client.get(f"/api/ai-review/conversations/{session_id}")
            snapshot = response.json()
            if snapshot["session"]["status"] in {"ready", "needs_input", "failed"}:
                break
            time.sleep(0.05)
        self.assertEqual(snapshot["session"]["status"], "ready")
        self.assertEqual(snapshot["session"]["title"], "每日测验审校")
        self.assertIsNotNone(snapshot["attachments"][0]["sent_at"])
        attachment_message = next(item for item in snapshot["messages"] if item["kind"] == "attachment_message")
        self.assertEqual(attachment_message["payload"]["attachments"][0]["id"], uploaded_id)
        event_types = {item["event_type"] for item in session_store.get_events(session_id)}
        self.assertIn("workspace.output_started", event_types)
        self.assertIn("workspace.delta", event_types)
        workspace_message = next(item for item in snapshot["messages"] if item["kind"] == "workspace_report")
        self.assertEqual(workspace_message["payload"]["_thinking_text"], "正在判断文件与列之间的关系。")
        self.assertNotIn("_thinking_text", snapshot["workspace_runs"][0]["plan"])
        plan = snapshot["workspace_runs"][0]["plan"]
        self.assertEqual({item["language"] for item in plan["targets"]}, {"简体中文", "日语"})
        self.assertEqual(len(snapshot["questions"]), 1)
        self.assertEqual(snapshot["questions"][0]["recommended_label"], "确认推荐方案")
        adjusted = self.client.post(
            f"/api/ai-review/conversations/{session_id}/decision",
            json={
                "run_id": snapshot["workspace_runs"][0]["id"],
                "question_id": snapshot["questions"][0]["id"],
                "action": "other",
                "answer": "translations.csv 没有原文，简体中文译文在 B 列",
            },
        )
        self.assertEqual(adjusted.status_code, 200)
        for _ in range(40):
            snapshot = self.client.get(f"/api/ai-review/conversations/{session_id}").json()
            if (
                len(snapshot["workspace_runs"]) >= 2
                and snapshot["workspace_runs"][0]["status"] == "ready"
                and any(item["status"] == "pending" for item in snapshot["questions"])
            ):
                break
            time.sleep(0.05)
        adjusted_plan = snapshot["workspace_runs"][0]["plan"]
        self.assertEqual([item["language"] for item in adjusted_plan["targets"]], ["简体中文"])
        self.assertEqual(adjusted_plan["targets"][0]["units"][0]["target_text"], "你好")
        self.assertEqual(adjusted_plan["targets"][0]["units"][0]["source_text"], "")
        pending_questions = [item for item in snapshot["questions"] if item["status"] == "pending"]
        superseded_questions = [item for item in snapshot["questions"] if item["status"] == "superseded"]
        self.assertEqual(len(pending_questions), 1)
        self.assertEqual(len(superseded_questions), 0)
        delete = self.client.request(
            "DELETE",
            f"/api/ai-review/conversations/{session_id}",
            json={"confirm": True},
        )
        self.assertEqual(delete.status_code, 200)
        self.assertEqual(self.client.get(f"/api/ai-review/conversations/{session_id}").status_code, 404)

    def test_local_attachment_keeps_a_private_review_copy_without_source_path(self) -> None:
        selected_path = Path(self.temp.name) / "selected.csv"
        selected_path.write_text("Source,Target\nHello,你好\n", encoding="utf-8")
        session_id = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        attached = self.client.post(
            f"/api/ai-review/conversations/{session_id}/attachments/local",
            json={"file_path": str(selected_path)},
        )
        self.assertEqual(attached.status_code, 200)
        attachment = attached.json()["attachment"]
        self.assertNotIn("original_path", attachment)
        self.assertTrue(Path(attachment["stored_path"]).is_file())

    def test_delete_requires_confirmation(self) -> None:
        session_id = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        response = self.client.request(
            "DELETE",
            f"/api/ai-review/conversations/{session_id}",
            json={"confirm": False},
        )
        self.assertEqual(response.status_code, 400)

    def test_auto_start_is_saved_per_session_immediately(self) -> None:
        first_session = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        second_session = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        updated = self.client.patch(
            f"/api/ai-review/conversations/{first_session}",
            json={"auto_start": True},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertTrue(updated.json()["session"]["auto_start"])
        first_snapshot = self.client.get(f"/api/ai-review/conversations/{first_session}").json()
        second_snapshot = self.client.get(f"/api/ai-review/conversations/{second_session}").json()
        self.assertTrue(first_snapshot["session"]["auto_start"])
        self.assertFalse(second_snapshot["session"]["auto_start"])

    def test_composer_settings_are_saved_per_session_immediately(self) -> None:
        first_session = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        second_session = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        updated = self.client.patch(
            f"/api/ai-review/conversations/{first_session}",
            json={
                "prompt_template_id": "template-session-one",
                "source_language": "日语",
                "target_languages": ["简体中文", "英语"],
            },
        )
        self.assertEqual(updated.status_code, 200)
        first_snapshot = self.client.get(f"/api/ai-review/conversations/{first_session}").json()
        second_snapshot = self.client.get(f"/api/ai-review/conversations/{second_session}").json()
        self.assertEqual(first_snapshot["session"]["prompt_template_id"], "template-session-one")
        self.assertEqual(first_snapshot["session"]["source_language"], "日语")
        self.assertEqual(first_snapshot["session"]["target_languages"], ["简体中文", "英语"])
        self.assertIsNone(second_snapshot["session"]["prompt_template_id"])
        self.assertEqual(second_snapshot["session"]["source_language"], "auto")
        self.assertEqual(second_snapshot["session"]["target_languages"], ["auto"])

    def test_starting_new_workspace_run_supersedes_old_pending_question(self) -> None:
        session_id = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        first_run = session_store.create_workspace_run(
            session_id, model="configured-model", input_signature="first"
        )
        first_question = session_store.create_question(
            session_id, first_run["id"], "第一次确认", "确认推荐方案"
        )
        second_run = session_store.create_workspace_run(
            session_id, model="configured-model", input_signature="second"
        )
        session_store.create_question(session_id, second_run["id"], "第二次确认", "确认推荐方案")

        questions = self.client.get(f"/api/ai-review/conversations/{session_id}").json()["questions"]
        first = next(item for item in questions if item["id"] == first_question["id"])
        self.assertEqual(first["status"], "superseded")
        self.assertEqual(len([item for item in questions if item["status"] == "pending"]), 1)

    def test_needs_input_question_has_no_false_confirmation(self) -> None:
        session_id = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        run = session_store.create_workspace_run(session_id, model="configured-model", input_signature="needs-input")
        question = session_store.create_question(
            session_id, run["id"], "请补充译文位置", recommended_label=""
        )
        self.assertEqual(question["recommended_label"], "")
        self.assertEqual(question["recommended_value"], "")

    def test_direct_text_followup_reuses_original_payload_and_returns_a_new_workspace_reply(self) -> None:
        session_id = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        session_store.add_message(session_id, "user", "message", "审校英文：Hi, Biby, I love you. Would you love me?")
        first_run = session_store.create_workspace_run(session_id, model="configured-model", input_signature="direct-input")
        session_store.update_workspace_run(
            first_run["id"],
            status="needs_input",
            plan={"source_language": "auto", "targets": [], "needs_input": True, "question": "请说明文本用途。"},
        )
        question = session_store.create_question(session_id, first_run["id"], "请说明文本用途。", recommended_label="")
        response = self.client.post(
            f"/api/ai-review/conversations/{session_id}/decision",
            json={"run_id": first_run["id"], "question_id": question["id"], "action": "other", "answer": "直接审校"},
        )
        self.assertEqual(response.status_code, 200)
        for _ in range(80):
            snapshot = self.client.get(f"/api/ai-review/conversations/{session_id}").json()
            if len(snapshot["workspace_runs"]) >= 2 and snapshot["workspace_runs"][0]["status"] == "ready":
                break
            time.sleep(0.05)
        self.assertEqual(snapshot["workspace_runs"][0]["status"], "ready")
        plan = snapshot["workspace_runs"][0]["plan"]
        self.assertEqual(plan["source_language"], "none")
        self.assertEqual(plan["targets"][0]["units"][0]["target_text"], "Hi, Biby, I love you. Would you love me?")
        self.assertTrue(any(item["kind"] == "workspace_report" for item in snapshot["messages"]))

    def test_pending_attachment_can_be_removed_and_source_can_be_none(self) -> None:
        session_id = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        upload = self.client.post(
            f"/api/ai-review/conversations/{session_id}/attachments",
            files={"files": ("remove.csv", "Source,Target\nHello,你好\n", "text/csv")},
        ).json()
        attachment_id = upload["attachments"][0]["id"]
        removed = self.client.delete(
            f"/api/ai-review/conversations/{session_id}/attachments/{attachment_id}"
        )
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/ai-review/conversations/{session_id}").json()["attachments"], []
        )

        self.client.post(
            f"/api/ai-review/conversations/{session_id}/attachments",
            files={"files": ("translations.csv", "Source,简体中文,日本語\nHello,你好,こんにちは\n", "text/csv")},
        )
        sent = self.client.post(
            f"/api/ai-review/conversations/{session_id}/messages",
            json={"source_language": "none", "target_languages": ["简体中文"]},
        )
        self.assertEqual(sent.status_code, 200)
        snapshot = None
        for _ in range(40):
            snapshot = self.client.get(f"/api/ai-review/conversations/{session_id}").json()
            if snapshot["session"]["status"] in {"ready", "needs_input", "failed"}:
                break
            time.sleep(0.05)
        plan = snapshot["workspace_runs"][0]["plan"]
        self.assertEqual(plan["source_language"], "none")
        self.assertTrue(
            all(not unit["source_text"] for target in plan["targets"] for unit in target["units"])
        )

    def test_pending_excel_structure_can_be_read_before_mapping(self) -> None:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "翻译"
        sheet.append(["原文", "译文", "备注"])
        sheet.append(["Hello", "你好", "首页"])
        stream = BytesIO()
        workbook.save(stream)
        session_id = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        upload = self.client.post(
            f"/api/ai-review/conversations/{session_id}/attachments",
            files={"files": ("mapping.xlsx", stream.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        ).json()
        attachment_id = upload["attachments"][0]["id"]
        response = self.client.get(
            f"/api/ai-review/conversations/{session_id}/attachments/{attachment_id}/structure"
        )
        self.assertEqual(response.status_code, 200)
        structure = response.json()["manifest"]["structure"]
        self.assertEqual(structure["sheets"][0]["name"], "翻译")
        self.assertEqual(
            [item["header"] for item in structure["sheets"][0]["columns"]],
            ["原文", "译文", "备注"],
        )

    def test_new_workspace_message_does_not_include_session_history(self) -> None:
        session_id = self.client.post("/api/ai-review/conversations", json={}).json()["session"]["id"]
        session_store.add_message(session_id, "user", "message", "NOISE_SENTINEL")
        self.client.post(
            f"/api/ai-review/conversations/{session_id}/attachments",
            files={"files": ("independent.csv", "Source,Target\nHello,你好\n", "text/csv")},
        )
        response = self.client.post(
            f"/api/ai-review/conversations/{session_id}/messages",
            json={"source_language": "英语", "target_languages": ["简体中文"]},
        )
        self.assertEqual(response.status_code, 200)
        for _ in range(80):
            snapshot = self.client.get(f"/api/ai-review/conversations/{session_id}").json()
            if workspace_prompts and snapshot["session"]["status"] in {"ready", "needs_input", "failed"}:
                break
            time.sleep(0.05)
        self.assertTrue(workspace_prompts)
        self.assertNotIn("NOISE_SENTINEL", workspace_prompts[-1])
        self.assertIn("普通新消息为空", workspace_prompts[-1])


if __name__ == "__main__":
    unittest.main()

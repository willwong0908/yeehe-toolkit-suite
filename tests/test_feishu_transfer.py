import asyncio
import hashlib
import json
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from services.feishu_transfer import server
from term_extractor_app import feishu_direct
from term_extractor_app.ai_review import database


def test_missing_memoq_denies_group_data():
    assert TestClient(server.app).get("/groups").status_code == 401


@pytest.fixture
def transfer_client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    monkeypatch.setattr(server, "groups", lambda: [{"id": "oc_test", "name": "交付群"}])
    server.app.dependency_overrides[server.authenticated] = lambda: None
    try:
        yield TestClient(server.app)
    finally:
        server.app.dependency_overrides.clear()


def test_group_mapping_survives_concurrency_and_replacement(transfer_client):
    path = "/groups/oc_test/document"
    first,second=str(uuid4()),str(uuid4())
    def reserve(key,old="",new=""):
        return transfer_client.post(path,json={"operation":key,"previous":old,"created":new}).json()
    assert reserve(first)["create"]
    assert reserve(second)["wait"]
    assert reserve(first,new="docA")["document"]=="docA"
    assert reserve(second)["document"]=="docA"
    assert reserve(second,"docA")["create"]
    assert reserve(second,"docA","docB")["document"]=="docB"
    assert reserve(first,"docA")["document"]=="docB"
    assert transfer_client.post("/groups/oc_other/document",json={"operation":first}).json()["create"]


def test_invite_and_approval(transfer_client, tmp_path, monkeypatch):
    (tmp_path / "feishu-transfer.json").write_text('{"bot_app_id":"cli_test"}')
    monkeypatch.setattr(server, "bot_present", lambda _: False)

    def invite(*args):
        assert "user" in args and "create" in args and "cli_test" in args[-1]
        return {"pending_approval_id_list": ["cli_test"]}

    monkeypatch.setattr(server, "cli", invite)
    assert transfer_client.post("/groups/oc_test/prepare").json() == {
        "ready": False,
        "pending": True,
    }
    monkeypatch.setattr(server, "bot_present", lambda _: True)
    assert transfer_client.post("/groups/oc_test/prepare").json() == {"ready": True}


@pytest.mark.parametrize("size", [feishu_direct.LIMIT, feishu_direct.LIMIT + 1, 1024**3])
def test_direct_upload_bytes_and_progress_at_boundary(size):
    block_size = 4 * 1024**2
    chunk = bytes(range(251)) * 1045
    expected, received = hashlib.sha256(), hashlib.sha256()
    parts, progress = [], []

    async def source():
        remaining = size
        while remaining:
            data = chunk[:remaining]
            expected.update(data)
            yield data
            remaining -= len(data)

    async def reply(method, path, identity="user", **options):
        if path == "im/v1/files":
            assert size == feishu_direct.LIMIT and identity == "bot"
            stream = options["files"]["file"][1]
            while data := stream.read(64 * 1024):
                received.update(data)
            return {"file_key": "attachment"}
        assert size > feishu_direct.LIMIT and identity == "user"
        if path.endswith("root_folder/meta"):
            return {"token": "root"}
        if path.endswith("upload_prepare"):
            assert options["json"]["size"] == size
            return {"block_size": block_size, "upload_id": "upload"}
        if path.endswith("upload_part"):
            seq = len(parts)
            data = options["files"]["file"][1]
            assert options["data"] == {"seq": str(seq), "size": str(len(data)), "upload_id": "upload"}
            assert len(data) == min(size - seq * block_size, block_size)
            received.update(data)
            parts.append(len(data))
            return {}
        assert path.endswith("upload_finish")
        assert sum(parts) == size and options["json"]["block_num"] == len(parts)
        return {"file_token": "drive-file"}

    api = feishu_direct.Feishu(None, None)
    api.api = reply
    result = asyncio.run(api.upload("验收.bin", size, source(), progress.append))
    assert result == ("attachment" if size == feishu_direct.LIMIT else "drive-file")
    assert received.digest() == expected.digest()
    assert progress == sorted(set(progress)) and progress[-1] == size


def test_large_delivery_reuses_shared_document_after_retry(transfer_client, tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "deliveries.sqlite")
    monkeypatch.setattr(database, "ensure_directories", lambda: None)
    chat = "oc_test"
    created, appended, permissions, messages = [], [], [], []
    api = feishu_direct.Feishu(None, None)
    api.upload = AsyncMock(side_effect=["file1", "file2", "file3"])
    lookup_error = None

    async def coordinate(entry):
        response = transfer_client.post(f"/groups/{chat}/document", json=entry)
        response.raise_for_status()
        return response.json()

    async def reply(method, path, identity="user", **options):
        if path == "docx/v1/documents":
            created.append("doc" + str(len(created) + 1))
            return {"document": {"document_id": created[-1]}}
        if method == "GET":
            assert path == "docx/v1/documents/doc1"
            if lookup_error:
                raise feishu_direct.FeishuError(lookup_error, "模拟文档状态")
            return {}
        if path.endswith("batch_query"):
            return {"metas": [{"doc_token": item["doc_token"], "url": "https://example.invalid/" + item["doc_token"]}
                              for item in options["json"]["request_docs"]]}
        if path.endswith("/members"):
            permission = options["json"]
            assert permission["member_type"] == "openchat" and permission["member_id"] == chat
            permissions.append((path.split("/")[-2], permission["perm"]))
        elif path.endswith("/children"):
            appended.append((path.split("/")[3], options["json"]["children"][0]["text"]["elements"][0]["text_run"]["content"]))
        else:
            assert path == "im/v1/messages" and identity == "bot"
            payload = options["json"]
            assert payload["receive_id"] == chat and payload["msg_type"] == "text"
            messages.append((payload["uuid"], json.loads(payload["content"])["text"]))
            if len(messages) == 1:
                raise ConnectionError("模拟群消息回执丢失")
            return {"message_id": "sent-" + payload["uuid"]}
        return {}

    api.api = reply
    def deliver(key, filename):
        return asyncio.run(api.deliver(chat, "验收群", filename, feishu_direct.LIMIT + 1, key, None, coordinate))

    first, second, third = (str(uuid4()) for _ in range(3))
    with pytest.raises(ConnectionError):
        deliver(first, "一.bin")
    assert deliver(first, "一.bin") == deliver(first, "一.bin")
    deliver(second, "二.bin")
    lookup_error = 1770002
    with pytest.raises(feishu_direct.FeishuError):
        deliver(third, "三.bin")
    assert created == ["doc1"]
    lookup_error = 1770003
    deliver(third, "三.bin")
    assert api.upload.await_count == 3
    assert created == ["doc1", "doc2"]
    assert appended == [("doc1", "一.bin"), ("doc1", "二.bin"), ("doc2", "三.bin")]
    assert set(permissions) == {("doc1", "edit"), ("doc2", "edit"), ("file1", "view"), ("file2", "view"), ("file3", "view")}
    assert [key for key, _ in messages] == [first, first, second, third]
    assert messages[0] == messages[1]

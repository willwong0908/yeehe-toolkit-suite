import hashlib
import json
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts import atomgit_release_mirror as mirror


def test_mirror_release_streams_installer_separately_from_api_token(tmp_path):
    installer = tmp_path / "译禾小助手-3.1.0-x64.exe"
    installer.write_bytes(b"MZ" * 32768)
    public = "https://atomgit.com/yeehe/desktop/releases/download/assistant-v3.1.0/app.exe"
    signed = "https://obs.example/upload?signature=signed"
    calls = []
    header_key = "x-obs-meta-project-id"

    def request(req, timeout):
        index = len(calls)
        calls.append(req)
        if req.get_method() == "PUT":
            assert req.full_url == signed
            assert req.get_header("Content-length") == str(installer.stat().st_size)
            assert req.get_header(header_key.capitalize()) == "project"
            assert req.data.read(2) == b"MZ"
            assert hashlib.sha256(b"MZ" + req.data.read()).digest() == hashlib.sha256(installer.read_bytes()).digest()
            return BytesIO(b"")
        parsed = urlsplit(req.full_url)
        assert parsed.hostname == "api.atomgit.com"
        assert "team%2Fsub/desktop/releases" in parsed.path
        assert parse_qs(parsed.query)["access_token"] == ["example"]
        if index == 0:
            raise HTTPError(req.full_url, 404, "missing", {}, BytesIO(b""))
        if index == 1:
            assert json.loads(req.data)["tag_name"] == "assistant-v3.1.0"
            payload = {"assets": []}
        elif index == 2:
            assert parse_qs(parsed.query)["file_name"] == [installer.name]
            payload = {"url": signed, "headers": {header_key: "project"}}
        else:
            payload = {"assets": [{"name": installer.name, "browser_download_url": public}]}
        return BytesIO(json.dumps(payload).encode())

    with patch.object(mirror, "build_opener", return_value=Mock(open=request)):
        assert mirror.mirror_installer("team/sub/desktop", "assistant-v3.1.0", installer, "日志", "example") == public
    assert [req.get_method() for req in calls] == ["GET", "POST", "GET", "PUT", "GET"]


def test_rerun_reuses_attachment_without_overwriting(tmp_path):
    installer = tmp_path / "assistant.exe"
    installer.write_bytes(b"MZ")
    url = "https://atomgit.com/owner/name/releases/download/tag/assistant.exe"
    with patch.object(mirror, "_api", return_value={"assets": [{"name": installer.name, "browser_download_url": url}]}) as api:
        assert mirror.mirror_installer("owner/name", "assistant-v3.0.1", installer, "", "x") == url
        assert api.call_count == 1


def test_expiring_or_authenticated_attachment_url_is_not_published():
    asset = {"name": "app.exe", "browser_download_url": "https://obs.example/app.exe?signature=temporary"}
    with pytest.raises(RuntimeError):
        mirror._attachment_url({"assets": [asset]}, "app.exe")

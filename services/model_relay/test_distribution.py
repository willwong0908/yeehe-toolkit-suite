import hashlib

import httpx
import pytest
from fastapi import FastAPI

from . import releases, distribution


def test_patch_failures_never_advance_or_replace_good_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(releases, "ROOT", tmp_path)
    manifest = dict(installer_version="v0.1.1",latest_version="v0.1.1",patches=[])
    asset = dict(name="YeeheAssistant-0.1.1-to-0.1.2.zip", size=3, digest=hashlib.sha256(b"zip").hexdigest())
    release = dict(assets=[asset],published_at="2026-12-11")
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200,content=b"bad"))) as client:
        with pytest.raises(ValueError):
            releases.build(client,manifest,release,"0.1.2")
    assert not list(tmp_path.iterdir())
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200,content=b"zip"))) as client:
        result=releases.build(client,manifest,release,"0.1.2")
        assert result["latest_version"]=="v0.1.2"
        assert result["patch"]["download_url"].startswith(releases.ORIGIN)
        assert manifest["patches"]==[]
        with pytest.raises(ValueError):
            releases.build(client,manifest,release,"0.1.3")


def test_authenticated_feedback_and_release_controls(tmp_path,monkeypatch):
    import asyncio
    monkeypatch.setattr(releases,"ROOT",tmp_path)
    async def run():
        app=FastAPI()
        async def admin(req):
            if not req.headers.get("authorization"):
                raise distribution.HTTPException(401)
        distribution.install(app,admin,lambda req:False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://local") as client:
            assert (await client.get("/admin/releases")).status_code==401
            assert (await client.post("/feedback",json={})).status_code==401
            assert (await client.get("/downloads/index.json")).status_code==404
            assert (await client.get("/assistant-update")).status_code==503
    asyncio.run(run())


def test_suggestion_receipt_reused():
    import asyncio
    digest=hashlib.sha256('["翻译","预览"]'.encode()).hexdigest()
    text=f"[译禾产品建议 {digest}]\n功能：翻译\n建议：预览"
    checked=distribution.validate({"feedback":text})
    def reply(req):
        if "tenant_access_token" in req.url.path:
            return httpx.Response(200,json={"tenant_access_token":"test"})
        assert req.url.path.endswith("/records/search")
        return httpx.Response(200,json={"code":0,"data":{"items":[{"record_id":"recQA","fields":{"反馈":"Version: source\n\n"+text}}]}})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply),base_url="https://local/") as client:
            assert await distribution.receipt(client,{},checked)==("recQA",True)
    asyncio.run(run())

import httpx

from scripts.sync_plugin_repair_issues import sync


def test_mirror_approved_receipt_deduplicates_after_issue_closed():
    fingerprint="a"*64
    env=dict(FEISHU_BASE_APP_TOKEN="baseQA", REPAIR_FEEDBACK_TABLE_ID="tblQA",
             REPAIR_FEEDBACK_VIEW_ID="vewQA", REPAIR_GITHUB_REPO="example/repairs",
             FEISHU_APP_ID="fixture", FEISHU_APP_SECRET="fixture", REPAIR_GITHUB_TOKEN="fixture")
    issues=[]

    def handle(req):
        if req.url.path.endswith("/internal"):
            return httpx.Response(200,json={"tenant_access_token":"fixture"})
        if req.url.path.endswith("/records"):
            assert req.url.params["view_id"]=="vewQA"
            fields={"反馈":f"Version: source\n\n[译禾插件修复 {fingerprint}]\n插件：review\n基线：{fingerprint}\n\nprivate report",
                    "日志":[{"name":f"review-{fingerprint[:12]}.patch"}]}
            return httpx.Response(200,json={"code":0,"data":{"items":[{"record_id":"recA","fields":fields},
                {"record_id":"recB","fields":{"反馈":"普通反馈"}}]}})
        assert req.url.host=="api.github.com"
        assert req.url.path=="/repos/example/repairs/issues"
        if req.method=="GET":
            assert req.url.params["state"]=="all"
            return httpx.Response(200,json=issues)
        import json
        body=json.loads(req.content)["body"]
        assert "recA" in body and fingerprint in body
        assert "private report" not in body
        issues.append({"body":body,"state":"closed"})
        return httpx.Response(201,json={"html_url":"https://github.com/example/repairs/issues/1"})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert sync(env,client)==[f"待同步 review {fingerprint}"]
        assert not issues
        assert sync(env,client,True)==["https://github.com/example/repairs/issues/1"]
        assert sync(env,client,True)==[]
        assert len(issues)==1

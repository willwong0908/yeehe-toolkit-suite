import json

import httpx
import pytest

from services.model_relay import evolve_probe as probe


def test_synthetic_probe_writes_once_and_only_reads_scoped_proposals(tmp_path):
    receipt = tmp_path / "run.json"
    calls = []
    agent_id = None
    status = "running"

    def handler(req):
        nonlocal agent_id
        action = req.url.params["Action"].removeprefix("CasePlatformV1SelfEvolve")
        body = json.loads(req.content)
        calls.append(action)
        assert str(req.url).startswith(probe.ENDPOINT + "?")
        assert req.headers["Authorization"] == "Bearer synthetic"
        if action == "RegisterCapabilityMap":
            assert body["runtime"] == body["connector"] == "dsh"
            agent_id = body["agent_id"]
            info = {"CapabilityId": "cap_demo"}
        elif action == "UpdateCapability":
            assert body["auto_apply"] is False
            info = {"Capability": {"auto_apply": False, "target_id": probe.TARGET}}
        elif action == "ImportSessions":
            assert body["agent_id"] == agent_id and body["capability_id"] == "cap_demo"
            assert [s["session_id"] for s in body["sessions"]] == body["session_ids"]
            assert all(s["source"] == "dsh" and s["turn_count"] == 3 for s in body["sessions"])
            info = {"ImportId": "ep_demo"}
        elif action == "GetImportStatus":
            assert body == {"import_id": "ep_demo"}
            info = {"ImportRun": {"agent_id": agent_id, "status": status}}
        else:
            assert action == "GetProposal" and body == {"import_id": "ep_demo"}
            info = {"Proposals": [{"proposal_id": "p_example", "expressions": [
                {"target": {"target_id": probe.TARGET}, "evidence": ["synthetic-r1"]}]}]}
        return httpx.Response(200, json={"ResponseMetadata": {}, "Result": info})

    with httpx.Client(transport=httpx.MockTransport(handler), headers={"Authorization": "Bearer synthetic"}) as client:
        def call(action, payload):
            return probe.request(client, action, payload)

        assert probe.start(call, receipt)["status"] == "submitted"
        with pytest.raises(FileExistsError):
            probe.start(call, receipt)
        assert probe.read(call, receipt)["status"] == "pending"
        status = "completed"
        assert probe.read(call, receipt)["proposals"][0]["proposal_id"] == "p_example"
    assert calls.count("ImportSessions") == 1


def test_missing_key_or_provider_rejection_never_reports_success(tmp_path, monkeypatch):
    receipt = tmp_path / "run.json"
    monkeypatch.delenv("EVOLVE_API_KEY", raising=False)
    assert probe.main(["start", str(receipt)]) == 2 and not receipt.exists()
    receipt.write_text(json.dumps({"request_id":probe.training_packet()["request_id"], "agent_id":"a", "import_id":"ep"}))
    with pytest.raises(ValueError, match="verify"):
        probe.read(lambda *_: {"ImportRun":{"agent_id":"foreign","status":"completed"}}, receipt)
    with httpx.Client(transport=httpx.MockTransport(lambda _:httpx.Response(403))) as client:
        with pytest.raises(ValueError, match="403"):
            probe.request(client,"register_capability_map",{})

"""Probe the published Evolve actions with a dedicated DSH agent and synthetic history."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

import httpx

from .evolve_shadow import training_packet

ENDPOINT = "https://prompt-pilot.cn-beijing.volces.com/case-platform"
TARGET = "dsh.review.project_rules"


def field(obj, name):
    pascal = "".join(part.capitalize() for part in name.split("_"))
    return obj.get(name, obj.get(pascal))


def required_id(obj, name):
    value = field(obj, name)
    if not isinstance(value, str) or not re.fullmatch(r"[\w.:-]{1,200}", value):
        raise ValueError(f"missing or invalid {name}")
    return value


def request(client, action, payload):
    name = "CasePlatformV1SelfEvolve" + "".join(part.capitalize() for part in action.split("_"))
    response = client.post(ENDPOINT, params={"Action": name}, json=payload)
    try:
        body = response.json()
    except ValueError:
        raise ValueError(f"{action} returned a non-JSON response (HTTP {response.status_code})") from None
    meta = field(body, "response_metadata") or {}
    error = field(meta, "error") or {}
    if response.is_error or error:
        # Provider messages may echo a request. Keep only stable symbolic codes.
        code = field(error, "code") if isinstance(error, dict) else None
        detail = f", {code}" if isinstance(code, str) and re.fullmatch(r"[A-Za-z][\w.-]{0,70}", code) else ""
        raise ValueError(f"{action} rejected (HTTP {response.status_code}{detail})")
    result = field(body, "result")
    if not isinstance(result, dict):
        raise ValueError(f"{action} returned no result")
    return result


def start(call, receipt):
    packet = training_packet()
    agent = str(uuid4())
    target = {"target_id": TARGET, "display_name": "DSH synthetic review rules",
              "surface_type": "prompt_text", "content_shape": "text", "supported_ops": ["append"],
              "actuation": "connector_actuator", "file_path": "/synthetic/REVIEW.md",
              "folder_path": "/synthetic", "usable": True}
    state = {"agent_id": agent, "request_id": packet["request_id"]}
    # Reserve before making any remote write, including when the provider times out.
    with receipt.open("x", encoding="utf-8") as f:
        json.dump(state, f)
    reg = call("register_capability_map", {"agent_id": agent, "display_name": "DSH synthetic review probe",
               "runtime": "dsh", "connector": "dsh", "environment": "prod", "targets": [target], "refresh": False})
    cap = required_id(reg, "capability_id")
    result = call("update_capability", {"agent_id": agent, "environment": "prod",
                  "target_id": TARGET, "auto_apply": False})
    capability = field(result, "capability") or {}
    if field(capability, "target_id") != TARGET or field(capability, "auto_apply") is not False:
        raise ValueError("Evolve did not confirm the proposal-only target")
    sessions = []
    for item in packet["history"]:
        turns = [{"role": "user", "text": item["source_text"] + " → " + item["target_text"]},
                 {"role": "assistant", "text": item["issue"]}, {"role": "user", "text": item["reason"]}]
        sessions.append({"session_id": item["result_id"], "source": "dsh", "privacy": "redacted",
                         "model": "synthetic", "turn_count": len(turns), "turns": turns})
    result = call("import_sessions", {"agent_id": agent, "capability_id": cap, "environment": "prod",
                  "model": "auto", "sessions": sessions, "limit": len(sessions), "format": "jsonl",
                  "session_ids": [item["session_id"] for item in sessions]})
    state["import_id"] = required_id(result, "import_id")
    pending = receipt.with_name(receipt.name + "." + agent + ".tmp")
    pending.write_text(json.dumps(state), encoding="utf-8")
    pending.replace(receipt)
    return {"status": "submitted", **state}


def read(call, receipt):
    state = json.loads(receipt.read_text(encoding="utf-8"))
    if state.get("request_id") != training_packet()["request_id"]:
        raise ValueError("receipt does not match this synthetic training history")
    agent = required_id(state, "agent_id")
    job = required_id(state, "import_id")
    run = field(call("get_import_status", {"import_id": job}), "import_run") or {}
    if field(run, "agent_id") != agent or field(run, "import_id") not in (None, job):
        raise ValueError("unable to verify the import belongs to this synthetic agent")
    status = field(run, "status")
    if not isinstance(status, str) or not status.strip():
        raise ValueError("missing import status")
    if status == "failed":
        raise ValueError("Evolve analysis failed")
    if status != "completed":
        return {"status": "pending", "provider_status": status, **state}
    proposals = field(call("get_proposal", {"import_id": job}), "proposals")
    if not isinstance(proposals, list):
        raise ValueError("missing proposal list")
    for proposal in proposals:
        if (not isinstance(proposal, dict) or field(proposal, "agent_id") not in (None, agent)
                or field(proposal, "import_id") not in (None, job)):
            raise ValueError("unexpected proposal scope")
        for expression in field(proposal, "expressions") or []:
            if field(field(expression, "target") or {}, "target_id") != TARGET:
                raise ValueError("unexpected expression target")
    # Evidence remains in the provider's original shape for independent review.
    # A completed, empty import is a valid observation, never a learned rule.
    return {"status": "completed", **state, "proposals": proposals}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("start", "read"))
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args(argv)
    key = os.environ.get("EVOLVE_API_KEY")
    if not key:
        print("Missing EVOLVE_API_KEY; no request sent.", file=sys.stderr)
        return 2
    try:
        with httpx.Client(headers={"Authorization": "Bearer " + key, "X-Top-Account-Id": "",
                                   "X-Top-User-Id": "0"}, timeout=30, follow_redirects=False) as client:
            op = start if args.command == "start" else read
            report = op(lambda action, payload: request(client, action, payload), args.receipt)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except httpx.HTTPError as exc:
        print(f"Probe incomplete: gateway transport failed ({type(exc).__name__})", file=sys.stderr)
        return 2
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"Probe incomplete: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

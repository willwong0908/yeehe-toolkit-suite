"""Feishu member association for MT staff. The Feishu identity survives a login rename."""
import hashlib
import json
import logging
import re
import socket

from fastapi import HTTPException

SOCKET = "/run/yeehe-mt-models.sock"


def account(uid):
    return hashlib.sha256(uid.encode()).hexdigest()


def request(**payload):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(3)
            client.connect(SOCKET)
            client.sendall(json.dumps(payload).encode()+b"\n")
            with client.makefile("rb") as stream:
                result = json.loads(stream.readline(1024*1024))
        if not isinstance(result, dict):
            raise ValueError()
    except (OSError, AttributeError, ValueError):
        raise HTTPException(503, "飞书通讯录暂时不可用，请稍后重试。") from None
    if "error" in result:
        detail = {"duplicate": "该飞书成员已关联其他账号。", "inactive": "该飞书成员未在当前通讯录中。",
                  "conflict": "账号关联已变化，请刷新后重试。"}.get(result["error"]) if isinstance(result["error"], str) else None
        raise HTTPException(409 if detail else 503, detail or "无法核实飞书成员关联，请刷新后重试。")
    return result


def listing(result):
    try:
        directory = request(op="list")
        links, members = directory.get("links"), directory.get("people")
        if (not isinstance(links, dict) or not isinstance(members, list)
                or any(not isinstance(k, str) or not k or not isinstance(v, str) or not v
                       for k, v in links.items())):
            raise ValueError("invalid directory")
        people = {}
        for member in members:
            if (not isinstance(member, dict) or not isinstance(member.get("id"), str)
                    or not member["id"] or member["id"] in people
                    or not isinstance(member.get("name"), str)):
                raise ValueError("invalid directory member")
            people[member["id"]] = {"id": member["id"], "name": member["name"]}
        linked = set(links.values())
        if len(linked) != len(links):
            raise ValueError("duplicate association")
    except (HTTPException, ValueError):
        result["directory_error"] = "暂时无法读取飞书通讯录。"
        return result
    result["available_people"] = [p for k,p in people.items() if k not in linked]
    for user in result["users"]:
        key = links.get(account(user["uid"]))
        user["person"] = people.get(key)
        user["inactive"] = bool(key and key not in people)
    return result


def bind(uid, person_id):
    if not isinstance(person_id, str) or not re.fullmatch("[a-f0-9]{64}", person_id):
        raise HTTPException(400, "请选择飞书成员。")
    key = account(uid)
    try:
        result = request(op="bind", account=key, person=person_id)
        if result.get("person") != person_id:
            raise HTTPException(503, "未能核实飞书成员关联。")
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        # The first call may have committed. Confirm the exact active pair
        # without repeating a write or assigning a different employee.
        current = request(op="list")
        links, people = current.get("links"), current.get("people")
        if not isinstance(links,dict) or links.get(key) != person_id or not isinstance(people,list):
            raise
        if sum(isinstance(p, dict) and p.get("id")==person_id for p in people) != 1:
            raise
    logging.getLogger("uvicorn.error").info("MT Feishu member linked account=%s", key[:12])
    return {"person":person_id}


def remove(uid):
    key = account(uid)
    try:
        if request(op="delete", account=key).get("deleted") is not True:
            raise HTTPException(503, "未核实飞书成员关联是否已解除。")
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        links = request(op="list").get("links")
        if not isinstance(links, dict) or key in links:
            raise

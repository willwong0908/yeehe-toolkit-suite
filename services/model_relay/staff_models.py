"""Model-only access for MT staff. The Feishu identity survives a login rename."""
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
        raise HTTPException(503, "飞书模型服务暂时不可用，请稍后重试。") from None
    if "error" in result:
        detail = {"duplicate": "该飞书成员已关联其他账号。", "inactive": "该飞书成员未在当前通讯录中。",
                  "conflict": "账号或等级已变化，请刷新后重试。"}.get(result["error"])
        raise HTTPException(409 if detail else 503, detail or "无法核实模型配置，请刷新后重试。")
    return result


def listing(result):
    try:
        directory = request(op="list")
    except HTTPException:
        result["model_error"] = "暂时无法读取飞书模型配置。"
        return result
    linked = set(directory["links"].values())
    people = {p["id"]: p for p in directory["people"]}
    result["available_people"] = [p for k,p in people.items() if k not in linked]
    for user in result["users"]:
        key = directory["links"].get(account(user["uid"]))
        user["person"] = people.get(key)
        user["inactive"] = bool(key and key not in people)
    return result


def set_model(uid, choice):
    if (not isinstance(choice, dict) or type(choice.get("advanced")) is not bool
            or type(choice.get("previous")) is not bool or not isinstance(choice.get("person"),str)
            or not re.fullmatch("[a-f0-9]{64}", choice["person"])):
        raise HTTPException(400, "请选择飞书成员及账号等级。")
    result = request(op="set", account=account(uid), person=choice["person"],
                     advanced=choice["advanced"], previous=choice["previous"])
    if result.get("advanced") is not choice["advanced"]:
        raise HTTPException(503, "模型切换未核实，请刷新查看。")
    logging.getLogger("uvicorn.error").info("MT model changed uid=%r advanced=%s", uid, result["advanced"])
    return result


def remove(uid):
    if request(op="delete", account=account(uid)).get("deleted") is not True:
        raise HTTPException(503, "未核实模型授权是否已撤销。")

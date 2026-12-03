"""Scheduled user authorization check for the file-transfer gateway."""

import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


ROOT = Path(__file__).resolve().parent
BEIJING = timezone(timedelta(hours=8))


class FeishuError(RuntimeError):
    """Only sanitized operation and error codes may be stored or logged."""


def beijing_time(value):
    return value.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M")


def run_check(state, *, now, status, probe, notify):
    state["checked_at"] = now.isoformat()
    try:
        # Only a user API call triggers lark-cli's refresh. Read status afterwards.
        if not probe().get("open_id"):
            raise ValueError("missing user identity")
        user = status()["identities"]["user"]
        granted = datetime.fromisoformat(user["grantedAt"].replace("Z", "+00:00"))
        refresh_end = datetime.fromisoformat(user["refreshExpiresAt"].replace("Z", "+00:00"))
        access_end = datetime.fromisoformat(user["expiresAt"].replace("Z", "+00:00"))
        deadline = granted + timedelta(days=365)
        if "offline_access" not in user.get("scope", "").split() or refresh_end <= now:
            raise ValueError("no usable offline authorization")
        if refresh_end <= access_end and refresh_end < deadline - timedelta(minutes=5):
            raise ValueError("no separate refresh window")
    except (RuntimeError, ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as exc:
        state["check_error"] = str(exc) if isinstance(exc, FeishuError) else type(exc).__name__
        count = state["failures"] = state.get("failures", 0) + 1
        first = state.setdefault("first_failure_at", now.isoformat())
        if count < 2 or state.get("failure_notified"):
            return
        marker, value = "failure_notified", True
        since = beijing_time(datetime.fromisoformat(first))
        message = (f"飞书文件传输自北京时间 {since} 起已连续两次未能确认共享账号可续签。"
                   "请检查广州网关与飞书的连接。若提示需要重新授权，请用共享传输账号完成授权。")
    else:
        state.update(
            failures=0,
            last_success_at=now.isoformat(),
            granted_at=granted.isoformat(),
            refresh_expires_at=refresh_end.isoformat(),
        )
        for key in ("first_failure_at", "failure_notified", "check_error"):
            state.pop(key, None)
        marker, value = "expiry_notified_for", granted.isoformat()
        if now < deadline - timedelta(days=14) or state.get(marker) == value:
            state.pop("alert_pending", None)
            state.pop("alert_error", None)
            return
        message = (f"飞书文件传输共享账号的年度授权将于北京时间 {beijing_time(deadline)} 到期。"
                   "请在到期前用公司共享传输账号重新授权，以便同事继续发送文件。")

    # Mark delivered only after Feishu confirms the bot message.
    try:
        notify(message)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        state["alert_pending"] = True
        state["alert_error"] = str(exc) if isinstance(exc, FeishuError) else type(exc).__name__
    else:
        state[marker] = value
        state.pop("alert_pending", None)
        state.pop("alert_error", None)


def cli(*args):
    result = subprocess.run(
        [str(ROOT / "bin/lark-cli"), "--profile", "file-transfer", *args],
        capture_output=True, timeout=90,
    )
    raw = result.stdout.strip() or result.stderr.strip()
    payload = json.loads(raw[raw.index(b"{"):])
    if not isinstance(payload, dict):
        raise FeishuError("unexpected Feishu response")
    if result.returncode or payload.get("ok") is False or payload.get("code", 0):
        error = payload.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        code = code or payload.get("code")
        raise FeishuError(f"Feishu {code}" if type(code) is int else "Feishu CLI error")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise FeishuError("unexpected Feishu response data")
    return data


def notify_owner(message):
    recipient = (ROOT / "data/renewal-recipient").read_text().strip()
    if not re.fullmatch(r"o[cu]_[A-Za-z0-9]+", recipient):
        raise ValueError("invalid notification recipient")
    id_type = "chat_id" if recipient.startswith("oc_") else "open_id"
    body = {
        "receive_id": recipient,
        "msg_type": "text",
        "content": json.dumps({"text": message}),
        "uuid": str(uuid5(NAMESPACE_URL, "yeehe-feishu-renewal:" + recipient + message)),
    }
    reply = cli(
        "api", "POST", "/open-apis/im/v1/messages", "--as", "bot",
        "--params", json.dumps({"receive_id_type": id_type}), "--data", json.dumps(body),
    )
    if not reply.get("message_id"):
        raise RuntimeError("missing Feishu message receipt")


def main():
    import fcntl

    os.umask(0o077)
    path = ROOT / "data/renewal-state.json"
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            state = json.loads(path.read_text())
        except FileNotFoundError:
            state = {}
        run_check(
            state,
            now=datetime.now(timezone.utc),
            status=lambda: cli("auth", "status"),
            probe=lambda: cli("api", "GET", "/open-apis/authen/v1/user_info", "--as", "user"),
            notify=notify_owner,
        )
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
            temp_path = Path(out.name)
            try:
                json.dump(state, out)
                out.flush()
                os.fsync(out.fileno())
            except BaseException:
                temp_path.unlink(missing_ok=True)
                raise
        try:
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)
        print(f"checked_at={state['checked_at']} failures={state['failures']} "
              f"alert_pending={bool(state.get('alert_pending'))}", flush=True)


if __name__ == "__main__":
    main()

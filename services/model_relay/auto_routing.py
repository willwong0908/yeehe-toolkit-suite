"""Primary/fallback Auto routing and server-only provider configuration."""
import base64
import hashlib
import hmac
import json
import os
import re
from datetime import date
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi import HTTPException

from .ledger import BEIJING

PROVIDERS = {
    "ark": ("火山方舟", "https://ark.cn-beijing.volces.com/api/plan/v3", ("ark-code-latest",), "YEEHE_ARK_TEAM_KEY"),
    "deepseek": ("DeepSeek", "https://api.deepseek.com", ("deepseek-v4-pro", "deepseek-flash"), "YEEHE_DEEPSEEK_TEAM_KEY"),
}
# State Council holiday notices for 2026 and 2027. Weekends always qualify.
HOLIDAYS = """2026-01-01..2026-01-03 2026-02-15..2026-02-23 2026-04-04..2026-04-06
2026-05-01..2026-05-05 2026-06-19..2026-06-21 2026-09-25..2026-09-27 2026-10-01..2026-10-07
2027-01-01..2027-01-03 2027-02-05..2027-02-13 2027-04-03..2027-04-05
2027-05-01..2027-05-05 2027-06-09 2027-09-15 2027-10-01..2027-10-07"""
DEFAULTS = {"ark":"ark-code-latest", "deepseek":"deepseek-v4-pro"}
SPECIALIST_MODELS = ("doubao-seed-2.0-mini", "deepseek", "kimi-k3.1-pro", "glm-5.3-flash")
DEEPSEEK_PEAK_MODEL = "deepseek-v4.1-flash-economy"
DEEPSEEK_OFFPEAK_MODEL = "deepseek-flash"
PLAN_RATE = dict(input=0, output=0, cache_read=0, cache_write=0)
# DeepSeek prices in CNY per million tokens in the off-peak window.
RATES = {"deepseek-v4-pro":(0.15, 4.5, 13.5), "deepseek-flash":(0.02, 1, 4)}


def vault(master, purpose):
    return Fernet(base64.urlsafe_b64encode(hmac.digest(master.encode(), purpose.encode(), hashlib.sha256)))


def holiday_ranges(value):
    if not isinstance(value, str) or len(value) > 8000:
        raise ValueError("节假日清单无效")
    ranges = []
    for entry in value.split():
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:\.\.\d{4}-\d{2}-\d{2})?", entry):
            raise ValueError("日期格式应为 YYYY-MM-DD 或起止日期之间用 .. 连接")
        a, b = date.fromisoformat(entry.split("..")[0]), date.fromisoformat(entry.split("..")[-1])
        if b < a:
            raise ValueError("节假日结束日早于开始日")
        ranges.append((a, b))
    return ranges


def period(at, holidays):
    local = at.astimezone(BEIJING)
    if local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18):
        try:
            ranges = holiday_ranges(holidays)
        except ValueError:
            ranges = holiday_ranges(HOLIDAYS)
        if not any(a <= local.date() <= b for a, b in ranges):
            return "peak"
    return "offpeak"


def native_rate(model, slot):
    read, normal, output = RATES[model]
    multiplier = 2 if slot == "peak" else 1
    return dict(input=normal*multiplier, output=output*multiplier,
                cache_read=read*multiplier, cache_write=normal*multiplier)


class Routing:
    def __init__(self, ledger, master):
        self.db = ledger.db
        self.cipher = vault(master, "auto-provider-credentials-v1")
        with self.db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS auto_config(id INTEGER PRIMARY KEY, settings TEXT NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS auto_keys(provider TEXT PRIMARY KEY, sealed BLOB NOT NULL)")

    def settings(self):
        with self.db() as c:
            row = c.execute("SELECT settings FROM auto_config WHERE id=1").fetchone()
        stored = json.loads(row[0]) if row else {}
        return {**{p:stored.get(p, model) for p,model in DEFAULTS.items()},
                "holidays":stored.get("holidays", HOLIDAYS)}

    def key(self, provider):
        with self.db() as c:
            row = c.execute("SELECT sealed FROM auto_keys WHERE provider=?", (provider,)).fetchone()
        if row:
            return self.cipher.decrypt(row[0]).decode()
        env = PROVIDERS[provider][3]
        path = os.environ.get(env + "_FILE")
        if path:
            try:
                return Path(path).read_text().strip()
            except FileNotFoundError:
                return ""
        return os.environ.get(env, "").strip()

    def describe(self):
        cfg = self.settings()
        return {**cfg, "primary":"ark", "fallback":"deepseek", "providers":{
            p:{"label":v[0], "base":v[1], "models":v[2], "configured":bool(self.key(p))}
            for p,v in PROVIDERS.items()}}

    def save(self, body):
        if not isinstance(body, dict) or any(not isinstance(body.get(k), str) for k in DEFAULTS):
            raise HTTPException(400, "缺少路由设置")
        cfg = {k:body[k] for k in DEFAULTS}
        if any(cfg[p] not in v[2] for p,v in PROVIDERS.items()):
            raise HTTPException(400, "无效的上游模型")
        keys = body.get("keys", {})
        if not isinstance(keys, dict) or any(p not in PROVIDERS or not isinstance(k,str)
                or not re.fullmatch(r"[!-~]{8,512}", k) for p,k in keys.items()):
            raise HTTPException(400, "无效的上游 Key")
        cfg["holidays"] = self.settings()["holidays"]
        with self.db() as c:
            c.execute("INSERT OR REPLACE INTO auto_config VALUES(1,?)", (json.dumps(cfg),))
            for p,k in keys.items():
                c.execute("INSERT OR REPLACE INTO auto_keys VALUES(?,?)",(p,self.cipher.encrypt(k.encode())))
        return self.describe()

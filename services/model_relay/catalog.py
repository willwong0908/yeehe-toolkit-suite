"""Private upstream connections, discovery and atomic publication of model routes."""
import json
import math
import os
import time
import uuid
from datetime import datetime
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from .auto_routing import (DEEPSEEK_OFFPEAK_MODEL, DEEPSEEK_PEAK_MODEL, PLAN_RATE,
                           PROVIDERS, SPECIALIST_MODELS, native_rate, period)
from .ledger import BEIJING

from .capabilities import capacity, declared

ARK_SOURCE = "ARK_PLAN"
DEFAULT_BASE = "https://api-slb.rayinai.com/v1"


def advertised_output_limit(info):
    # Context window is shared by input and output and cannot serve as this limit.
    provider = info.get("top_provider")
    values = [info.get("max_output_tokens"), info.get("max_completion_tokens")]
    if isinstance(provider, dict):
        values.append(provider.get("max_completion_tokens"))
    return min((n for n in values if type(n) is int and 0 < n <= 2147483647), default=None)


def base_url(value):
    try:
        url = urlsplit(str(value).strip())
        if (url.scheme != "https" or not url.hostname or url.username or url.password or
                url.query or url.fragment or "\\" in str(value)):
            raise ValueError
        _ = url.port
    except ValueError:
        raise HTTPException(400, "请填写完整的 HTTPS 基站地址")
    path = url.path.rstrip("/") or "/v1"
    return f"https://{url.netloc}{path}"


class Catalog:
    def __init__(self, db, defaults, rates, *, routing=None, capacities=None):
        self.db, self.defaults, self.rates = db, defaults, rates
        self.routing = routing
        self.capacities = capacities
        self.drafts = {}
        with db.db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY,base TEXT NOT NULL,secret TEXT,revision INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS routes(model TEXT PRIMARY KEY,source TEXT NOT NULL,rate TEXT);
            CREATE TABLE IF NOT EXISTS model_capacities(base TEXT,model TEXT,data TEXT NOT NULL,PRIMARY KEY(base,model));
            CREATE TABLE IF NOT EXISTS model_output_limits(base TEXT,model TEXT,output_limit INTEGER NOT NULL,PRIMARY KEY(base,model));
            """)
            for model, source in defaults.items():
                created = c.execute("INSERT OR IGNORE INTO sources(id,base) VALUES(?,?)",(source,DEFAULT_BASE)).rowcount
                if created:
                    for m, group in defaults.items():
                        if group == source:
                            c.execute("INSERT OR IGNORE INTO routes VALUES(?,?,?)",(m,source,None))

            if routing is not None:
                c.execute("INSERT OR IGNORE INTO sources(id,base) VALUES(?,?)",(ARK_SOURCE, PROVIDERS["ark"][1]))
                for model in SPECIALIST_MODELS:
                    added = c.execute("INSERT OR IGNORE INTO routes VALUES(?,?,NULL)",(model,ARK_SOURCE)).rowcount
                    if added:
                        c.execute("INSERT OR IGNORE INTO switches VALUES(?,1,1)",(model,))

    def sources(self):
        with self.db.db() as c:
            return [dict(id=r["id"],base=r["base"],label=r["id"] if r["id"] in self.defaults.values() else "Key · "+r["suffix"])
                    for r in c.execute("SELECT id,base,substr(secret,-4) AS suffix FROM sources WHERE id<>? ORDER BY rowid",(ARK_SOURCE,))]

    def route(self, row):
        if row is None:
            return None
        if row["source"] == ARK_SOURCE:
            provider, upstream, rate = "ark", row["model"], PLAN_RATE
            if upstream == "deepseek":
                slot = period(datetime.now(BEIJING), self.routing.settings()["holidays"])
                if slot == "peak":
                    upstream = DEEPSEEK_PEAK_MODEL
                else:
                    provider, upstream = "deepseek", DEEPSEEK_OFFPEAK_MODEL
                    rate = native_rate(upstream, slot)
            return dict(capabilities=self.limits(PROVIDERS[provider][1],upstream),id=row["model"], upstream_model=upstream, source=ARK_SOURCE,
                        base=PROVIDERS[provider][1], key=self.routing.key(provider), rate=rate,
                        translation=bool(row["translation"]), review=bool(row["review"]))
        key = row["secret"] or os.getenv("RAYIN_"+row["source"]+"_KEY","")
        rate = json.loads(row["rate"]) if row["rate"] else self.rates.get(row["model"]) if row["base"] == DEFAULT_BASE else None
        return dict(capabilities=self.limits(row["base"],row["model"]),id=row["model"],source=row["source"],base=row["base"],key=key,rate=rate,output_limit=row["output_limit"],
                    translation=bool(row["translation"]),review=bool(row["review"]))

    def limits(self, base, model):
        with self.db.db() as c:
            row = c.execute("SELECT data FROM model_capacities WHERE base=? AND model=?",(base,model)).fetchone()
        return capacity(base,model,self.capacities,json.loads(row[0]) if row else None)

    query = """SELECT r.*,s.base,s.secret,w.translation,w.review,l.output_limit FROM routes r
               JOIN sources s ON r.source=s.id LEFT JOIN switches w ON w.model=r.model
               LEFT JOIN model_output_limits l ON l.base=s.base AND l.model=r.model"""

    def get(self, model):
        with self.db.db() as c:
            return self.route(c.execute(self.query+" WHERE r.model=?",(model,)).fetchone())

    def models(self):
        with self.db.db() as c:
            routes = [self.route(r) for r in c.execute(self.query+" ORDER BY r.rowid")]
        return [dict(id=r["id"],source=r["source"],priced=bool(r["rate"]),configured=bool(r["key"]),
                     translation=r["translation"],review=r["review"],**r["capabilities"]) for r in routes]

    async def discover(self, body, client):
        sid = body.get("source")
        if sid is not None and not isinstance(sid,str):
            raise HTTPException(400,"模型来源无效")
        base = base_url(body.get("base",DEFAULT_BASE))
        with self.db.db() as c:
            old = c.execute("SELECT * FROM sources WHERE id=?",(sid,)).fetchone()
        if sid == ARK_SOURCE:
            raise HTTPException(400,"方舟套餐凭据在 Auto 路由中配置")
        if sid and not old:
            raise HTTPException(404,"模型来源不存在")
        key = body.get("key") or ""
        if not key and old and base == old["base"]:
            key = old["secret"] or os.getenv("RAYIN_"+sid+"_KEY","")
        if not isinstance(key,str) or not key.strip() or not key.isascii() or not key.isprintable():
            raise HTTPException(400,"请输入该基站的 API Key")
        key = key.strip()
        try:
            reply = await client.get(base+"/models",headers={"Authorization":"Bearer "+key},timeout=20,follow_redirects=False)
            reply.raise_for_status()
            rows = reply.json()["data"]
            if not isinstance(rows,list):
                raise ValueError
            ids = list(dict.fromkeys(row["id"] for row in rows if isinstance(row,dict) and
                       isinstance(row.get("id"),str) and 0 < len(row["id"]) <= 256 and row["id"].isprintable()))
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise HTTPException(400,"无法读取模型列表，请核对基站、Key 和模型列表权限")
        if not ids:
            raise HTTPException(400,"该 Key 没有返回可用模型")
        now = time.monotonic()
        self.drafts = {k:v for k,v in self.drafts.items() if v["until"]>now}
        if len(self.drafts)>=32:
            del self.drafts[next(iter(self.drafts))]
        ticket = uuid.uuid4().hex
        output_limits = {row["id"]:advertised_output_limit(row) for row in rows if isinstance(row,dict) and isinstance(row.get("id"),str)}
        self.drafts[ticket] = dict(source=sid,base=base,key=key,ids=set(ids),output_limits=output_limits,capabilities={row["id"]:declared(row) for row in rows if isinstance(row,dict) and isinstance(row.get("id"),str)},until=now+600,
                                   revision=old["revision"] if old else None)
        routes = {r["id"]:r for r in self.models()}
        models = []
        for model in ids:
            existing = routes.get(model,{})
            same = bool(old and old["base"]==base and existing.get("source")==sid)
            models.append(dict(id=model,priced=bool((base==DEFAULT_BASE and model in self.rates) or (same and existing.get("priced"))),
                               review=same and existing["review"],translation=same and existing["translation"],
                               other=existing.get("source") if existing and existing.get("source")!=sid else None))
        return {"ticket":ticket,"models":models}

    def publish(self, body):
        ticket=body.get("ticket")
        draft = self.drafts.get(ticket) if isinstance(ticket,str) else None
        if not draft or draft["until"]<=time.monotonic():
            raise HTTPException(409,"模型列表已过期，请重新拉取")
        choices=body.get("models")
        if not isinstance(choices,list) or not choices:
            raise HTTPException(400,"请选择要配置的模型")
        sid=draft["source"] or uuid.uuid4().hex[:12]
        seen=set()
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            old=c.execute("SELECT base,revision FROM sources WHERE id=?",(sid,)).fetchone()
            if (old["revision"] if old else None)!=draft["revision"]:
                raise HTTPException(409,"该来源已更新，请重新拉取")
            for choice in choices:
                model=choice.get("id") if isinstance(choice,dict) else None
                if not isinstance(model,str) or model not in draft["ids"] or model in seen or any(type(choice.get(k)) is not bool for k in ("translation","review")):
                    raise HTTPException(400,"模型选择无效")
                seen.add(model)
                previous=c.execute("SELECT source,rate FROM routes WHERE model=?",(model,)).fetchone()
                if previous and previous["source"]!=sid:
                    raise HTTPException(409,"该模型已在另一来源配置："+model)
                stored=previous["rate"] if previous and old and old["base"]==draft["base"] else None
                if "input" in choice or "output" in choice:
                    values=[choice.get(k) for k in ("input","output")]
                    if not all(type(x) in (float,int) and math.isfinite(x) and 0<x<=1e7 for x in values):
                        raise HTTPException(400,"请填写有效的输入和输出单价（元/百万 token）")
                    stored=json.dumps(dict(input=values[0],output=values[1],cache_read=values[0],cache_write=values[0]))
                if not stored and not (draft["base"]==DEFAULT_BASE and model in self.rates):
                    raise HTTPException(400,"缺少模型费率："+model)
                c.execute("INSERT OR REPLACE INTO routes VALUES(?,?,?)",(model,sid,stored))
                c.execute("DELETE FROM model_output_limits WHERE base=? AND model=?",(draft["base"],model))
                c.execute("DELETE FROM model_capacities WHERE base=? AND model=?", (draft["base"],model))
                capability = draft["capabilities"][model]
                if capability:
                    c.execute("INSERT INTO model_capacities VALUES(?,?,?)",(draft["base"],model,json.dumps(capability)))
                ceiling = draft["output_limits"][model]
                if ceiling is not None:
                    c.execute("INSERT INTO model_output_limits VALUES(?,?,?)",(draft["base"],model,ceiling))
                c.execute("INSERT OR REPLACE INTO switches VALUES(?,?,?)",(model,choice["translation"],choice["review"]))
            for row in c.execute("SELECT model FROM routes WHERE source=?",(sid,)).fetchall():
                if row[0] not in seen:
                    c.execute("DELETE FROM routes WHERE model=?",(row[0],))
                    c.execute("DELETE FROM switches WHERE model=?",(row[0],))
            c.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?,?)",(sid,draft["base"],draft["key"],(draft["revision"] or 0)+1))
        self.drafts.pop(body["ticket"],None)
        return {"saved":len(seen),"source":sid}

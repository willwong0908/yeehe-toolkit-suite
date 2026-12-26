"""Persistent local-day usage ledger. All stored money is in millionths of CNY."""
import logging
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

LIMIT = 100_000_000
BEIJING = timezone(timedelta(hours=8))


def today():
    return datetime.now(BEIJING).date().isoformat()


def price(usage, rates):
    def count(value):
        if type(value) is not int or value < 0:
            raise ValueError("invalid token count")
        return value
    prompt = count(usage["prompt_tokens"])
    output = count(usage["completion_tokens"])
    details = usage.get("prompt_tokens_details") or {}
    breakdown = details.get("cache_creation") or usage.get("cache_creation") or {}
    short = count(breakdown.get("ephemeral_5m_input_tokens", 0))
    hour = count(breakdown.get("ephemeral_1h_input_tokens", 0))
    read = count(details.get("cached_tokens", usage.get("prompt_cache_hit_tokens", 0)))
    write = count(details.get("cache_creation_tokens", short + hour))
    if short + hour > write or read + write > prompt:
        raise ValueError("inconsistent cache counters")
    tier = rates.get("long_context")
    if tier and prompt > tier["above"]:
        rates = tier
    normal = Decimal(str(rates["input"]))
    short_price = Decimal(str(rates["cache_write"]))
    hour_price = Decimal(str(rates.get("cache_write_1h", short_price)))
    # Unreported cache usage is ordinary input. Only confirmed writes with
    # an unspecified lifetime use the higher configured creation rate.
    writes = short * short_price + hour * hour_price + (write-short-hour) * max(short_price,hour_price)
    amount = ((prompt-read-write)*normal + read*Decimal(str(rates["cache_read"]))
              + writes + output*Decimal(str(rates["output"])))
    return prompt + output, int(amount.to_integral_value(rounding=ROUND_HALF_UP))


def try_auto_trace(phase, write, *args):
    """A diagnostic write must not affect inference or authoritative accounting."""
    try:
        return write(*args)
    except sqlite3.Error:
        # Do not expose raw database errors, request data or credentials.
        logging.getLogger(__name__).warning("Auto batch trace %s unavailable", phase)
        return None


class Ledger:
    def __init__(self, path):
        self.path = path
        with self.db() as c:
            c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS calls(
              id TEXT PRIMARY KEY,day TEXT NOT NULL,uid TEXT NOT NULL,name TEXT NOT NULL,
              model TEXT NOT NULL,purpose TEXT NOT NULL,state TEXT NOT NULL,
              tokens INTEGER NOT NULL DEFAULT 0,amount INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS by_user ON calls(day,uid,state);
            CREATE TABLE IF NOT EXISTS alerts(
              day TEXT NOT NULL,uid TEXT NOT NULL,name TEXT NOT NULL,amount INTEGER NOT NULL,
              id TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',retry_at INTEGER DEFAULT 0,
              PRIMARY KEY(day,uid));
            CREATE TABLE IF NOT EXISTS switches(
              model TEXT PRIMARY KEY,translation INTEGER NOT NULL,review INTEGER NOT NULL);
            """)
            c.execute("BEGIN IMMEDIATE")
            call_columns={row["name"] for row in c.execute("PRAGMA table_info(calls)")}
            for name in ("latency_ms","queue_ms"):
                if name not in call_columns:
                    c.execute(f"ALTER TABLE calls ADD COLUMN {name} INTEGER")
            if "budget_hold" not in call_columns:
                c.execute("ALTER TABLE calls ADD COLUMN budget_hold INTEGER NOT NULL DEFAULT 0")
            for name in ("requested_model","reported_model"):
                if name not in call_columns:
                    c.execute(f"ALTER TABLE calls ADD COLUMN {name} TEXT")
            if "upstream_id" not in call_columns:
                c.execute("ALTER TABLE calls ADD COLUMN upstream_id TEXT")
            columns = {row["name"] for row in c.execute("PRAGMA table_info(alerts)")}
            for name in ("message_id", "recipient_id"):
                if name not in columns:
                    c.execute(f"ALTER TABLE alerts ADD COLUMN {name} TEXT")

        try_auto_trace("initialize", self.initialize_auto_trace)

    def initialize_auto_trace(self):
        with self.db(timeout=0) as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS auto_batch_attempts(
              id TEXT PRIMARY KEY, run_id TEXT NOT NULL, batch_no INTEGER NOT NULL,
              packet_id TEXT NOT NULL, request_id TEXT NOT NULL, purpose TEXT NOT NULL,
              provider TEXT NOT NULL, model TEXT NOT NULL, started_at TEXT NOT NULL,
              finished_at TEXT, outcome TEXT, call_id TEXT, response_model TEXT, client_outcome TEXT);
            CREATE INDEX IF NOT EXISTS auto_batches_by_run ON auto_batch_attempts(run_id,started_at);
            CREATE INDEX IF NOT EXISTS auto_batches_by_request ON auto_batch_attempts(request_id,started_at);
            """)

    @contextmanager
    def db(self, *, timeout=10):
        c = sqlite3.connect(self.path, timeout=timeout)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def start_auto_attempt(self, trace, provider, model):
        attempt = uuid.uuid4().hex
        with self.db(timeout=0) as c:
            c.execute("""INSERT INTO auto_batch_attempts
                (id,purpose,run_id,batch_no,packet_id,request_id,provider,model,started_at)
                VALUES (?,?,?,?,?,?,?,?,?)""", (attempt,*trace,provider,model,datetime.now(BEIJING).isoformat()))
        return attempt

    def link_auto_attempt(self, attempt, call_id):
        with self.db(timeout=0) as c:
            c.execute("UPDATE auto_batch_attempts SET call_id=? WHERE id=?", (call_id, attempt))

    def finish_auto_attempt(self, attempt, call_id, response_model, outcome):
        with self.db(timeout=0) as c:
            c.execute("UPDATE auto_batch_attempts SET finished_at=?,call_id=?,response_model=?,outcome=? WHERE id=?",
                      (datetime.now(BEIJING).isoformat(),call_id,response_model,outcome,attempt))

    def model_identity(self, rid, requested, reported=None, *, timeout=10):
        with self.db(timeout=timeout) as c:
            c.execute("UPDATE calls SET requested_model=?,reported_model=? WHERE id=?",
                      (requested,reported,rid))

    def begin(self, uid, name, model, purpose, day, rid=None):
        rid = rid or uuid.uuid4().hex
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT id FROM calls WHERE id=?", (rid,)).fetchone():
                raise FileExistsError("这笔请求已登记，请检查上一笔结果")
            pending, total = c.execute(
                "SELECT COUNT(CASE WHEN state='pending' THEN 1 END),COALESCE(SUM(amount+budget_hold),0) FROM calls WHERE day=? AND uid=?", (day, uid)
            ).fetchone()
            if total >= LIMIT:
                raise OverflowError("当日额度已用完")
            if pending:
                raise RuntimeError("上一笔用量待核对")
            c.execute("INSERT INTO calls(id,day,uid,name,model,purpose,state) VALUES(?,?,?,?,?,?,'running')",
                      (rid, day, uid, name, model, purpose))
        return rid

    def await_receipt(self, rid):
        with self.db() as c:
            c.execute("UPDATE calls SET state='pending' WHERE id=? AND state='running'", (rid,))

    def cancel_without_receipt(self, rid, budget_hold, upstream_id):
        with self.db() as c:
            c.execute("""UPDATE calls SET state='cancelled_pending',budget_hold=?,upstream_id=?,queue_ms=0
                         WHERE id=? AND state='running'""", (budget_hold, upstream_id, rid))

    def recover_inflight(self):
        # Only the single serving worker calls this, before accepting requests.
        with self.db() as c:
            c.execute("UPDATE calls SET state='pending' WHERE state='running'")
        try_auto_trace("restart", self.recover_auto_attempts)

    def recover_auto_attempts(self):
        with self.db(timeout=0) as c:
            c.execute("""UPDATE auto_batch_attempts SET outcome='gateway_restarted',finished_at=?
                WHERE outcome IS NULL""", (datetime.now(BEIJING).isoformat(),))

    def settle(self, rid, tokens, amount, state="done", *, latency_ms=None, queue_ms=None):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("UPDATE calls SET state=?,tokens=?,amount=?,latency_ms=?,queue_ms=?,budget_hold=0 WHERE id=? AND state IN ('running','pending','cancelled_pending')",
                             (state,tokens,amount,latency_ms,queue_ms,rid)).rowcount:
                return
            row = c.execute("SELECT day,uid,name FROM calls WHERE id=?", (rid,)).fetchone()
            total = c.execute("SELECT SUM(amount) FROM calls WHERE day=? AND uid=?",(row[0],row[1])).fetchone()[0]
            if total > LIMIT:
                c.execute("INSERT OR IGNORE INTO alerts(day,uid,name,amount,id) VALUES(?,?,?,?,?)",
                          (*row,total,str(uuid.uuid4())))

    def summary(self, day, start=None, end=None):
        bounds = (start or day, end or day)
        with self.db() as c:
            # Keep user and model totals on the same read snapshot during settlement.
            c.execute("BEGIN")
            rows = c.execute("""
              SELECT c.uid AS id,MAX(c.name) AS name,SUM(tokens) AS tokens,
                SUM(c.amount)/1000000.0 AS estimated_cost,COUNT(*) AS requests,
                SUM(c.state IN ('pending','cancelled_pending')) AS pending,
                SUM(c.state='cancelled_pending') AS stopped_pending,
                SUM(c.budget_hold)/1000000.0 AS reserved_cost,MAX(a.state) AS alert_status,
                COUNT(DISTINCT a.day) AS alert_days
              FROM calls c LEFT JOIN alerts a ON c.uid=a.uid AND c.day=a.day
              WHERE c.day BETWEEN ? AND ? GROUP BY c.uid ORDER BY SUM(c.amount) DESC
            """,bounds).fetchall()
            models = [dict(r) for r in c.execute("""
                SELECT model,COUNT(*) AS requests,SUM(tokens) AS tokens,SUM(amount)/1000000.0 AS estimated_cost,
                       COUNT(latency_ms) AS timed,AVG(latency_ms) AS latency_ms,AVG(queue_ms) AS queue_ms
                FROM calls WHERE day BETWEEN ? AND ? GROUP BY model ORDER BY SUM(amount) DESC,model""",bounds)]
            # Keep the route totals intact. A provider may omit its identity or
            # repeat the compatibility alias, so labelled replies can be fewer.
            routes = {row["model"]: row for row in models}
            for route, name, n in c.execute("""
                SELECT model,reported_model,COUNT(*) AS replies
                FROM calls WHERE day BETWEEN ? AND ? AND state='done' AND reported_model IS NOT NULL
                GROUP BY model,reported_model ORDER BY model,replies DESC,reported_model""",bounds):
                if isinstance(name,str) and name.isprintable() and name.strip().casefold() not in ("","auto","ark-auto"):
                    routes[route].setdefault("reported",[]).append(dict(model=name,requests=n))
        users = [dict(r) for r in rows]
        return dict(day=day,currency="CNY",limit=100,users=users,models=models,tokens=sum(r["tokens"] for r in users),
                    estimated_cost=round(sum(r["estimated_cost"] for r in users),6))

    def switches(self):
        with self.db() as c:
            return {r[0]:{"translation":bool(r[1]),"review":bool(r[2])} for r in c.execute("SELECT * FROM switches")}

    def switch(self, model, translation, review):
        with self.db() as c:
            c.execute("INSERT OR REPLACE INTO switches VALUES(?,?,?)",(model,translation,review))

    def next_alert(self):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT * FROM alerts WHERE state IN ('pending','urgent_pending') AND retry_at<=? ORDER BY day LIMIT 1",(int(time.time()),)).fetchone()
            if row:
                c.execute("UPDATE alerts SET retry_at=? WHERE id=?",(int(time.time())+90,row["id"]))
                return dict(row)

    def message_sent(self, alert, message, recipient):
        with self.db() as c:
            c.execute("UPDATE alerts SET state='urgent_pending',message_id=?,recipient_id=? WHERE id=? AND state='pending'",
                      (message,recipient,alert))

    def urgent_sent(self, alert):
        with self.db() as c:
            c.execute("UPDATE alerts SET state='urgent_sent' WHERE id=? AND state='urgent_pending'", (alert,))

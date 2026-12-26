"""Company account administration and transactional Feishu sync queue."""
import asyncio
import json
import logging
import re
import secrets
import sqlite3
import time
import uuid

from fastapi import HTTPException

from .accounts import password_digest
from .auto_routing import vault
from .staff_models import account
from .staff_sheet import SheetError


# Allow one more gateway HTTP timeout for an unacknowledged remote write.
SHEET_SETTLE_SECONDS = 150


class StaffAdmin:
    def __init__(self, ledger, master, legacy):
        self.db = ledger.db
        self.cipher = vault(master, "staff-sheet-sync-v1")
        self.legacy = legacy
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS staff_sync(uid TEXT PRIMARY KEY, revision TEXT NOT NULL,
                payload BLOB NOT NULL, retry INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS staff_managed(uid TEXT PRIMARY KEY);
            """)
            db.execute("BEGIN IMMEDIATE")
            if "attempt" not in {col[1] for col in db.execute("PRAGMA table_info(staff_sync)")}:
                db.execute("ALTER TABLE staff_sync ADD COLUMN attempt TEXT NOT NULL DEFAULT ''")

    def managed(self, uid):
        with self.db() as db:
            return bool(db.execute("SELECT 1 FROM staff_managed WHERE uid=?", (uid,)).fetchone())

    def listing(self):
        with self.db() as db:
            users = db.execute("""SELECT a.uid,a.login,a.name,
                CASE WHEN q.uid IS NOT NULL THEN CASE WHEN q.error='' THEN '待同步' ELSE q.error END
                WHEN m.uid IS NULL THEN '未同步' ELSE '已同步' END AS sync
                FROM staff_accounts a LEFT JOIN staff_sync q USING(uid) LEFT JOIN staff_managed m USING(uid)
                WHERE a.enabled=1 ORDER BY a.name""").fetchall()
            pending = db.execute("SELECT count(*) FROM staff_sync").fetchone()[0]
        return {"users":[dict(u) for u in users], "pending":pending}

    def _current(self, uid):
        with self.db() as db:
            row = db.execute("""SELECT a.login,a.salt,a.hash,
                                EXISTS(SELECT 1 FROM staff_managed m WHERE m.uid=a.uid),
                                EXISTS(SELECT 1 FROM staff_sync q WHERE q.uid=a.uid)
                                FROM staff_accounts a
                                WHERE a.uid=? AND a.enabled=1""",(uid,)).fetchone()
            if not row:
                raise HTTPException(404,"账号不存在或已停用")
            if not row[3] or row[4]:
                raise HTTPException(409,"账号尚未同步完成，请稍后重试。")
            return tuple(row[:3])

    async def reveal(self, client, sheet, uid):
        # Only return a verified current copy from the restricted account sheet.
        # Neither an old sheet value nor pending sync payload is authoritative.
        login, salt, expected = self._current(uid)
        try:
            password = await asyncio.wait_for(sheet.password(client,uid,login), 18)
        except Exception:
            raise HTTPException(503,"无法核对私有账号表，请检查飞书同步及账号表权限。") from None
        if (not isinstance(password,str) or not 10<=len(password)<=256
                or not secrets.compare_digest(await asyncio.to_thread(password_digest,password,salt),expected)):
            raise HTTPException(409,"账号表中没有可核实的当前密码。可在编辑中重设密码。")
        if self._current(uid) != (login,salt,expected):
            raise HTTPException(409,"账号已发生变更，请刷新后重试。")
        logging.getLogger("uvicorn.error").info("MT admin password viewed account=%s",account(uid)[:12])
        return {"login":login,"password":password}

    def bind(self, uid, person_id):
        from .staff_models import bind
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM staff_accounts WHERE uid=? AND enabled=1",(uid,)).fetchone():
                raise HTTPException(404,"账号不存在或已停用")
            return bind(uid, person_id)

    def write(self, uid, body, *, delete=False, import_id=None, unlink_member=False):
        if not delete:
            if not isinstance(body, dict):
                raise HTTPException(400,"账号格式无效")
            if uid is not None and set(body) == {"person_id"}:
                return self.bind(uid, body["person_id"])
            login = body.get("login")
            if uid is None or "login" in body:
                if not isinstance(login,str) or not re.fullmatch(r"[\w.@· -]{1,100}",login.strip()):
                    raise HTTPException(400,"请输入有效的账号")
                login = login.strip().casefold()
            name = body.get("name")
            if uid is None or "name" in body:
                if not isinstance(name,str) or not name.strip() or len(name)>100:
                    raise HTTPException(400,"请输入姓名")
                name = name.strip()
            password = body.get("password")
            if login is None and name is None and password is None:
                raise HTTPException(400,"请输入有效的账号")
            if uid is None and password in (None, ""):
                password = secrets.token_urlsafe(18)
            if password is not None and (not isinstance(password,str) or not 10<=len(password)<=256):
                raise HTTPException(400,"密码须为 10 至 256 个字符")
            salt = secrets.token_bytes(16)
            hashed = password_digest(password,salt) if password else None
        try:
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if uid is None:
                    matching = {v["id"] for v in self.legacy.values() if v["name"] == name}
                    if len(matching)>1:
                        raise HTTPException(409,"旧名单中有同名员工，请先核对映射")
                    uid = next(iter(matching), import_id or uuid.uuid4().hex)
                    if db.execute("SELECT 1 FROM staff_managed WHERE uid=?",(uid,)).fetchone():
                        if import_id:
                            return {"uid":uid,"sync":"already_imported"}
                        # A retired legacy identity still owns its data and the
                        # pending sheet deletion. Never recycle it by display name.
                        if not db.execute("SELECT 1 FROM staff_accounts WHERE uid=?",(uid,)).fetchone():
                            uid = uuid.uuid4().hex
                    db.execute("INSERT INTO staff_accounts(login,uid,name,salt,hash,enabled) VALUES(?,?,?,?,?,1)",
                               (login,uid,name,salt,hashed))
                else:
                    existing = db.execute("SELECT login,name,enabled FROM staff_accounts WHERE uid=?",(uid,)).fetchone()
                    if not existing:
                        raise HTTPException(404,"账号不存在")
                    # Resolve omitted fields under the same write lock as the update.
                    if not delete:
                        if existing["enabled"] != 1:
                            raise HTTPException(404,"账号不存在或已停用")
                        if "login" not in body:
                            login = existing["login"]
                        if "name" not in body:
                            name = existing["name"]
                    if delete or hashed or login != existing["login"]:
                        db.execute("DELETE FROM staff_sessions WHERE login=?",(existing["login"],))
                    if delete:
                        db.execute("DELETE FROM staff_accounts WHERE uid=?",(uid,))
                    else:
                        db.execute("UPDATE staff_accounts SET login=?,name=? WHERE uid=?",(login,name,uid))
                        if hashed:
                            db.execute("UPDATE staff_accounts SET hash=?,salt=?,failures=0,since=0 WHERE uid=?",
                                       (hashed,salt,uid))
                db.execute("INSERT OR IGNORE INTO staff_managed VALUES(?)",(uid,))
                payload = {"delete":True} if delete else {"账号":login, "姓名":name, "人员 ID":uid}
                if not delete:
                    queued = db.execute("SELECT payload FROM staff_sync WHERE uid=?",(uid,)).fetchone()
                    previous = json.loads(self.cipher.decrypt(queued[0])) if queued else {}
                    value = password or previous.get("登录密码")
                    if value:
                        payload["登录密码"] = value
                # One ciphertext per person. Preserve only the outstanding attempt
                # token and its reconciliation deadline across edits and deletion.
                db.execute("""INSERT INTO staff_sync(uid,revision,payload) VALUES(?,?,?)
                           ON CONFLICT(uid) DO UPDATE SET revision=excluded.revision,payload=excluded.payload,
                           retry=CASE WHEN attempt='' THEN 0 ELSE retry END,
                           error=CASE WHEN attempt='' THEN '' ELSE '待复核' END""",
                           (uid,str(uuid.uuid4()),self.cipher.encrypt(json.dumps(payload).encode())))
                if delete and unlink_member:
                    from .staff_models import remove
                    remove(uid)
                elif not delete and "person_id" in body:
                    from .staff_models import bind
                    bind(uid, body["person_id"])
            return {"uid":uid, "sync":"queued"}
        except sqlite3.IntegrityError as e:
            raise HTTPException(409,"账号或人员映射已存在") from e

    async def _queue_sql(self, sql, args):
        # Retry only the local step. A sheet write may already have succeeded.
        warned = False
        while True:
            try:
                with self.db(timeout=0) as db:
                    return db.execute(sql, args).fetchone()
            except sqlite3.OperationalError as exc:
                if not warned:
                    logging.getLogger("uvicorn.error").warning(
                        "MT staff sync queue unavailable (%s), retrying",
                        getattr(exc, "sqlite_errorname", "OperationalError"))
                    warned = True
            await asyncio.sleep(3)

    async def sync_one(self, client, sheet):
        job = await self._queue_sql("SELECT * FROM staff_sync WHERE retry<=? ORDER BY rowid LIMIT 1",
                                    (int(time.time()),))
        if not job:
            return False
        uid, revision = job["uid"], job["revision"]
        attempt = job["attempt"] or revision
        sent = False
        # Match the exact queue snapshot, even if another worker picked up
        # the same revision while we were waiting for a remote response.
        snapshot = (job["attempt"], job["retry"])

        async def before_send():
            nonlocal sent, snapshot
            # Persist before dispatch, including across cancellation or a restart.
            # A rename/delete during the HTTP lookup invalidates this snapshot.
            claim = await self._queue_sql(
                """UPDATE staff_sync SET attempt=?,retry=?
                   WHERE uid=? AND revision=? AND attempt=? AND retry=? RETURNING attempt,retry""",
                (attempt, int(time.time()) + SHEET_SETTLE_SECONDS, uid, revision, job["attempt"], job["retry"]))
            sent = claim is not None
            if sent:
                snapshot = (claim["attempt"], claim["retry"])
            return sent

        try:
            payload = json.loads(self.cipher.decrypt(job["payload"]))
            # Reuse the original create token if a timed-out POST must be retried.
            if await sheet.write(client, uid, attempt, payload, before_send=before_send,
                                 verify=bool(job["attempt"])) is False:
                return True
        except Exception as e:
            # Only a known API rejection is a definite negative receipt.
            rejected = isinstance(e, SheetError) and type(e.code) is int
            if sent and not rejected:
                await self._queue_sql(
                    "UPDATE staff_sync SET error='待复核',retry=? WHERE uid=? AND attempt=? AND retry=?",
                    (int(time.time()) + SHEET_SETTLE_SECONDS, uid, *snapshot))
            else:
                code = e.code if isinstance(e, SheetError) else type(e).__name__
                await self._queue_sql(
                    """UPDATE staff_sync SET error=?,retry=?,attempt=?
                       WHERE uid=? AND revision=? AND attempt=? AND retry=?""",
                    ("同步失败 · " + str(code), int(time.time()) + 30, job["attempt"], uid, revision, *snapshot))
        else:
            done = await self._queue_sql(
                "DELETE FROM staff_sync WHERE uid=? AND revision=? AND attempt=? AND retry=? RETURNING uid",
                (uid, revision, *snapshot))
            if not done and sent:
                # An acknowledged earlier revision cannot complete its replacement.
                await self._queue_sql(
                    "UPDATE staff_sync SET attempt='',retry=0,error='' WHERE uid=? AND attempt=? AND retry=?",
                    (uid, *snapshot))
        return True

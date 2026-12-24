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
        logging.getLogger("uvicorn.error").info("MT admin password viewed uid=%r",uid)
        return {"login":login,"password":password}

    def model(self, uid, choice):
        from .staff_models import set_model
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM staff_accounts WHERE uid=? AND enabled=1",(uid,)).fetchone():
                raise HTTPException(404,"账号不存在或已停用")
            return set_model(uid, choice)

    def write(self, uid, body, *, delete=False, import_id=None, revoke_model=False):
        if not delete:
            if not isinstance(body, dict):
                raise HTTPException(400,"账号格式无效")
            login = body.get("login")
            if not isinstance(login,str) or not re.fullmatch(r"[\w.@· -]{1,100}",login.strip()):
                raise HTTPException(400,"请输入有效的账号")
            login = login.strip().casefold()
            name = body.get("name")
            if not isinstance(name,str) or not name.strip() or len(name)>100:
                raise HTTPException(400,"请输入姓名")
            name = name.strip()
            password = body.get("password")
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
                    if import_id and db.execute("SELECT 1 FROM staff_managed WHERE uid=?",(uid,)).fetchone():
                        return {"uid":uid,"sync":"already_imported"}
                    db.execute("INSERT INTO staff_accounts(login,uid,name,salt,hash,enabled) VALUES(?,?,?,?,?,1)",
                               (login,uid,name,salt,hashed))
                else:
                    existing = db.execute("SELECT login FROM staff_accounts WHERE uid=?",(uid,)).fetchone()
                    if not existing:
                        raise HTTPException(404,"账号不存在")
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
                db.execute("INSERT OR REPLACE INTO staff_sync(uid,revision,payload) VALUES(?,?,?)",
                           (uid,str(uuid.uuid4()),self.cipher.encrypt(json.dumps(payload).encode())))
                if delete and revoke_model:
                    from .staff_models import remove
                    remove(uid)
                elif not delete and "model_choice" in body:
                    from .staff_models import set_model
                    set_model(uid, body["model_choice"])
            return {"uid":uid, "sync":"queued"}
        except sqlite3.IntegrityError as e:
            raise HTTPException(409,"账号或人员映射已存在") from e

    async def sync_one(self, client, sheet):
        with self.db() as db:
            job = db.execute("SELECT * FROM staff_sync WHERE retry<=? ORDER BY rowid LIMIT 1",
                             (int(time.time()),)).fetchone()
        if not job:
            return False
        try:
            payload = json.loads(self.cipher.decrypt(job["payload"]))
            await sheet.write(client,job["uid"],job["revision"],payload)
        except Exception as e:
            # Provider responses may include submitted fields. Store only a code.
            code = getattr(e,"code",type(e).__name__)
            with self.db() as db:
                db.execute("UPDATE staff_sync SET error=?,retry=? WHERE uid=? AND revision=?",
                           ("同步失败 · "+str(code),int(time.time())+30,job["uid"],job["revision"]))
        else:
            with self.db() as db:
                db.execute("DELETE FROM staff_sync WHERE uid=? AND revision=?",(job["uid"],job["revision"]))
        return True

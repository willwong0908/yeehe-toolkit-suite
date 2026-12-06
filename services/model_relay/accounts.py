"""Company-issued desktop accounts and revocable device sessions."""
import argparse
import getpass
import hashlib
import os
import re
import secrets
import time

from .ledger import Ledger

SESSION_LIFETIME = 30 * 86400


def password_digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 << 20)


class Accounts:
    def __init__(self, ledger):
        self.ledger = ledger
        self.dummy_salt = secrets.token_bytes(16)
        with ledger.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS staff_accounts(
                    login TEXT PRIMARY KEY, uid TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
                    salt BLOB NOT NULL, hash BLOB NOT NULL, enabled INTEGER NOT NULL,
                    failures INTEGER NOT NULL DEFAULT 0, since INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS staff_sessions(
                    hash TEXT PRIMARY KEY, login TEXT NOT NULL, expires INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS staff_session_owner ON staff_sessions(login);
            """)

    def configure(self, login, password=None, name=None, uid=None):
        login = login.strip().casefold()
        if not re.fullmatch(r"[\w.@-]{1,100}", login):
            raise ValueError("公司账号格式无效")
        if password is not None and not 10 <= len(password) <= 256:
            raise ValueError("密码须为 10 至 256 个字符")
        salt = secrets.token_bytes(16)
        hashed = password_digest(password, salt) if password is not None else None
        with self.ledger.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if hashed is None:
                if not db.execute("UPDATE staff_accounts SET enabled=0 WHERE login=?", (login,)).rowcount:
                    raise ValueError("公司账号不存在")
            else:
                db.execute("""INSERT INTO staff_accounts(login,uid,name,salt,hash,enabled) VALUES(?,?,?,?,?,1)
                    ON CONFLICT(login) DO UPDATE SET salt=excluded.salt,hash=excluded.hash,
                    name=coalesce(?,staff_accounts.name),enabled=1,failures=0,since=0""",
                    (login, uid or login, name or login, salt, hashed, name))
            db.execute("DELETE FROM staff_sessions WHERE login=?", (login,))

    def login(self, login, password):
        login = login.strip().casefold()
        now = int(time.time())
        with self.ledger.db() as db:
            row = db.execute("SELECT * FROM staff_accounts WHERE login=?", (login,)).fetchone()
        if row and row["failures"] >= 8 and now - row["since"] < 300:
            return None
        hashed = password_digest(password, row["salt"] if row else self.dummy_salt)
        if not row or not row["enabled"]:
            return None
        with self.ledger.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM staff_accounts WHERE login=?", (login,)).fetchone()
            if not current or not current["enabled"] or (current["failures"] >= 8 and now-current["since"] < 300):
                return None
            if not secrets.compare_digest(hashed, current["hash"]):
                fresh = now-current["since"] >= 300
                db.execute("UPDATE staff_accounts SET failures=?,since=? WHERE login=?",
                           (1 if fresh else current["failures"]+1, now if fresh else current["since"], login))
                return None
            token = "yh1_" + secrets.token_urlsafe(32)
            db.execute("UPDATE staff_accounts SET failures=0,since=0 WHERE login=?", (login,))
            db.execute("DELETE FROM staff_sessions WHERE expires<=?", (now,))
            db.execute("INSERT INTO staff_sessions VALUES(?,?,?)",
                       (hashlib.sha256(token.encode()).hexdigest(), login, now+SESSION_LIFETIME))
            return {"access_token": token, "expires_in": SESSION_LIFETIME, "account_id": current["uid"]}

    def user(self, token):
        with self.ledger.db() as db:
            row = db.execute("""SELECT a.uid AS id,a.name FROM staff_accounts a JOIN staff_sessions s USING(login)
                WHERE s.hash=? AND s.expires>? AND a.enabled=1""",
                (hashlib.sha256(token.encode()).hexdigest(), int(time.time()))).fetchone()
            return dict(row) if row else None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="分发、重置或停用译禾小助手公司账号")
    parser.add_argument("action", choices=["set", "disable"])
    parser.add_argument("login")
    parser.add_argument("--name")
    parser.add_argument("--uid", help="新账号可沿用旧用量记录中的人员 ID")
    args = parser.parse_args()
    password = getpass.getpass("公司账号新密码: ") if args.action == "set" else None
    if password is not None and password != getpass.getpass("再输一次: "):
        parser.error("两次密码不一致")
    Accounts(Ledger(os.environ["RELAY_DB"])).configure(args.login, password, args.name, args.uid)
    print("账号已更新。")

"""Human-authored review instructions shared by the chats bound to one project."""
import hashlib
import json
import sqlite3
import unicodedata
from contextlib import closing
from uuid import uuid4

from language_scope import language_key


def required_text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or "\x00" in value or len(value.strip()) > limit:
        raise ValueError(f"{label}不能为空且不能超过 {limit} 字")
    return value.strip()


def rule_view(row):
    return {"id": row["id"], "text": row["text"], "scope": row["scope"], "quote": row["quote"],
            "targetLanguage": row["language"], "active": bool(row["active"]), "updatedVersion": row["revision"]}


class ProjectRules:
    def __init__(self, path, account):
        self.path = path
        self.account = required_text(account, "项目规范所属账号", 256)

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS project_rules(
                account TEXT NOT NULL, id TEXT NOT NULL, identity TEXT NOT NULL, text TEXT NOT NULL,
                scope TEXT NOT NULL, quote TEXT NOT NULL, language TEXT NOT NULL,
                active INTEGER NOT NULL, revision INTEGER NOT NULL,
                PRIMARY KEY(account,id), UNIQUE(account,identity));
            CREATE TABLE IF NOT EXISTS rule_events(
                account TEXT NOT NULL, event TEXT NOT NULL, action TEXT NOT NULL, evidence TEXT NOT NULL,
                rule_id TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(account,event));
        """)
        return db

    def current_version(self, db):
        return db.execute("SELECT COALESCE(MAX(revision),0) FROM project_rules WHERE account=?", (self.account,)).fetchone()[0]

    def list(self):
        if not self.path.is_file():
            return {"version": 0, "rules": []}
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM project_rules WHERE account=? ORDER BY revision DESC", (self.account,)).fetchall()
        return {"version": rows[0]["revision"] if rows else 0, "rules": [rule_view(row) for row in rows]}

    def change(self, action, args):
        event = required_text(args.get("eventId"), "用户操作编号", 256)
        if action == "saveProjectRule":
            text = required_text(args.get("text"), "项目规范", 600)
            scope = required_text(args.get("scope"), "适用范围", 160)
            quote = required_text(args.get("quote"), "用户原话", 600)
            language = args.get("targetLanguage", "")
            if language:
                language = required_text(language, "目标语种", 64)
            elif language != "":
                raise ValueError("目标语种必须为文本")
            # Preserve case and punctuation (term spelling and UI punctuation may be the rule).
            fields = [unicodedata.normalize("NFC", part) for part in (text, scope, language_key(language))]
            identity = hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()
            evidence = json.dumps([text, scope, quote, language], ensure_ascii=False)
        elif action == "revokeProjectRule":
            rule_id = required_text(args.get("id"), "项目规范编号", 64)
            expected = args.get("expectedRuleVersion")
            if expected is not None and (type(expected) is not int or expected < 1):
                raise ValueError("项目规范版本无效")
            evidence = json.dumps([rule_id, expected])
        else:
            raise ValueError("未知的项目规范操作")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            version = self.current_version(db)
            receipt = db.execute("SELECT * FROM rule_events WHERE account=? AND event=?", (self.account, event)).fetchone()
            if receipt:
                if receipt["action"] != action or receipt["evidence"] != evidence:
                    raise ValueError("这条用户操作已经处理，内容与原记录不一致")
                row = db.execute("SELECT * FROM project_rules WHERE account=? AND id=?", (self.account, receipt["rule_id"])).fetchone()
                if row["revision"] != receipt["revision"]:
                    raise ValueError("项目规范已变化，此历史操作已失效，请查看当前规范")
                return {"version": version, "rule": rule_view(row), "changed": False}
            if action == "saveProjectRule":
                row = db.execute("SELECT * FROM project_rules WHERE account=? AND identity=?", (self.account, identity)).fetchone()
                changed = not row or not row["active"]
                rule_id = row["id"] if row else "project/" + uuid4().hex
                if changed:
                    # Decline the new instruction explicitly if the active set would exceed the
                    # prompt budget. Quiet learning must never deactivate an explicit instruction.
                    used = db.execute("SELECT COALESCE(SUM(length(text)+length(scope)+length(language)+64),0) "
                                      "FROM project_rules WHERE account=? AND active=1", (self.account,)).fetchone()[0]
                    if used + len(text) + len(scope) + len(language) + 64 > 6000:
                        raise ValueError("项目规范已达提示词预算，请先撤回不再适用的规范")
                    version += 1
                    db.execute("INSERT INTO project_rules VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(account,identity) "
                               "DO UPDATE SET active=1,revision=excluded.revision,quote=excluded.quote",
                               (self.account, rule_id, identity, text, scope, quote, language, 1, version))
            else:
                row = db.execute("SELECT * FROM project_rules WHERE account=? AND id=?", (self.account, rule_id)).fetchone()
                if not row:
                    raise ValueError("当前项目找不到此规范")
                if row["active"] and expected is not None and row["revision"] != expected:
                    raise ValueError("项目规范已变化，请刷新后再撤回")
                changed = bool(row["active"])
                if changed:
                    version += 1
                    db.execute("UPDATE project_rules SET active=0,revision=? WHERE account=? AND id=?", (version, self.account, rule_id))
            row = db.execute("SELECT * FROM project_rules WHERE account=? AND id=?", (self.account, rule_id)).fetchone()
            db.execute("INSERT INTO rule_events VALUES(?,?,?,?,?,?)", (self.account, event, action, evidence, rule_id, row["revision"]))
            return {"version": version, "rule": rule_view(row), "changed": bool(changed)}

    def for_targets(self, targets):
        snapshot = self.list()
        if not snapshot["version"]:
            return {}
        rules = [{"id": r["id"], "text": r["text"], "scope": r["scope"], "target_language": r["targetLanguage"],
                  "active": True, "kind": "explicit_project"} for r in snapshot["rules"] if r["active"]]
        return {target: {"version": snapshot["version"], "account": self.account, "rules": [r for r in rules if not r["target_language"]
                         or language_key(r["target_language"]) == language_key(target)]} for target in targets}

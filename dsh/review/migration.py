"""Discover portable installations and import rules or an entire legacy project."""
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from term_extractor_app.ai_review.config import DB_PATH, OUTPUTS_DIR, TERM_BASES_DIR, UPLOADS_DIR
from term_extractor_app.ai_review.database import utc_now


def legacy_path(value):
    root = Path(value).expanduser()
    if not root.is_absolute():
        raise ValueError("请选择旧版工具安装目录或原 app.sqlite3")
    if root.is_dir():
        data = Path("output/ai_review/data/app.sqlite3")
        root = next((p for p in (root/data,root/"program"/data) if p.is_file()),root/data)
    root = root.resolve()
    if not root.is_file() or root.name.lower() != "app.sqlite3":
        raise ValueError("在该位置没有找到旧版审校数据库")
    return root


def candidates(value):
    path = legacy_path(value)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as old:
        old.execute("PRAGMA trusted_schema=OFF")
        if not old.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_sessions'").fetchone():
            raise ValueError("所选数据库没有审校会话")
        has_memory = old.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_memory'").fetchone()
        extra = """COALESCE((SELECT CASE WHEN json_valid(rules_json) THEN json_array_length(rules_json) ELSE 0 END
            FROM review_memory WHERE session_id=s.id),0)""" if has_memory else "0"
        return [dict(zip(("id", "title", "updated", "ruleCount"), r)) for r in old.execute(
            f"SELECT s.id,s.title,s.updated_at,{extra} FROM review_sessions s ORDER BY updated_at DESC")]


def recent_path():
    base = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
    return base / "YeeheToolkit" / "DshReview" / "legacy-source.txt"


def remember(source):
    from tempfile import NamedTemporaryFile
    file = recent_path()
    file.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=file.parent,mode="w",encoding="utf-8",delete=False) as tmp:
        tmp.write(str(legacy_path(source)))
    try:
        os.replace(tmp.name,file)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def discover(workspace, *, include_install=False):
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    local = Path(os.environ.get("LOCALAPPDATA") or home/".local/share")
    roots = [workspace,workspace.parent,home/"Downloads",home/"Desktop",home/"Documents",local/"Programs"]
    candidates_paths = []
    if include_install:
        install = os.environ.get("YEEHE_LEGACY_TOOLKIT_ROOT") or os.environ.get("YEEHE_DSH_REPO")
        if install:
            candidates_paths.append(Path(install))
    try:
        candidates_paths.append(Path(recent_path().read_text(encoding="utf-8").strip()))
    except OSError:
        pass
    names = ("yeehe_toolkit","yeehe-toolkit","yeehetoolkit","译禾工具合集")
    for root in dict.fromkeys(roots):
        candidates_paths.append(root)
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    if entry.name.lower().startswith(names) and entry.is_dir(follow_symlinks=False):
                        directory = Path(entry.path)
                        candidates_paths.extend([directory,directory/"Yeehe_Toolkit_Suite",directory/"译禾工具合集"])
        except OSError:
            pass
    found = []
    seen = set()
    for directory in candidates_paths:
        try:
            db = legacy_path(directory)
            if db in seen or db == DB_PATH.resolve():
                continue
            seen.add(db)
            for row in candidates(db):
                found.append({**row,"directory":str(db)})
        except (OSError,ValueError,sqlite3.Error):
            continue
    return found


def rule_sources(workspace, directory=None):
    if directory:
        path = legacy_path(directory)
        if path == DB_PATH.resolve():
            raise ValueError("请选择旧版工具合集的目录")
        rows = [{**s,"directory":str(path)} for s in candidates(path)]
    else:
        rows = discover(workspace, include_install=True)
    return sorted((s for s in rows if s["ruleCount"] > 0), key=lambda s:s["updated"], reverse=True)


def read_rules(directory, selected):
    path = legacy_path(directory)
    if path == DB_PATH.resolve():
        raise ValueError("请选择旧版工具合集的目录")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        row = db.execute("""SELECT m.version,m.rules_json FROM review_memory m
                         JOIN review_sessions s ON s.id=m.session_id WHERE s.id=?""",(selected,)).fetchone()
    if not row:
        raise ValueError("此旧版项目没有规范，请重新选择")
    rules = json.loads(row[1])
    if not isinstance(rules,list) or not all(isinstance(r,dict) and isinstance(r.get("id"),str)
            and r["id"] and isinstance(r.get("text"),str) and r["text"].strip() for r in rules):
        raise ValueError("该旧版项目的规范格式无法读取")
    return {"version":row[0],"rules":rules}


def import_rules(directory, selected, current, ids, source_version):
    from term_extractor_app.ai_review.database import get_connection, dumps_json
    from term_extractor_app.ai_review.learning_qa import save_revision

    source = read_rules(directory,selected)
    if source["version"] != source_version:
        raise ValueError("旧项目的规范已有更新，请重新打开并选择")
    if not isinstance(ids,list) or not ids or not all(isinstance(v,str) for v in ids):
        raise ValueError("请选择要导入的规范")
    wanted = set(ids)
    if not wanted.issubset(rule["id"] for rule in source["rules"]):
        raise ValueError("所选规范已变更，请重新选择")
    with get_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT version,rules_json FROM review_memory WHERE session_id=?",(current,)).fetchone()
        version, existing = (row[0],json.loads(row[1])) if row else (0,[])
        known_ids = {r["id"] for r in existing}
        known_text = {r["text"].strip() for r in existing}
        used_chars = sum(len(r["text"]) for r in existing if r.get("active"))
        additions = []
        for rule in source["rules"]:
            ident, text = rule["id"],rule["text"].strip()
            if ident not in wanted or ident in known_ids or text in known_text:
                continue
            copy = dict(rule)
            if copy.get("active"):
                copy["active"] = used_chars + len(text) <= 3000
                if copy["active"]:
                    used_chars += len(text)
            additions.append(copy)
            known_ids.add(ident)
            known_text.add(text)
        if additions:
            save_revision(db,current,version,existing,"导入旧版规范前")
            db.execute("""INSERT INTO review_memory(session_id,version,rules_json,updated_at) VALUES(?,?,?,?)
                       ON CONFLICT(session_id) DO UPDATE SET version=excluded.version,rules_json=excluded.rules_json,
                       updated_at=excluded.updated_at""",(current,version+1,dumps_json(existing+additions),utc_now()))
    try:
        remember(directory)
    except OSError:
        pass  # Failure to remember a moved installation does not undo an imported revision.
    return {"added":len(additions),"skipped":len(wanted)-len(additions)}


def can_import_history(db):
    return not db.execute("""SELECT 1 FROM dsh_meta WHERE key='import' UNION ALL SELECT 1 FROM workspace_runs
            UNION ALL SELECT 1 FROM review_tasks UNION ALL SELECT 1 FROM review_attachments
            UNION ALL SELECT 1 FROM review_memory WHERE version>0 OR rules_json!='[]' LIMIT 1""").fetchone()


def import_project(value, selected, current):
    path = legacy_path(value)
    marker = json.dumps([str(path), selected], ensure_ascii=False)
    if path == DB_PATH.resolve():
        raise ValueError("请选择其他安装目录中的旧版数据库")
    with closing(sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=rw",uri=True,timeout=15)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("ATTACH DATABASE ? AS old", (path.as_uri() + "?mode=ro",))
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT value FROM dsh_meta WHERE key='import'").fetchone()
        if previous and previous[0] == marker:
            return selected
        if not can_import_history(db):
            raise ValueError("请在新的空白项目会话中导入，以保留已有工作")
        tables = {r[0] for r in db.execute("SELECT name FROM old.sqlite_master WHERE type='table'")}
        if "review_sessions" not in tables or not db.execute("SELECT 1 FROM old.review_sessions WHERE id=?", (selected,)).fetchone():
            raise ValueError("该旧版会话不存在")
        def copy(table, where, params=(selected,)):
            if table not in tables:
                return
            old_cols = {r["name"] for r in db.execute(f"PRAGMA old.table_info({table})")}
            cols = ",".join('"' + r["name"] + '"' for r in db.execute(f"PRAGMA main.table_info({table})") if r["name"] in old_cols)
            db.execute(f"INSERT OR REPLACE INTO main.{table} ({cols}) SELECT {cols} FROM old.{table} WHERE {where}", params)
        for table in ("review_sessions", "review_messages", "review_session_events"):
            db.execute(f"DELETE FROM {table} WHERE {('id' if table=='review_sessions' else 'session_id')}=?", (current,))
        copy("review_sessions", "id=?")
        for table in ("review_memory","review_memory_history","review_compaction_baseline","review_feedback","review_learning_events","review_learning_questions",
                      "review_session_cache","review_messages","review_attachments","workspace_runs","workspace_questions",
                      "review_session_tasks","review_session_events"):
            copy(table, "session_id=?")
        task_ids = "SELECT task_id FROM main.review_session_tasks WHERE session_id=?"
        copy("review_tasks", "id IN (" + task_ids + ")")
        for table in ("review_results","review_task_logs","review_request_states","review_followup_messages","forbidden_results"):
            copy(table, "task_id IN (" + task_ids + ")")
        batches = "SELECT batch_id FROM main.review_tasks WHERE id IN (" + task_ids + ")"
        copy("file_batches", "id IN (" + batches + ")")
        copy("file_items", "batch_id IN (" + batches + ")")
        copy("prompt_templates", "id=(SELECT prompt_template_id FROM main.review_sessions WHERE id=?)")
        copy("excel_mapping_presets", "id IN (SELECT mapping_preset_id FROM main.review_attachments WHERE session_id=?)")
        bases = "SELECT term_base_id FROM main.review_sessions WHERE id=?"
        copy("review_term_bases", "id IN (" + bases + ")")
        copy("review_term_entries", "term_base_id IN (" + bases + ")")
        copy("settings", "key='ai.review_learning'", ())
        # An old installation may have moved. Relocate only managed assets from its known directories.
        old_root = path.parent.parent
        for table, col, subdir, dest in (("review_attachments","stored_path","uploads",UPLOADS_DIR),
                                         ("review_tasks","output_path","outputs",OUTPUTS_DIR),
                                         ("review_term_bases","stored_path","term_bases",TERM_BASES_DIR)):
            for row in db.execute(f"SELECT id,{col} FROM {table} WHERE {col} IS NOT NULL AND {col}!=''").fetchall():
                basename = Path(row[col].replace("\\","/")).name
                old_dir = (old_root / subdir).resolve()
                src = (old_dir / basename).resolve()
                final = (dest / basename).resolve()
                if src.parent != old_dir or final.parent != dest.resolve():
                    raise ValueError("旧版资源路径无效")
                if src.is_file():
                    shutil.copy2(src, final)
                db.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (str(final) if src.is_file() else "", row["id"]))
        # Preserve explicit interrupted status without replaying model requests from the old installation.
        db.execute("UPDATE review_tasks SET status='failed', updated_at=? WHERE status IN ('pending','running','recovering')", (utc_now(),))
        db.execute("UPDATE review_learning_events SET status='failed',error='旧版学习任务中断，可重新学习' WHERE status='running'")
        db.executemany("INSERT OR REPLACE INTO dsh_meta VALUES (?,?)", [("import",marker),("session",selected)])
    return selected


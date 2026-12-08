"""Session-scoped review worker. The DSH server exchanges private JSON lines over stdio."""
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("YEEHE_DSH_REPO") or HERE.parents[1])
sys.path[:0] = [str(HERE), str(REPO)]


def paths(req):
    workspace = Path(req["workspace"]).resolve(strict=True)
    sid = req["sessionId"]
    if not workspace.is_dir() or not isinstance(sid, str) or not sid:
        raise ValueError("缺少工作区或项目会话")
    key = hashlib.sha256(json.dumps([os.path.normcase(str(workspace)),sid]).encode()).hexdigest()
    base = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
    local = base/"YeeheToolkit"/"DshReview"/key
    return workspace,sid,key,local


def project_rules(req, workspace):
    from project_rules import ProjectRules, required_text
    owner = req.get("ruleOwner")
    if owner is None:
        return None
    if not isinstance(owner, dict):
        raise ValueError("无效的项目规范归属")
    owner_id = required_text(owner.get("sessionId"), "所属项目编号", 256)
    owner_dir = Path(required_text(owner.get("workspace"), "所属项目工作区", 32767))
    if not owner_dir.is_absolute() or owner_dir.resolve(strict=True) != workspace:
        raise ValueError("当前会话与所属项目的工作区不一致")
    _, _, _, local = paths({"workspace": str(workspace), "sessionId": owner_id})
    return ProjectRules(local / "project-rules.sqlite3", owner.get("accountId"))


def lock_project(local, *, rules=False):
    local.parent.mkdir(parents=True,exist_ok=True)
    lock = local.with_suffix(".rules.lock" if rules else ".lock").open("a+b")
    try:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK if rules else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX if rules else fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise ValueError("该审校项目正在另一个 DSH 实例中使用")
    return lock


def check_private_deletion(local, account):
    # Only inspect files that will actually be removed. A child's parent keeps
    # its shared rule file when the child chat is removed.
    rules = local / "project-rules.sqlite3"
    tasks = local / "output" / "ai_review" / "data" / "app.sqlite3"
    for file, table, owner_field, eligible in (
        (rules, "project_rules", "account", "active=1"),
        (tasks, "review_tasks", "json_extract(config_json,'$.memory_snapshot.project_account')", "1"),
    ):
        if not file.is_file():
            continue
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                continue
            if db.execute(f"SELECT 1 FROM {table} WHERE {eligible} AND {owner_field} IS NOT NULL AND {owner_field} IS NOT ? LIMIT 1",
                          (account,)).fetchone():
                raise ValueError("该项目包含其他公司账号的项目规范或受保护的审校记录，无法删除")


def start(req):
    workspace,sid,key,local = paths(req)
    lock = lock_project(local)
    local.mkdir(parents=True, exist_ok=True)
    from term_extractor_app import storage
    # The legacy engine derives all local data paths at import time.
    storage.get_app_root = lambda: local
    os.environ["YEEHE_AI_REVIEW_DATA_ROOT"] = str(local/"output"/"ai_review")
    if os.environ.get("YEEHE_DSH_RELEASE") == "1" and os.environ.get("YEEHE_DSH_VERSION"):
        from term_extractor_app.ai_review import review_monitor
        # The desktop launcher runs a private CPython, outside the previous PyInstaller runtime.
        review_monitor.is_release_runtime = lambda: True
        review_monitor.APP_VERSION = os.environ["YEEHE_DSH_VERSION"]
    from operations import ReviewProject
    project = ReviewProject(workspace, sid, key)
    project.lock = lock
    return project


def main():
    wire = sys.stdout
    sys.stdout = sys.stderr
    project = None
    for line in sys.stdin:
        try:
            req = json.loads(line)
            # Only task data needs the review worker's exclusive lock. A chat can
            # record an instruction while another desktop instance runs a review.
            if req["op"] in ("saveProjectRule", "revokeProjectRule", "listProjectRules"):
                workspace, sid, _, _ = paths(req)
                if project and (workspace != project.workspace or sid != project.dsh_id):
                    raise ValueError("当前操作不属于此项目")
                rules = project_rules(req, workspace)
                if not rules:
                    raise ValueError("请先绑定当前账号的审校项目再查看或修改项目规范")
                with lock_project(rules.path.parent, rules=True) as guard:
                    if guard.read(1):
                        raise ValueError("所属项目已删除，无法操作其规范")
                    data = rules.list() if req["op"] == "listProjectRules" else rules.change(req["op"], req["args"])
                print(json.dumps({"ok": True, "data": data}, ensure_ascii=False), file=wire, flush=True)
                continue
            if req["op"] == "deletePrivateProject" and not project:
                import shutil
                workspace,sid,key,local = paths(req)
                owner = project_rules(req, workspace)
                with lock_project(local), lock_project(local, rules=True) as guard:
                    if local.name != key or local.parent.name != "DshReview" or local.resolve()!=local:
                        raise ValueError("审校项目数据目录无效")
                    if local.is_dir():
                        check_private_deletion(local, owner.account if owner else None)
                        shutil.rmtree(local)
                    # A rule write admitted before deletion must not recreate the store.
                    if not guard.read(1):
                        guard.write(b"1")
                        guard.flush()
                print(json.dumps({"ok":True,"data":{"removed":True}}),file=wire,flush=True)
                return
            if not project:
                project = start(req)
            if req["sessionId"] != project.dsh_id or Path(req["workspace"]).resolve() != project.workspace:
                raise ValueError("当前操作不属于此项目")
            # Re-evaluate the trusted bridge binding on every call, including account switches.
            project.project_rules = project_rules(req, project.workspace)
            if req["op"] == "isBusy":
                _, _, _, local = paths(req)
                check_private_deletion(local, project.project_rules.account if project.project_rules else None)
            project.engine.configure(req.get("identity"))
            result = project.call(req["op"], req.get("args",{}), req.get("resources") or {})
            reply = {"ok":True,"data":result}
        except Exception as exc:
            reply = {"ok":False,"error":str(exc) or type(exc).__name__}
        print(json.dumps(reply,ensure_ascii=False),file=wire,flush=True)


if __name__ == "__main__":
    main()


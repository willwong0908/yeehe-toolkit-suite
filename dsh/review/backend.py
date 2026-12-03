"""Session-scoped review worker. The DSH server exchanges private JSON lines over stdio."""
import hashlib
import json
import os
import sys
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


def lock_project(local):
    local.parent.mkdir(parents=True,exist_ok=True)
    lock = local.with_suffix(".lock").open("a+b")
    try:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise ValueError("该审校项目正在另一个 DSH 实例中使用")
    return lock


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
            if req["op"] == "deletePrivateProject" and not project:
                import shutil
                workspace,sid,key,local = paths(req)
                with lock_project(local):
                    if local.name != key or local.parent.name != "DshReview" or local.resolve()!=local:
                        raise ValueError("审校项目数据目录无效")
                    if local.is_dir():
                        shutil.rmtree(local)
                print(json.dumps({"ok":True,"data":{"removed":True}}),file=wire,flush=True)
                return
            if not project:
                project = start(req)
            if req["sessionId"] != project.dsh_id or Path(req["workspace"]).resolve() != project.workspace:
                raise ValueError("当前操作不属于此项目")
            project.engine.configure(req.get("identity"))
            result = project.call(req["op"], req.get("args",{}), req.get("resources") or {})
            reply = {"ok":True,"data":result}
        except Exception as exc:
            reply = {"ok":False,"error":str(exc) or type(exc).__name__}
        print(json.dumps(reply,ensure_ascii=False),file=wire,flush=True)


if __name__ == "__main__":
    main()


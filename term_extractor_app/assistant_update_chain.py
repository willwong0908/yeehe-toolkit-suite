"""Apply verified update steps in order and resume after interruption."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def helper(root):
    spec = importlib.util.spec_from_file_location("yeehe_patch", root / "app/update/assistant_patch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(root, steps, resume=False):
    patch = helper(root)
    journal = root / ".yeehe-update"
    journal.mkdir(exist_ok=True)
    progress = journal / "chain.json"
    with (journal / "chain.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            while True:
                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(.25)
        patch.recover(root)
        if resume:
            if not progress.exists():
                return
            steps = json.loads(progress.read_text("utf-8"))
        else:
            if not steps or len(steps) > 32:
                raise ValueError("补丁路径无效")
            patch.atomic_json(progress, steps)
        try:
            while steps:
                step = steps[0]
                current = json.loads((root / patch.BUILD).read_text("utf-8"))["version"]
                if current == step["to"]:
                    steps = steps[1:]
                    patch.atomic_json(progress, steps)
                    continue
                if current != step["from"]:
                    raise ValueError("当前版本与补丁链不匹配")
                patch.apply(root, Path(step["file"]), step["hash"], step["from"], step["to"])
                patch.installed_version(root, step["to"])
                steps = steps[1:]
                patch.atomic_json(progress, steps)
            progress.unlink(missing_ok=True)
        except Exception as error:
            patch.recover(root)
            if steps:
                patch.atomic_json(Path(steps[0]["file"]).with_name("patch-failed.json"),
                                  {"hash": steps[0]["hash"], "reason": str(error)[:300]})
            progress.unlink(missing_ok=True)
            raise


def main():
    root = Path(sys.argv[1]).resolve(strict=True)
    patch = helper(root)
    patch.wait_for_parent(int(sys.argv[3]))
    try:
        run(root, json.loads(sys.argv[2]))
    finally:
        subprocess.Popen([str(root / patch.LAUNCHER)], cwd=root, close_fds=True)


if __name__ == "__main__":
    main()

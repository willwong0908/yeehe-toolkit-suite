"""Provision the relay's Ark team key without putting it in shell history."""
import getpass
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile


def store_key(path, key):
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise ValueError("共享 Key 为空或包含无效字符")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        pending = Path(f.name)
        try:
            f.write(key.encode("ascii") + b"\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            pending.unlink(missing_ok=True)
            raise
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


if __name__ == "__main__":
    if not sys.stdin.isatty():
        sys.exit("请在服务器的交互式终端运行")
    target = Path(os.environ.get("YEEHE_ARK_TEAM_KEY_FILE") or "~/.config/yeehe/model-relay/ark-team.key").expanduser()
    store_key(target, getpass.getpass("方舟共享套餐 Key（隐藏输入）: ").strip())
    print("共享 Key 已保存，下一次 Auto 请求生效。")

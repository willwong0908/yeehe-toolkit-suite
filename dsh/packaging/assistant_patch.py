"""Verify, stage and recover a Yeehe Assistant patch using the bundled Python."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import stat
import subprocess
import sys
import zipfile

FORMAT = "yeehe-patch-v1"
BUILD = "app/dsh/package-build.json"
LAUNCHER = "译禾小助手.exe"
ASAR = "runtime/resources/app.asar"
JOURNAL = ".yeehe-update"
BLOCK = 1024 * 1024
MAX_OUTPUT = 512 * BLOCK
VERSION = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)")
HASH = re.compile(r"[a-f0-9]{64}")
FIXED = {
    BUILD, ASAR, "app/dsh/launch.py", "app/dsh/local_repairs.py",
    "app/dsh/profile-seed.zip", "runtime/resources/yeehe-icon.png", "runtime/resources/yeehe-tray.ico",
}


def patchable(name):
    path = PurePosixPath(name)
    if (str(path) != name or path.is_absolute() or ".." in path.parts or
            any(not part or part.endswith((".", " ")) or not re.fullmatch(r"[A-Za-z0-9_. -]+", part)
                or PureWindowsPath(part).is_reserved() for part in path.parts)):
        return False
    return name in FIXED or (name.startswith("app/term_extractor_app/") and
                             path.suffix in {".py", ".json", ".js", ".html", ".css"})


def file_at(root, name):
    result = root
    for part in PurePosixPath(name).parts:
        result /= part
        try:
            info = result.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("更新路径包含链接或重解析点")
    return result


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic_json(path, value):
    draft = path.with_suffix(".tmp")
    with draft.open("w", encoding="utf-8") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    draft.replace(path)


@contextmanager
def transaction(root):
    work = file_at(root, JOURNAL)
    work.mkdir(exist_ok=True)
    lock_path = file_at(work, "lock")
    with lock_path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        yield work


def restore(root, work):
    state = file_at(work, "state.json")
    saved = json.loads(state.read_text("utf-8")) if state.exists() else None
    if saved and not saved["committed"]:
        for name, existed in reversed(saved["files"]):
            if not patchable(name):
                raise ValueError("更新日志包含无效路径")
            path = file_at(root, name)
            original = file_at(work, "backup/" + name)
            if existed:
                if original.exists():
                    original.replace(path)
            else:
                path.unlink(missing_ok=True)
    state.unlink(missing_ok=True)
    for folder in ("stage", "backup"):
        path = file_at(work, folder)
        if path.exists():
            shutil.rmtree(path)


def recover(root):
    if file_at(root, JOURNAL).exists():
        with transaction(root) as work:
            restore(root, work)


def validate(root, package, expected, source, target):
    if not VERSION.fullmatch(source) or not VERSION.fullmatch(target) or \
            tuple(map(int, source.split("."))) >= tuple(map(int, target.split("."))):
        raise ValueError("更新版本无效")
    if not HASH.fullmatch(expected) or sha(package) != expected:
        raise ValueError("补丁完整性校验失败")
    with zipfile.ZipFile(package) as archive:
        info = archive.getinfo("patch.json")
        if info.file_size > 8 * BLOCK:
            raise ValueError("补丁清单过大")
        manifest = json.loads(archive.read(info))
    if (manifest["format"], manifest["from"], manifest["to"]) != (FORMAT, source, target):
        raise ValueError("补丁版本不匹配")
    if json.loads(file_at(root, BUILD).read_text("utf-8"))["version"] != source:
        raise ValueError("当前安装版本与补丁不匹配")
    names = set()
    total = 0
    for entry in manifest["files"]:
        name = entry["path"]
        if name.casefold() in names or not patchable(name):
            raise ValueError("补丁文件路径无效")
        names.add(name.casefold())
        path = file_at(root, name)
        base = entry["old"]
        if base is None:
            if path.exists():
                raise ValueError("本机已有同名文件")
        elif not HASH.fullmatch(base) or not path.is_file() or sha(path) != base:
            raise ValueError("本机文件已改动，需要使用完整安装包")
        result = entry["new"]
        if result is not None and (not HASH.fullmatch(result) or type(entry["size"]) != int or entry["size"] < 0):
            raise ValueError("补丁文件校验信息无效")
        if result is not None:
            total += entry["size"]
        if total > MAX_OUTPUT:
            raise ValueError("补丁解压大小超过限制")
    if BUILD not in names or ASAR not in names:
        raise ValueError("补丁缺少版本文件")
    return manifest["files"]


def copy_range(source, output, size):
    while size:
        chunk = source.read(min(size, BLOCK))
        if not chunk:
            raise ValueError("补丁数据不完整")
        output.write(chunk)
        size -= len(chunk)


def stage_one(root, stage, archive, entry, index):
    name = entry["path"]
    output = file_at(stage, name)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as dst:
        if "ranges" not in entry:
            with archive.open(f"data/{index}") as src:
                copy_range(src, dst, entry["size"])
                if src.read(1):
                    raise ValueError("补丁文件长度不符")
        else:
            with file_at(root, name).open("rb") as base, archive.open(f"data/{index}") as data:
                remaining = entry["size"]
                base_size = os.fstat(base.fileno()).st_size
                for kind, offset, length in entry["ranges"]:
                    if (kind not in ("base", "data") or type(length) != int or
                            type(offset) != int or not 0 < length <= remaining or offset < 0):
                        raise ValueError("补丁文件范围无效")
                    if kind == "base":
                        if offset + length > base_size:
                            raise ValueError("基础文件范围无效")
                        base.seek(offset)
                    copy_range(base if kind == "base" else data, dst, length)
                    remaining -= length
                if remaining or data.read(1):
                    raise ValueError("补丁文件长度不符")
        dst.flush()
        os.fsync(dst.fileno())
    if sha(output) != entry["new"]:
        raise ValueError("补丁输出校验失败")


def apply(root, package, expected, source, target):
    with transaction(root) as work:
        restore(root, work)
        entries = validate(root, package, expected, source, target)
        stage, backup = work / "stage", work / "backup"
        state = work / "state.json"
        try:
            with zipfile.ZipFile(package) as archive:
                for i, entry in enumerate(entries):
                    if entry["new"] is not None:
                        stage_one(root, stage, archive, entry, i)
            if json.loads((stage / BUILD).read_text("utf-8"))["version"] != target:
                raise ValueError("补丁的目标版本标记不正确")
            # Complete all backups before publishing a journal or touching live files.
            for entry in entries:
                name = entry["path"]
                if entry["old"] is not None:
                    saved = file_at(backup, name)
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(file_at(root, name), saved)
                    with saved.open("r+b") as stream:
                        os.fsync(stream.fileno())
            files = [(e["path"], e["old"] is not None) for e in entries]
            atomic_json(state, {"files": files, "committed": False})
            for entry in entries:
                name = entry["path"]
                path = file_at(root, name)
                if entry["new"] is None:
                    path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    (stage / name).replace(path)
            atomic_json(state, {"files": files, "committed": True})
        finally:
            restore(root, work)


def installed_version(root, version):
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, access=winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as entry:
            if Path(winreg.QueryValueEx(entry, "InstallLocation")[0]).resolve() == root:
                winreg.SetValueEx(entry, "DisplayVersion", 0, winreg.REG_SZ, version)
    except OSError:
        pass


def wait_for_parent(pid):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x100000, False, pid)
    if not handle:
        if ctypes.get_last_error() != 87:  # The desktop has already exited.
            raise OSError("无法等待桌面退出")
        return
    try:
        if kernel.WaitForSingleObject(handle, 45000) != 0:
            raise OSError("等待桌面退出超时")
    finally:
        kernel.CloseHandle(handle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("recover", "check", "apply"))
    parser.add_argument("root", type=Path)
    parser.add_argument("package", type=Path, nargs="?")
    parser.add_argument("sha", nargs="?")
    parser.add_argument("source", nargs="?")
    parser.add_argument("target", nargs="?")
    parser.add_argument("pid", type=int, nargs="?")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    if args.action == "recover":
        return recover(root)
    if args.action == "check":
        return validate(root, args.package, args.sha, args.source, args.target)
    try:
        wait_for_parent(args.pid)
        apply(root, args.package, args.sha, args.source, args.target)
    except Exception:
        # Let the restarted desktop offer the full installer for this release.
        atomic_json(args.package.with_name("patch-failed.json"), {"hash": args.sha})
        recover(root)
    else:
        installed_version(root, args.target)
    subprocess.Popen([str(root / LAUNCHER)], cwd=root, close_fds=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if sys.stderr is not None:
            print(str(error), file=sys.stderr)
        sys.exit(1)

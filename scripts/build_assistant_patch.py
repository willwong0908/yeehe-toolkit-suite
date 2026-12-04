"""Build a verified differential ZIP between two Yeehe Windows installers."""
import argparse
import json
import mmap
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dsh/packaging"))
from assistant_patch import ASAR, BUILD, FORMAT, MAX_OUTPUT, apply, copy_range, patchable, sha

HELPER = "app/update/assistant_patch.py"
RUNTIME = "$PLUGINSDIR/desktop.7z"


class FullInstallerRequired(ValueError):
    """The two valid installers require a full update."""


def files(root):
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()
            and (not p.relative_to(root).as_posix().startswith("$") or p.relative_to(root).as_posix() == RUNTIME)
            and p.name != "卸载译禾小助手.exe"}


def asar_members(path):
    with path.open("rb") as stream:
        size_pickle, header_size, _, json_size = struct.unpack("<IIII", stream.read(16))
        if size_pickle != 4 or not 0 < json_size <= header_size - 8 or header_size > 16 * 1024**2:
            raise ValueError("ASAR 文件头无效")
        tree = json.loads(stream.read(json_size))
    start = 8 + header_size

    def walk(node, prefix):
        for name, child in node["files"].items():
            key = prefix + name
            if "files" in child:
                yield from walk(child, key + "/")
            elif "offset" in child and not child.get("unpacked") and child["size"]:
                yield key, (start + int(child["offset"]), child["size"])
    return dict(walk(tree, ""))


def zip_members(path):
    with zipfile.ZipFile(path) as archive, path.open("rb") as stream:
        result = {}
        for entry in archive.infolist():
            if not entry.compress_size:
                continue
            stream.seek(entry.header_offset)
            header = stream.read(30)
            if header[:4] != b"PK\x03\x04":
                raise ValueError("ZIP 文件头无效")
            name_length, extra = struct.unpack_from("<HH", header, 26)
            result[entry.filename] = (entry.header_offset + 30 + name_length + extra, entry.compress_size)
        return result


def differential(archive, member, base, target, reader):
    old, new = reader(base), reader(target)
    matches = []
    with base.open("rb") as a, target.open("rb") as b, \
            mmap.mmap(a.fileno(), 0, access=mmap.ACCESS_READ) as src, \
            mmap.mmap(b.fileno(), 0, access=mmap.ACCESS_READ) as dst:
        for name, (offset, length) in new.items():
            previous = old.get(name)
            if (previous and previous[1] == length and previous[0] + length <= len(src) and
                    offset + length <= len(dst) and src[previous[0]:previous[0]+length] == dst[offset:offset+length]):
                matches.append((offset, previous[0], length))
        ranges = []
        last = 0
        for offset, original, length in sorted(matches):
            # ASAR can share bytes across entries. Copy each verified target
            # interval once, retaining the uncovered tail of an overlap.
            overlap = max(0, last - offset)
            if overlap >= length:
                continue
            offset += overlap
            original += overlap
            length -= overlap
            if offset > last:
                ranges.append(("data", last, offset - last))
            if ranges and ranges[-1][0] == "base" and ranges[-1][1] + ranges[-1][2] == original:
                _, start, size = ranges.pop()
                ranges.append(("base", start, size + length))
            else:
                ranges.append(("base", original, length))
            last = offset + length
        if last < len(dst):
            ranges.append(("data", last, len(dst) - last))
        with archive.open(member, "w") as payload:
            for kind, offset, size in ranges:
                if kind == "data":
                    b.seek(offset)
                    copy_range(b, payload, size)
    return ranges


def build(base, target, output, installer_size):
    """Build and replay on the disposable base installer extraction."""
    old, new = files(base), files(target)
    if HELPER not in old or HELPER not in new or RUNTIME not in old or RUNTIME not in new:
        raise ValueError("请使用两份已支持补丁的正式 Windows 安装包")
    a, b = (json.loads(data[BUILD].read_text("utf-8")) for data in (old, new))
    if not a["release"] or not b["release"] or \
            tuple(map(int, a["version"].split("."))) >= tuple(map(int, b["version"].split("."))):
        raise ValueError("只能为正式版生成向前升级的补丁")
    if a["dsh"] != b["dsh"]:
        raise FullInstallerRequired("DSH 运行时版本变化")
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        draft = Path(scratch) / "assistant-patch.zip"
        entries = []
        with zipfile.ZipFile(draft, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name in sorted(old.keys() | new.keys()):
                before, after = old.get(name), new.get(name)
                prior, current = sha(before) if before else None, sha(after) if after else None
                if prior == current:
                    continue
                if not patchable(name):
                    raise FullInstallerRequired(f"{name} 发生变化，请使用完整安装包")
                entry = {"path": name, "old": prior, "new": current, "size": after.stat().st_size if after else 0}
                member = f"data/{len(entries)}"
                if after:
                    count += entry["size"]
                    if before and name == ASAR:
                        entry["ranges"] = differential(archive, member, before, after, asar_members)
                    elif before and name == "app/dsh/profile-seed.zip":
                        entry["ranges"] = differential(archive, member, before, after, zip_members)
                    else:
                        with after.open("rb") as src, archive.open(member, "w") as dst:
                            copy_range(src, dst, entry["size"])
                entries.append(entry)
            archive.writestr(zipfile.ZipInfo("patch.json"), json.dumps(
                {"format": FORMAT, "from": a["version"], "to": b["version"], "files": entries},
                ensure_ascii=False, separators=(",", ":")), compress_type=zipfile.ZIP_DEFLATED)
        if count > MAX_OUTPUT or draft.stat().st_size >= installer_size:
            raise FullInstallerRequired("补丁超出大小限制，请使用完整安装包")
        apply(base, draft, sha(draft), a["version"], b["version"])
        draft.replace(output)
    print(f"{a['version']} → {b['version']}  {output.stat().st_size:,} bytes  SHA-256 {sha(output)}")


def build_from_installers(base_installer, target_installer, output):
    sevenzip = shutil.which("7z.exe") or str(Path(os.environ["ProgramFiles"]) / "7-Zip/7z.exe")
    with tempfile.TemporaryDirectory(prefix="yeehe-patch-build-") as temp:
        base, target = Path(temp) / "base", Path(temp) / "target"
        for source, destination in [(base_installer, base), (target_installer, target)]:
            subprocess.run([sevenzip, "x", "-y", "-bd", "-bso0", "-bsp0", str(source.resolve()),
                            "-o" + str(destination)], check=True)
        build(base, target, output.resolve(), target_installer.stat().st_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    params = parser.parse_args()
    build_from_installers(params.base, params.target, params.output)


if __name__ == "__main__":
    main()

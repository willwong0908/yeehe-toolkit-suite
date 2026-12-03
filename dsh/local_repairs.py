"""Local, version-pinned repairs for bundled Yeehe plugins."""
import ast
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath

PLUGINS = {"workbench","review","translation-preview","integrations","preprocess","memoq","mascot"}
EXTENSIONS = {".mjs",".js",".py",".css",".md",".json",".html"}
ROOT = Path(__file__).resolve().parent


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def revision(files):
    return digest(json.dumps({name:digest(text) for name,text in files.items()}, sort_keys=True))


def safe_child(root, name):
    parts = PurePosixPath(name).parts
    if not parts or any(not re.fullmatch(r"[\w. -]+", p) or p in (".","..") or p.endswith((" ",".")) for p in parts):
        raise ValueError("插件文件路径无效")
    path = root.joinpath(*parts)
    if path.resolve() != path or not path.resolve().is_relative_to(root):
        raise ValueError("插件修复目录包含链接")
    return path


def bundled_files(plugin):
    if plugin not in PLUGINS:
        raise ValueError("未知的译禾插件")
    package = "dsh-" + plugin
    seed = ROOT / "profile-seed.zip"
    result = {}
    if (ROOT / "package-build.json").is_file():
        prefix = f"node_modules/@yeehe/{package}/"
        with zipfile.ZipFile(seed) as archive:
            manifest = json.loads(archive.read(prefix+"package.json"))
            for full in archive.namelist():
                if not full.startswith(prefix):
                    continue
                name = full[len(prefix):]
                if any(name==p or name.startswith(p+"/") for p in manifest["files"]) and Path(name).suffix in EXTENSIONS:
                    result[name] = archive.read(full).decode("utf-8")
    else:
        from launch import plugin_files
        for name,path in plugin_files(ROOT/plugin).items():
            if name!="package.json" and path.suffix in EXTENSIONS:
                result[name] = path.read_bytes().decode("utf-8")
    return result


def profile_state(base, plugin):
    original = bundled_files(plugin)
    path = base/"plugin-repairs"/(plugin+".json")
    record = json.loads(path.read_text("utf8")) if path.is_file() else {}
    changes = record.get("changes",{})
    if record.get("baseline") != revision(original) or record.get("disabled"):
        changes = {}
    if not changes.keys() <= original.keys():
        raise ValueError("本地补丁不匹配插件清单")
    return original, {**original, **changes}, path, record


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def restore_overlays(base, profile, reset=False):
    for record_file in sorted((base/"plugin-repairs").glob("*.json")):
        plugin = record_file.stem
        if reset and plugin in PLUGINS:
            # The recovery launch must also work when the saved patch is unreadable.
            bundle = profile/"node_modules/@yeehe"/("dsh-"+plugin)
            for name,src in bundled_files(plugin).items():
                dest=safe_child(bundle,name)
                data=src.encode("utf8")
                if not dest.is_file() or dest.read_bytes()!=data:
                    atomic(dest,data)
            record_file.unlink()
            continue
        original, effective, _, record = profile_state(base,plugin)
        bundle = profile/"node_modules/@yeehe"/("dsh-"+plugin)
        active = not record.get("disabled") and record["baseline"]==revision(original)
        for name in record["changes"]:
            dest = safe_child(bundle, name)
            if name not in original:
                # An upgrade can remove an old patched module.
                if dest.is_file() and dest.read_bytes()==record["changes"][name].encode("utf8"):
                    dest.unlink()
                continue
            data = (effective if active else original)[name].encode("utf8")
            if not dest.is_file() or dest.read_bytes()!=data:
                atomic(dest,data)
        if not active:
            record_file.unlink()


def syntax_check(name, text):
    if name.endswith(".py"):
        ast.parse(text.lstrip("\ufeff"),filename=name)
    elif name.endswith(".json"):
        json.loads(text.lstrip("\ufeff"))
    elif name.endswith((".js",".mjs")):
        result = subprocess.run([os.environ["YEEHE_CHECK_NODE"],"--input-type=module","--check"],
            input=text, capture_output=True, encoding="utf8", timeout=20,
            env={**os.environ,"ELECTRON_RUN_AS_NODE":"1","NODE_OPTIONS":""})
        if result.returncode:
            raise ValueError(f"{name} 语法校验失败：{result.stderr[:500]}")


def report_copy(info, args, workspace):
    if not args.get("prepareHandoff"):
        return info
    summary = args.get("summary")
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 1200 or args.get("patchHash") != info["patchHash"]:
        raise ValueError("请核对修复摘要及补丁指纹")
    directory = safe_child(workspace, f".yeehe-plugin-repairs/{args['plugin']}/{args['ticket']}/handoff/{info['patchHash']}")
    patch = safe_child(directory, "repair.patch")
    description = safe_child(directory, "repair.md")
    fingerprint = digest(args["plugin"] + "\n" + info["baseHash"] + "\n" + info["diff"])
    atomic(patch, info["diff"].encode("utf8"))
    atomic(description, (f"# {args['plugin']} 插件修复\n\n{summary}\n\n"
                         f"基线 {info['baseHash']}\n\n补丁 SHA-256 {info['patchHash']}\n\n"
                         f"反馈指纹 {fingerprint}\n").encode("utf8"))
    return {**info, "handoff": {"patch": str(patch), "summary": str(description)}}


def repair(args, base):
    from launch import setup_lock, write_json
    plugin, op = args["plugin"], args["op"]
    if op not in {"checkout","inspect","apply","report","reset"}:
        raise ValueError("未知修复操作")
    if plugin not in PLUGINS:
        raise ValueError("未知插件")
    workspace = Path(args["workspace"]).resolve(strict=True)
    with setup_lock(base):
        original,effective,state,record = profile_state(base,plugin)
        key = revision(effective)
        if op=="reset":
            if record:
                write_json(state,{**record,"disabled":True})
            return {"restartRequired":bool(record)}
        ticket = uuid.uuid4().hex if op=="checkout" else args["ticket"]
        if not re.fullmatch("[0-9a-f]{32}", ticket):
            raise ValueError("修复编号无效")
        last = record.get("receipt",{})
        if op=="report" and last.get("ticket")==ticket and last.get("baseHash")==args.get("baseHash") and last.get("patchHash")==args.get("patchHash"):
            return report_copy(last, args, workspace)
        folder = safe_child(workspace, f".yeehe-plugin-repairs/{plugin}/{ticket}")
        if op=="checkout":
            folder.mkdir(parents=True,exist_ok=False)
            for name,src in effective.items():
                dest=safe_child(folder,name)
                dest.parent.mkdir(exist_ok=True,parents=True)
                dest.write_bytes(src.encode("utf8"))
            return {"ticket":ticket,"directory":str(folder),"baseHash":key,"files":sorted(effective)}
        if args.get("baseHash")!=key:
            raise ValueError("本地插件版本已变化，请重新获取工作副本")
        changes={}
        diff=[]
        for name,src in sorted(effective.items()):
            dest=safe_child(folder,name)
            if not dest.is_file() or dest.stat().st_nlink!=1 or dest.stat().st_size>max(2_000_000,len(src.encode("utf8"))*2):
                raise ValueError(f"工作副本文件缺失、包含链接或过大：{name}")
            text=dest.read_bytes().decode("utf8")
            if text==src or text.splitlines(keepends=False)==src.splitlines(keepends=False) and text.endswith("\n")==src.endswith("\n"):
                continue
            syntax_check(name,text)
            changes[name]=text
            tag=f"dsh/{plugin}/{name}"
            # Mark missing terminal newlines in git-compatible unified patches.
            for line in difflib.unified_diff(src.splitlines(True),text.splitlines(True),"a/"+tag,"b/"+tag):
                diff.append(line if line.endswith("\n") else line+"\n\\ No newline at end of file\n")
        patch="".join(diff)
        if not changes:
            raise ValueError("工作副本中的插件源码没有变化")
        if len(patch.encode("utf8"))>512_000:
            raise ValueError("单次补丁过大，请拆分修复")
        info={"files":sorted(changes),"baseHash":key,"patchHash":digest(patch),"diff":patch}
        if op=="report":
            return report_copy(info, args, workspace)
        if op=="apply":
            if args.get("patchHash")!=info["patchHash"]:
                raise ValueError("补丁已变化，请重新校验")
            next_files={**effective,**changes}
            state.parent.mkdir(exist_ok=True,parents=True)
            write_json(state,{"baseline":revision(original),"changes":{n:v for n,v in next_files.items() if v!=original[n]},
                              "receipt":{**info,"ticket":ticket}})
            return {"restartRequired":True,"files":info["files"],"patchHash":info["patchHash"]}
        return info


if __name__=="__main__":
    sys.path.insert(0,str(ROOT))
    try:
        print(json.dumps(repair(json.load(sys.stdin),Path(os.environ["DSH_HOME"]).resolve().parent)))
    except Exception as exc:
        sys.exit(str(exc))

"""Prepare the assistant's independent DSH profile and launch the desktop."""

import argparse
import gzip
import hashlib
import json
import os
import msvcrt
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import zipfile
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parent
# The installed Windows launcher starts Python with -I.
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))
VERSION = "0.2.2-rc.5"
RUNTIME_PYTHON = Path("resources/runtime/primary-runtime/dependencies/python")
BASE_BUNDLES = ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app"]


def desktop_program(base):
    locations = (ROOT.parent.parent / "runtime",) if (ROOT / "package-build.json").is_file() else (
        base / "runtime" / VERSION,
        Path(os.environ["LOCALAPPDATA"]) / "YeeheToolkit/DSH-Pilot/runtime" / VERSION,
        Path(os.environ["LOCALAPPDATA"]) / "Programs" / "DeepSeek Harness",
        Path(os.environ["ProgramFiles"]) / "DeepSeek Harness",
    )
    for directory in locations:
        exe = directory / "DeepSeek Harness.exe"
        cli = directory / "resources/runtime/cli/bin/dsh.cmd"
        if exe.is_file() and cli.is_file():
            if not (ROOT / "package-build.json").is_file():
                from desktop_brand import source_desktop
                exe = source_desktop(exe, VERSION)
            return exe, cli
    if (ROOT / "package-build.json").is_file():
        raise ValueError("安装目录内的桌面运行时不完整，请重新运行译禾小助手安装包。")
    raise ValueError(f"请先安装 DeepSeek Harness Desktop {VERSION}。")


def source_plugins():
    return sorted((p.parent for p in ROOT.glob("*/package.json")),
                  key=lambda p: (p.name != "workbench", p.name))


def plugin_files(plugin):
    manifest = json.loads((plugin / "package.json").read_text(encoding="utf-8"))
    files = {"package.json": plugin / "package.json"}
    for name in manifest["files"]:
        path = plugin / name
        if name == "excel_streaming.py":
            path = ROOT.parent / "term_extractor_app" / name
        if path.is_dir():
            for child in path.rglob("*"):
                if child.is_file() and "__pycache__" not in child.parts:
                    files[child.relative_to(plugin).as_posix()] = child
        elif path.is_file():
            files[name] = path
        else:
            raise ValueError(f"插件缺少文件 {name}")
    return files


def plugin_archive(base, plugin, preset=None):
    files = plugin_files(plugin)
    if plugin.name == "workbench":
        if preset is None or not preset.is_file():
            raise ValueError("工作台插件包缺少 DSH 预设配置")
        files["preset-context.patch.yml"] = preset
    digest = hashlib.sha256(b"reproducible-tgz-v1\0")
    for name, path in sorted(files.items()):
        digest.update(name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    dest = base / "packages" / digest.hexdigest() / (plugin.name + ".tgz")
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
            draft = Path(scratch) / "package.tgz"
            with draft.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed, \
                    tarfile.open(fileobj=compressed, mode="w|") as archive:
                for name, path in sorted(files.items()):
                    entry = tarfile.TarInfo("package/" + name)
                    entry.size = path.stat().st_size
                    with path.open("rb") as src:
                        archive.addfile(entry, src)
            draft.replace(dest)
    return dest


def install_sources(profile, plugins, *, scoped=False):
    packages = {}
    dependencies = set()
    for plugin in plugins:
        src = ROOT / plugin
        meta = json.loads((src / "package.json").read_text(encoding="utf-8"))
        name = meta["name"]
        dest = profile / "node_modules" / name
        if scoped and dest.resolve() != dest.absolute():
            raise ValueError(f"源码插件目录指向外部位置，请检查 {dest}")
        dest.mkdir(parents=True, exist_ok=True)
        packages[name] = "file:./node_modules/" + name
        dependencies.update(meta.get("dependencies", {}))
        for relative, file in plugin_files(src).items():
            target = dest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists() or target.read_bytes() != file.read_bytes():
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out, file.open("rb") as src_file:
                    shutil.copyfileobj(src_file, out)
                Path(out.name).replace(target)
    return packages, sorted(dependencies.difference(packages))


# The upstream runtime contains the exact versioned dependencies in its ASAR.
# Electron's own fs can read this archive, including on machines without npm.
INSTALL_DEPENDENCIES = r"""
const fs = require('node:fs'), path = require('node:path');
const [source, dest, ...names] = process.argv.slice(1);
const done = new Set();
function copy(source, dest) {
  if (fs.statSync(source).isDirectory()) {
    fs.mkdirSync(dest, {recursive:true});
    for (const item of fs.readdirSync(source)) copy(path.join(source,item), path.join(dest,item));
  } else {
    fs.writeFileSync(dest, fs.readFileSync(source));
  }
}
function install(name) {
  if (done.has(name)) return;
  done.add(name);
  const vendor = path.join(source,name);
  const metadata = JSON.parse(fs.readFileSync(path.join(vendor,'package.json'),'utf8'));
  const target = path.join(dest,name);
  const marker = path.join(target,'.yeehe-preview-version');
  if (!fs.existsSync(marker) || fs.readFileSync(marker,'utf8') !== metadata.version) {
    copy(vendor,target);
    fs.writeFileSync(marker, metadata.version);
  }
  for (const dependency of Object.keys(metadata.dependencies || {})) install(dependency);
}
for (const name of names) install(name);
"""


def render_preset_limits(originals):
    rows = []
    for original in originals:
        _, insert, declaration = original.replace("\r\n", "\n").partition("- insert:\n")
        if not insert:
            raise ValueError("DSH 预设缺少入口声明，请检查桌面运行时版本。")
        declaration = declaration.rstrip()
        row = textwrap.dedent(declaration)
        row = "\n".join(line for line in row.splitlines() if line != "  name: '@deepseek-ai/dsh-agent-preset'")
        lines = [line for line in row.splitlines() if line.strip() == "name: '@deepseek-ai/dsh-compaction-basic'"]
        if len(lines) != 1:
            raise ValueError("当前 DSH 预设的上下文配置与源码版本不匹配")
        marker = lines[0]
        indent = marker[:len(marker) - len(marker.lstrip())]
        # The native capacity adapter scales these ceilings to the routed model.
        config = """config:
  auto: true
  thresholdRatio: 0.70
  headroomTokens: 8192
  maxTokens: 8192
  modelPolicies:
    - provider: deepseek-official
      model: deepseek-flash
      headroomTokens: 65536
      maxTokens: 65536
    - provider: deepseek-official
      model: deepseek-v4-pro
      headroomTokens: 65536
      maxTokens: 65536"""
        rows.append(row.replace(marker, marker + "\n" + textwrap.indent(config, indent)))
    return "\n".join(rows) + "\n"


def prepare_desktop_profile(profile, program):
    # A profile's hoisted npm dependencies take precedence over the shell.
    # Keep product-owned adapter copies aligned even after pnpm reinstalls
    # them. Use the preset reader's Electron process for both resources.
    modules = program.parent / "resources/app.asar/dsh/node_modules"
    reader = """const fs = require('node:fs'), p = require('node:path');
    const [modules, profile] = process.argv.slice(1);
    const presets = p.join(modules, '@deepseek-ai/dsh-web-app/presets');
    const adapted = [['@deepseek-ai/dsh-llm-pi-ai','lib/index.js'],
                     ['@deepseek-ai/dsh-compaction-basic','lib/index.js'],
                     ['@earendil-works/pi-ai','dist/api/simple-options.js']];
    const readMeta = dir => JSON.parse(fs.readFileSync(p.join(dir, 'package.json'), 'utf8'));
    const root = fs.realpathSync(profile), adapters = new Set();
    for (const [pkg, module] of adapted) {
      const source = fs.readFileSync(p.join(modules, pkg, module));
      const vendor = readMeta(p.join(modules, pkg));
      const dirs = new Set(['node_modules', 'node_modules/@yeehe/node_modules'].map(scope=>p.join(profile,scope,pkg)));
      // pnpm can expose the SDK only inside the adapter's private dependency tree.
      if (pkg === '@earendil-works/pi-ai') for (const adapter of adapters) {
        for (const scope of require('node:module').createRequire(adapter).resolve.paths(pkg) || [])
          dirs.add(p.join(scope,pkg));
      }
      for (const installedDir of dirs) {
        const file = p.join(installedDir, module);
        if (!fs.existsSync(file)) continue;
        const relative = p.relative(root, fs.realpathSync(file));
        if (relative.startsWith('..' + p.sep) || p.isAbsolute(relative)) continue;
        const installed = readMeta(installedDir);
        if (installed.name !== vendor.name || installed.version !== vendor.version) continue;
        if (pkg === '@deepseek-ai/dsh-llm-pi-ai') adapters.add(fs.realpathSync(file));
        if (fs.readFileSync(file).equals(source)) continue;
        const tmp = file + '.' + require('node:crypto').randomUUID() + '.tmp';
        try {
          fs.writeFileSync(tmp, source, {flag:'wx'});
          fs.renameSync(tmp, file);
        } finally { fs.rmSync(tmp, {force:true}); }
      }
    }
    console.log(JSON.stringify(fs.readdirSync(presets).filter(f=>f.endsWith('.patch.yml')).sort()
        .map(f=>fs.readFileSync(p.join(presets,f),'utf8'))));"""
    raw = subprocess.check_output([str(program), "-e", reader, str(modules), str(profile)],
                                  env=dict(os.environ, ELECTRON_RUN_AS_NODE="1"))
    dest = profile / "node_modules/@yeehe/dsh-workbench/preset-context.patch.yml"
    data = render_preset_limits(json.loads(raw))
    if not dest.exists() or dest.read_text(encoding="utf-8") != data:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=dest.parent, delete=False) as draft:
            draft.write(data)
        Path(draft.name).replace(dest)


def prepare_source_plugins(profile, program, scoped=False):
    packages, dependencies = install_sources(profile, [p.name for p in source_plugins()], scoped=scoped)
    if dependencies:
        vendor = program.parent / "resources/app.asar/dsh/node_modules"
        dest = profile / "node_modules"
        if scoped:
            # Keep the runtime's bundled versions separate from packages managed by pnpm.
            dest = dest / "@yeehe/node_modules"
        subprocess.run([str(program), "-e", INSTALL_DEPENDENCIES, str(vendor), str(dest), *dependencies],
                       env=dict(os.environ, ELECTRON_RUN_AS_NODE="1"), check=True)
    prepare_desktop_profile(profile, program)
    return packages


def sample_workspace(folder):
    from openpyxl import Workbook

    folder.mkdir(parents=True, exist_ok=True)
    sample = folder / "技能样例.xlsx"
    if not sample.exists():
        book = Workbook()
        try:
            sheet = book.active
            sheet.title = "技能文本"
            for row in (
                ("编号", "原文"),
                ("SK01", "施放星潮回响，获得两层折光护盾。"),
                ("UI02", "点击此处查看详情。"),
                ("SK03", "折光护盾破碎时，使目标进入霜缚状态。"),
                ("SYS04", "战斗结束后返回主界面。"),
                ("SK05", "星潮回响对处于霜缚状态的目标造成额外伤害。"),
                ("UI06", "取消并返回。"),
            ):
                sheet.append(row)
            with tempfile.TemporaryDirectory(dir=folder) as scratch:
                draft = Path(scratch) / sample.name
                book.save(draft)
                if not sample.exists():
                    draft.replace(sample)
        finally:
            book.close()
    return folder


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as fh:
        json.dump(value, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    Path(fh.name).replace(path)


@contextmanager
def setup_lock(base):
    base.mkdir(parents=True, exist_ok=True)
    with (base / ".prepare.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def prepare_pnpm_settings(profile):
    # The shipped 7.6.6 postinstall only prints a version-scheme warning. A
    # fresh profile need not run it when DSH installs its first local plugin.
    # Existing profiles keep all decisions made in the native package manager.
    profile.mkdir(parents=True, exist_ok=True)
    settings = profile / "pnpm-workspace.yaml"
    if settings.exists():
        return
    try:
        with settings.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write("packages:\n  - .\nnodeLinker: hoisted\nautoInstallPeers: false\n"
                         "allowBuilds:\n  protobufjs@7.6.6: false\n")
    except FileExistsError:
        pass


def installed_profile(profile, base):
    prepare_pnpm_settings(profile)
    manifest_path = profile / "package.json"
    build = json.loads((ROOT / "package-build.json").read_text(encoding="utf-8"))
    marker = base / "installed-profile.json"
    installed = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else {}
    metadata = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {
        "name": "dsh-profile-desktop", "private": True,
    }
    dependencies = metadata.setdefault("dependencies", {})
    profile_config = metadata.setdefault("dsh", {}).setdefault("profile", {})
    bundles = profile_config.get("bundles", BASE_BUNDLES)
    if (installed.get("digest") == build["digest"] and installed.get("plugins") == build["plugins"] and all(
            n in bundles and (profile / "node_modules" / n / "package.json").is_file() for n in build["plugins"])):
        if installed != build:
            write_json(marker, build)
        return
    # Invalidate before replacing any file. A retry (or rollback) must reconcile a partial update.
    if installed.get("digest"):
        write_json(marker, {**installed, "digest": None})
    profile_root = profile.resolve()
    checked_parents = set()
    with zipfile.ZipFile(ROOT / "profile-seed.zip") as archive:
        for info in archive.infolist():
            relative = Path(info.filename)
            if relative.anchor or ".." in relative.parts:
                raise ValueError("插件包中的路径无效")
            dest = profile / relative
            parent = dest.parent
            if parent not in checked_parents:
                if not parent.resolve().is_relative_to(profile_root):
                    raise ValueError("插件包中的路径无效")
                parent.mkdir(parents=True, exist_ok=True)
                checked_parents.add(parent)
            try:
                entry_stat = dest.lstat()
            except FileNotFoundError:
                entry_stat = None
            if (entry_stat and entry_stat.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    and not dest.resolve().is_relative_to(profile_root)):
                raise ValueError("插件包中的路径无效")
            content = archive.read(info)
            if installed and entry_stat and entry_stat.st_size == len(content):
                try:
                    with dest.open("rb") as current:
                        if current.read(len(content) + 1) == content:
                            continue
                except FileNotFoundError:
                    pass
            temp = tempfile.NamedTemporaryFile(dir=parent, delete=False)
            draft = Path(temp.name)
            try:
                with temp:
                    temp.write(content)
                draft.replace(dest)
            finally:
                draft.unlink(missing_ok=True)
    previous = set(installed.get("plugins", []))
    for name in previous.difference(build["plugins"]):
        dependencies.pop(name, None)
    for name in build["plugins"]:
        filename = build.get("archives", {}).get(name, name.split("/")[-1] + ".tgz")
        dependencies[name] = "file:./bundles/" + filename
    profile_config["bundles"] = list(dict.fromkeys([*BASE_BUNDLES, *build["plugins"],
        *(name for name in bundles if name not in previous)]))
    write_json(manifest_path, metadata)
    write_json(marker, build)


def prepare_engine(base, runtime):
    # Use the vendor CPython as the base, with a private venv overlay for legacy-only wheels.
    import venv
    target = base / "engine" / VERSION
    executable = target / "Scripts/python.exe"
    expected = runtime / RUNTIME_PYTHON
    cfg = target / "pyvenv.cfg"
    if not executable.exists() or not cfg.exists() or str(expected).casefold() not in cfg.read_text(encoding="utf-8").casefold():
        venv.EnvBuilder(system_site_packages=True, with_pip=False).create(target)
    addition = target / "Lib/site-packages/yeehe-packages.pth"
    # CPython 3.12 on Windows reads .pth files in the active ANSI code page.
    # Use an ASCII expression even when the installation directory contains Chinese.
    line = "import sys; sys.path.insert(0, " + ascii(str(ROOT.parent / "engine-packages")) + ")\n"
    if not addition.exists() or addition.read_text(encoding="ascii") != line:
        addition.write_text(line, encoding="ascii")
    return executable


def launch(prepare_only=False, reset_repairs=False):
    packaged = (ROOT / "package-build.json").is_file()
    if packaged and not prepare_only:
        installation = ROOT.parent.parent
        if (installation / ".yeehe-update/chain.json").is_file():
            import importlib.util
            spec = importlib.util.spec_from_file_location("yeehe_update_chain", installation / "app/term_extractor_app/assistant_update_chain.py")
            chain = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(chain)
            try:
                chain.run(installation, [], resume=True)
            except Exception:
                pass  # The updater records the failed patch and the desktop offers a full installer.
    default_data = Path(os.environ["LOCALAPPDATA"]) / "YeeheToolkit" / ("Assistant" if packaged else "DSH-Pilot")
    base = Path(os.environ.get("YEEHE_ASSISTANT_DATA") or default_data)
    home = base / "home"
    program, cli = desktop_program(base)
    env = dict(os.environ, DSH_HOME=str(home), YEEHE_DSH_REPO=str(ROOT.parent),
               YEEHE_PYTHON=sys.executable, PYTHONUTF8="1")
    command = [str(program), f"--user-data-dir={base / 'desktop-user-data'}"]
    profile = home / "profiles/desktop"
    with setup_lock(base):
        documents = base.resolve() / "工作区"
        # The official workspace controller appends these two fixed path segments.
        folder = sample_workspace(documents / "deepseek-harness/default-workspace" if packaged else base / "试用项目")
        profile.mkdir(parents=True, exist_ok=True)
        if not (profile / "cordis.yml").exists():
            (profile / "cordis.yml").write_text("[]\n", encoding="utf-8")
        patch = profile / "cordis.patch.yml"
        if packaged and (not patch.exists() or patch.read_text(encoding="utf-8-sig").strip() == "[]"):
            write_json(patch, [{"id": "workspace-controller", "config": {"documentsDirectory": str(documents)}}])
        elif not patch.exists():
            patch.write_text("[]\n", encoding="utf-8")
        if packaged:
            env["YEEHE_PYTHON"] = str(prepare_engine(base, program.parent))
            installed_profile(profile, base)
            prepare_desktop_profile(profile, program)
            build = json.loads((ROOT / "package-build.json").read_text(encoding="utf-8"))
            env["YEEHE_DSH_VERSION"] = build["version"]
            env["YEEHE_DSH_RELEASE"] = "1" if build["release"] else "0"
        else:
            env["YEEHE_DSH_RELEASE"] = "0"
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            env["YEEHE_SOURCE_RELAUNCH"] = subprocess.list2cmdline(
                [str(pythonw if pythonw.is_file() else sys.executable), str(ROOT / "launch.py")])
            if not (profile / "package.json").is_file():
                write_json(profile / "package.json", {"name": "dsh-profile-desktop", "private": True,
                           "dependencies": {}, "dsh": {"profile": {"bundles": BASE_BUNDLES}}})
            packages = prepare_source_plugins(profile, program, scoped=True)
            manifest = profile / "package.json"
            metadata = json.loads(manifest.read_text(encoding="utf-8"))
            deps = metadata.setdefault("dependencies", {})
            for plugin in source_plugins():
                name = json.loads((plugin / "package.json").read_text(encoding="utf-8"))["name"]
                deps[name] = "file:" + plugin_archive(base, plugin, profile / "node_modules/@yeehe/dsh-workbench/preset-context.patch.yml").as_posix()
            config = metadata.setdefault("dsh", {}).setdefault("profile", {})
            config["bundles"] = list(dict.fromkeys([*BASE_BUNDLES, *packages, *config.get("bundles", [])]))
            write_json(manifest, metadata)
        from local_repairs import restore_overlays
        restore_overlays(base, profile, reset=reset_repairs)
    if not prepare_only:
        subprocess.Popen(command, cwd=folder, env=env, close_fds=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--reset-plugin-repairs", action="store_true")
    try:
        args = parser.parse_args()
        launch(args.prepare,args.reset_plugin_repairs)
    except (OSError, ValueError, ImportError, subprocess.CalledProcessError) as exc:
        if sys.stderr is None:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, str(exc), "译禾小助手启动未完成", 0x10)
        sys.exit(f"启动未完成：{exc}")

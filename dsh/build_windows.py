"""Build the offline x64 installer from the signed upstream desktop release and local plugins."""
import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sys
import tempfile
from urllib.request import urlopen
import zipfile

from launch import ROOT, VERSION, plugin_archive, render_preset_limits, source_plugins, write_json
from desktop_brand import APP_VERSION, BIRD_PNG, BIRD_ICO, branded_shell, shell_key

REPO = ROOT.parent
PACKAGING = ROOT / "packaging"
BUILD = REPO / "dist_clean/dsh-build"
CACHE = BUILD / "cache"
RELEASE = f"https://download.deepseek.com/dsh-desk/bin/win-x64/stable/deepseek-harness-{VERSION}-win-x64.exe"
RELEASE_SHA512 = base64.b64decode("fuoQRNZstCSpgmXpmrUrEtx4+dQ0VJg0zkBtMBFqP8E772upeG6Wx3aR+3D2mD57QGCqa+S7u8h5l1x1l6SxIg==").hex()
ARCHIVE_SHA256 = "0bb4889cd549170069c850ad91e845f26b4e9b73db2e0fce22dfa5e1b9b1975d"
NSIS_URL = "https://github.com/electron-userland/electron-builder-binaries/releases/download/nsis-3.0.4.1/nsis-3.0.4.1.7z"
NSIS_SHA512 = "54a3228b361d98d749396a511b3e2dae5e250fef81bd83f68ab017a4c8a585e50fd2973dde22a5580a0ff38dd596b6a3f181b5f42567d23f9d0a8fe1511cfdf9"


def digest(path, algorithm="sha256"):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, algorithm).hexdigest()


def download(name, url, expected):
    target = CACHE / name
    if target.is_file() and digest(target, "sha512") == expected:
        return target
    with tempfile.NamedTemporaryFile(dir=CACHE, delete=False) as temp:
        with urlopen(url, timeout=90) as src:
            shutil.copyfileobj(src, temp)
    part = Path(temp.name)
    if digest(part, "sha512") != expected:
        part.unlink()
        raise ValueError(f"下载校验失败：{name}")
    part.replace(target)
    return target


def upstream(sevenzip):
    installer = download("deepseek-installer.exe", RELEASE, RELEASE_SHA512)
    compressed = CACHE / "app-64.7z"
    if not compressed.is_file() or digest(compressed) != ARCHIVE_SHA256:
        subprocess.run([sevenzip, "e", "-y", "-bd", str(installer), "$PLUGINSDIR/app-64.7z",
                        "-o" + str(CACHE)], check=True)
    if digest(compressed) != ARCHIVE_SHA256:
        raise ValueError("官方桌面运行时校验失败")
    nsis = download("nsis.7z", NSIS_URL, NSIS_SHA512)
    compiler = CACHE / "nsis/makensis.exe"
    if not compiler.is_file():
        subprocess.run([sevenzip, "x", "-y", "-bd", str(nsis), "-o" + str(compiler.parent)], check=True)
    return compressed, compiler


def desktop_shell(sevenzip, archive):
    upstream_resources = CACHE / "original-desktop"
    source = upstream_resources / "resources/app.asar"
    if not (upstream_resources / ".ready").exists():
        subprocess.run([sevenzip, "x", "-y", "-bd", str(archive), "resources/app.asar",
                        "resources/app.asar.unpacked/*", "-o" + str(upstream_resources)], check=True)
        (upstream_resources / ".ready").touch()
    return branded_shell(source, VERSION, shell_key(source, VERSION))


def engine_dependencies(app):
    requirements = PACKAGING / "engine-requirements.txt"
    wheelhouse = CACHE / "wheels"
    wheelhouse.mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "--isolated", "download", "--disable-pip-version-check",
                    "--only-binary=:all:", "--index-url", "https://pypi.org/simple",
                    "--dest", str(wheelhouse), "-r", str(requirements)], check=True)
    subprocess.run([sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
                    "--no-index", "--no-compile", "--no-warn-script-location", "--no-deps",
                    "--find-links", str(wheelhouse), "-r", str(requirements),
                    "--target", str(app / "engine-packages")], check=True)
    # Command entrypoints can contain the build machine's Python path. The engine uses only imports.
    scripts = app / "engine-packages/bin"
    if scripts.is_dir():
        shutil.rmtree(scripts)
    scripts = app / "engine-packages/Scripts"
    if scripts.is_dir():
        shutil.rmtree(scripts)
    # pip records generated command entrypoints before they are removed.
    # Drop those stale rows so identical wheels build identical runtime trees.
    for record in (app / "engine-packages").glob("*.dist-info/RECORD"):
        with record.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        keep = [row for row in rows if row and not row[0].replace("\\", "/").lower().startswith(
            ("../../bin/", "../../scripts/", "bin/", "scripts/"))]
        if keep != rows:
            with record.open("w", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerows(keep)


def legacy_files(app):
    module = REPO / "term_extractor_app"
    for src in module.rglob("*"):
        if src.is_file() and src.suffix in {".py", ".json", ".js", ".html", ".css"} and "__pycache__" not in src.parts:
            dest = app / src.relative_to(REPO)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
    config = json.loads((REPO / "feishu-transfer.json").read_text(encoding="utf-8-sig"))
    if set(config) != {"bot_app_id", "gateway_url"} or not config["gateway_url"].startswith("https://") or not config["bot_app_id"].startswith("cli_"):
        raise ValueError("飞书安装配置仅允许公开应用 ID 和 HTTPS 网关地址")
    cert = (REPO / "feishu-transfer-ca.pem").read_bytes()
    if b"BEGIN CERTIFICATE" not in cert or b"PRIVATE KEY" in cert:
        raise ValueError("只可打包公开的飞书网关 CA 证书")
    write_json(app / "feishu-transfer.json", config)
    (app / "feishu-transfer-ca.pem").write_bytes(cert)


def write_profile_seed(seed, target):
    with zipfile.ZipFile(target, "w") as archive:
        for folder in ("bundles", "node_modules"):
            for src in sorted((seed / folder).rglob("*")):
                if src.is_file() and src.name != ".package-lock.json":
                    # A fresh npm install changes mtimes even when the payload is identical.
                    entry = zipfile.ZipInfo(src.relative_to(seed).as_posix())
                    archive.writestr(entry, src.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=4)


def plugin_seed(app, stage, fixture, shell):
    # pnpm reconstructs node_modules from these tarballs on a native plugin install.
    # Ship the derived DSH configuration in the bundle as well as the live profile.
    sys.path.insert(0, str(REPO / "scripts"))
    from build_assistant_patch import asar_members
    members = asar_members(shell)
    prefix = "dsh/node_modules/@deepseek-ai/dsh-web-app/presets/"
    originals = []
    with shell.open("rb") as stream:
        for name in sorted(members):
            if name.startswith(prefix) and name.endswith(".patch.yml") and "/" not in name[len(prefix):]:
                offset, size = members[name]
                stream.seek(offset)
                originals.append(stream.read(size).decode("utf-8"))
    if not originals:
        raise ValueError("DSH 安装资源中缺少预设配置")
    preset = stage / "preset-context.patch.yml"
    preset.write_text(render_preset_limits(originals), encoding="utf-8")
    packages = [plugin_archive(CACHE, folder, preset) for folder in source_plugins()]
    names = [json.loads((folder / "package.json").read_text(encoding="utf-8"))["name"]
             for folder in source_plugins()]
    if not names or names[0] != "@yeehe/dsh-workbench":
        raise ValueError("安装包必须包含译禾工作台")
    seed = stage / "seed"
    (seed / "bundles").mkdir(parents=True)
    dependencies = {}
    archives = {}
    for name, package in zip(names, packages, strict=True):
        filename = name.split("/")[-1] + "-" + package.parent.name[:16] + ".tgz"
        archives[name] = filename
        shutil.copyfile(package, seed / "bundles" / filename)
        dependencies[name] = "file:bundles/" + filename
    write_json(seed / "package.json", {"name": "yeehe-assistant-bundles", "private": True, "dependencies": dependencies})
    # DSH's own resolver supplies the host's single Cordis and remaining built-in peers.
    npm = shutil.which("npm.cmd")
    if not npm:
        raise ValueError("构建机需要 npm")
    subprocess.run([npm, "install", "--no-audit", "--no-fund", "--legacy-peer-deps", "--no-bin-links",
                    "--ignore-scripts", "--registry=https://registry.npmjs.org"], cwd=seed, check=True)
    plugin_zip = app / "dsh/profile-seed.zip"
    write_profile_seed(seed, plugin_zip)
    write_json(app / "dsh/package-build.json", {"digest": digest(plugin_zip), "plugins": names, "archives": archives,
               "dsh": VERSION, "version": APP_VERSION, "release": not fixture})
    return names


def build(output, fixture=False):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        raise ValueError("请使用 Windows x64 Python 3.12 构建")
    CACHE.mkdir(parents=True, exist_ok=True)
    sevenzip = Path(shutil.which("7z.exe") or Path(os.environ["ProgramFiles"]) / "7-Zip/7z.exe")
    if not sevenzip.is_file():
        raise ValueError("构建机需要 7-Zip")
    archive, nsis = upstream(sevenzip)
    shell = desktop_shell(sevenzip, archive)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="stage-") as temp:
        stage = Path(temp)
        app = stage / "app"
        (app / "dsh").mkdir(parents=True)
        (app / "update").mkdir()
        shutil.copyfile(PACKAGING / "assistant_patch.py", app / "update/assistant_patch.py")
        shutil.copyfile(ROOT / "launch.py", app / "dsh/launch.py")
        shutil.copyfile(ROOT / "local_repairs.py", app / "dsh/local_repairs.py")
        shutil.copyfile(PACKAGING / "LICENSE-DeepSeek.txt", app / "LICENSE-DeepSeek.txt")
        shutil.copyfile(sevenzip.parent / "License.txt", app / "LICENSE-7-Zip.txt")
        legacy_files(app)
        engine_dependencies(app)
        names = plugin_seed(app, stage, fixture, shell)
        launcher = stage / "YeeheAssistant.exe"
        common = [str(nsis), "/V2", "/INPUTCHARSET", "UTF8", "/DPRODUCT_VERSION=" + APP_VERSION,
                  "/DAPP_ICON=" + str(BIRD_ICO),
                  "/DLAUNCHER=" + str(launcher)]
        # The launcher owns startup recovery and must remain runnable while a
        # patch is restored. Its file version tracks the launcher, not the app.
        launcher_args = [arg if not arg.startswith("/DPRODUCT_VERSION=") else "/DPRODUCT_VERSION=1.0.0"
                         for arg in common]
        subprocess.run([*launcher_args, str(PACKAGING / "launcher.nsi")], check=True)
        # Build to a temporary output; an interrupted rebuild preserves the last usable package.
        draft = stage / "installer.exe"
        subprocess.run([*common, "/DOUTPUT=" + str(draft), "/DSTAGE=" + str(stage),
                        "/DBRANDED_ASAR=" + str(shell), "/DAPP_LOGO=" + str(BIRD_PNG),
                        "/DRUNTIME_ARCHIVE=" + str(archive), "/DSEVENZIP=" + str(sevenzip.parent),
                        str(PACKAGING / "assistant.nsi")], check=True)
        draft.replace(output)
    print(f"{output}\n{output.stat().st_size} bytes\nSHA-256 {digest(output)}\n" + ", ".join(names))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=REPO / f"dist_clean/译禾小助手-{APP_VERSION}-内部测试-x64.exe")
    parser.add_argument("--fixture", action="store_true", help="Disable production task reporting for synthetic acceptance.")
    args = parser.parse_args()
    build(args.output.resolve(), args.fixture)

"""Build and reuse the same branded Electron shell for source and installer runs."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import _winapi


ROOT = Path(__file__).resolve().parent
PACKAGING = ROOT / "packaging"
CACHE = ROOT.parent / "dist_clean/dsh-build/cache"
APP_VERSION = "0.1.20"
BIRD_PNG = PACKAGING / "yeehe-bird.png"
BIRD_ICO = PACKAGING / "yeehe-bird.ico"
SHELL_FILES = (
    "brand_desktop.mjs", "pressure-backoff.mjs", "context-budget.mjs", "desktop-entry.mjs", "yeehe-updates.mjs", "update-patch.mjs",
    "company-bridge.mjs", "company-welcome.mjs", "welcome.html", "welcome.css", "welcome.js", "yeehe-bird.png", "yeehe-bird.ico",
)


def shell_key(source, version):
    stat = source.stat()
    # Fingerprint the pinned runtime without reading its 200 MB ASAR on every launch.
    key = hashlib.sha256(f"{source.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{APP_VERSION}|{version}".encode())
    key.update(Path(__file__).read_bytes())
    key.update((ROOT / "workbench/company-auto.mjs").read_bytes())
    key.update((ROOT.parent / "services/model_relay/model-capabilities.json").read_bytes())
    key.update((ROOT.parent / 'feishu-transfer-ca.pem').read_bytes())
    for name in SHELL_FILES:
        key.update((PACKAGING / name).read_bytes())
    return key.hexdigest()


def shell_writer():
    tools = CACHE / "asar-tools"
    entry = Path("node_modules/@electron/asar/lib/asar.js")
    if not (tools / entry).is_file():
        CACHE.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as scratch:
            install = Path(scratch) / "tools"
            subprocess.run([shutil.which("npm.cmd") or "npm.cmd", "install", "--prefix", str(install),
                            "--no-fund", "--no-audit", "--ignore-scripts", "--save-exact",
                            "@electron/asar@4.3.4", "--registry=https://registry.npmjs.org"], check=True)
            if not (tools / entry).is_file():
                try:
                    install.rename(tools)
                except FileExistsError:
                    if not (tools / entry).is_file():
                        raise
    return tools / entry


def write_shell(source, draft, version):
    subprocess.run(["node", str(PACKAGING / "brand_desktop.mjs"), str(source), str(draft),
                    str(shell_writer()), str(PACKAGING), str(BIRD_PNG), APP_VERSION, version],
                   check=True)


def branded_shell(source, version, key):
    dest = CACHE / "shells" / key / "app.asar"
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
            draft = Path(scratch) / "app.asar"
            write_shell(source, draft, version)
            try:
                draft.rename(dest)
            except FileExistsError:
                # Another source launch completed the identical shell first.
                if not dest.is_file():
                    raise
    return dest


def share_file(source, target):
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def source_desktop(program, version):
    resources = program.parent / "resources"
    source = resources / "app.asar"
    key = shell_key(source, version)
    # Keep the source runtime on the same volume as the vendor release when possible.
    # No writes go through links into vendor directories, and profiles stay independent.
    cache = Path(os.environ.get("YEEHE_DSH_SOURCE_CACHE") or
                 Path(os.environ["LOCALAPPDATA"]) / "YeeheToolkit/DSH-Pilot/source-runtime")
    target = cache / key
    if (target / program.name).is_file():
        return target / program.name
    print("正在准备译禾小助手的桌面资源…", flush=True)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as scratch:
        draft = Path(scratch) / "runtime"
        output = draft / "resources"
        output.mkdir(parents=True)
        _winapi.CreateJunction(str(program.parent / "locales"), str(draft / "locales"))
        for path in program.parent.iterdir():
            if path.is_file() and (path == program or path.suffix in {".dll", ".pak", ".dat", ".bin"}
                                   or path.name in {"version", "vk_swiftshader_icd.json",
                                                    "LICENSE.electron.txt", "LICENSES.chromium.html"}):
                share_file(path, draft / path.name)
        for name in ("runtime", "app.asar.unpacked"):
            _winapi.CreateJunction(str(resources / name), str(output / name))
        for name in ("default_app.asar", "elevate.exe"):
            if (resources / name).is_file():
                share_file(resources / name, output / name)
        # ASAR tools write an unpacked sibling. Keep temporary output separate
        # from the junction to the signed runtime's original native libraries.
        shell = Path(scratch) / "app.asar"
        write_shell(source, shell, version)
        shell.replace(output / "app.asar")
        # Repo assets can be edited in-place; snapshots must keep their own bytes.
        shutil.copyfile(BIRD_PNG, output / "yeehe-icon.png")
        shutil.copyfile(BIRD_ICO, output / "yeehe-tray.ico")
        try:
            draft.rename(target)
        except FileExistsError:
            if not (target / program.name).is_file():
                raise
    return target / program.name

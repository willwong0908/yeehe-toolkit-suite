"""Launch the local AI translation demo in a dedicated native DSH Desktop profile."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from launch import BASE_BUNDLES, ROOT, VERSION, desktop_program, prepare_source_plugins, setup_lock, write_json


def prepare(base, program):
    profile = base / "home/profiles/desktop"
    profile.mkdir(parents=True, exist_ok=True)
    project = base / "项目" / "雾港灯会"
    project.mkdir(parents=True, exist_ok=True)
    packages = prepare_source_plugins(profile, program)
    write_json(profile / "package.json", {
        "name":"yeehe-local-translation-preview", "private":True, "dependencies":packages,
        "dsh":{"profile":{"bundles":[*BASE_BUNDLES, *packages]}},
    })
    write_json(profile / "cordis.yml", [])
    if not (profile / "cordis.patch.yml").exists():
        write_json(profile / "cordis.patch.yml", [
            {"id":"workspace-controller","config":{"documentsDirectory":str(base / "项目")}},
            {"id":"agent-default-model","config":{"provider":"yeehe-preview","model":"translation-demo"}},
            {"id":"llm-deepseek", "config":{"baseURL":"http://127.0.0.1:1",
                                          "apiKeyEnv":"YEEHE_PREVIEW_MARKER"}},
            {"id":"locale","config":{"preference":"zh-CN"}},
        ])
    return project


def run(data=None, qa=False, prepare_only=False):
    default = Path(os.environ["LOCALAPPDATA"]) / "YeeheToolkit" / "TranslationPreview"
    base = (data or default).resolve()
    marker = base / ".yeehe-translation-preview"
    if base.exists() and not marker.exists() and any(base.iterdir()):
        raise ValueError("预览目录须为空或由翻译样板创建，以免修改现有项目。")
    base.mkdir(parents=True, exist_ok=True)
    marker.touch(exist_ok=True)
    program, _ = desktop_program(base)
    with setup_lock(base):
        project = prepare(base, program)
    if prepare_only:
        print(base)
        return
    system_names = {
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PROCESSOR_ARCHITECTURE", "OS",
        "NUMBER_OF_PROCESSORS", "PATHEXT", "PROGRAMFILES", "PROGRAMFILES(X86)",
        "PROGRAMDATA", "PUBLIC", "TEMP", "TMP", "USERPROFILE", "USERNAME",
        "HOMEPATH", "HOMEDRIVE", "LOCALAPPDATA", "APPDATA", "PATH", "LANG",
    }
    env = {k:v for k,v in os.environ.items() if k.upper() in system_names}
    env.update(DSH_HOME=str(base / "home"), YEEHE_ASSISTANT_DATA=str(base),
               YEEHE_DSH_REPO=str(ROOT.parent), YEEHE_PYTHON=sys.executable,
               YEEHE_DSH_RELEASE="0", YEEHE_TRANSLATION_PREVIEW="1",
               YEEHE_TRANSLATION_PREVIEW_PROJECT=str(project),
               YEEHE_PREVIEW_MARKER="local-demo-no-remote-credential", PYTHONUTF8="1")
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    env["YEEHE_SOURCE_RELAUNCH"] = subprocess.list2cmdline(
        [str(pythonw if pythonw.is_file() else sys.executable), str(Path(__file__).resolve()),
         "--data-dir", str(base)])
    cmd = [str(program), "--user-data-dir=" + str(base / "desktop-data"), "--lang=zh-CN"]
    if qa:
        cmd.extend(["--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0"])
    child = subprocess.Popen(cmd, env=env, cwd=project, close_fds=True)
    print(f"译禾 AI 翻译样板已启动（进程 {child.pid}）\n{base}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="使用一个独立的预览目录")
    parser.add_argument("--qa", action="store_true", help="用临时预览目录并仅在本机开放调试端口")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    location = args.data_dir or (Path(tempfile.mkdtemp(prefix="yeehe-translation-demo-")) if args.qa else None)
    run(location, args.qa, args.prepare_only)

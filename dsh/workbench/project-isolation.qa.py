"""Exercise the actual desktop with disposable projects and offline group membership."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from translation_preview import ROOT, desktop_program, prepare, write_json

def run():
    base = Path(tempfile.mkdtemp(prefix="yeehe-project-isolation-"))
    exe, _ = desktop_program(base)
    prepare(base, exe)
    profile = base / "home/profiles/desktop"
    # Observe the same command resolutions used by the desktop shortcut menu.
    # Only instrument the disposable copy, never the production workbench.
    client = profile / "node_modules/@yeehe/dsh-workbench/client.mjs"
    assert client.resolve().is_relative_to(base) and client.stat().st_nlink == 1
    source = client.read_text(encoding="utf8")
    anchor = "const api=makeApi(ctx);"
    assert source.count(anchor) == 1
    client.write_text(source.replace(anchor, anchor + '''
      globalThis.qaProjectShortcuts = () => {
        const registry = ctx.get('shortcuts').registry;
        const view = {region:'page', modal:null, target:document.activeElement};
        return Object.fromEntries(['session.archive','session.fork','workspace.files'].map(id =>
          [id, registry.commands.get(id).resolve(view).status]));
      };
'''), encoding="utf8")
    bridge = profile / "node_modules/@yeehe/dsh-integrations/backend.py"
    assert bridge.resolve().is_relative_to(base)
    bridge.write_text('''import json, sys
p = json.load(sys.stdin)
assert p["module"] == "feishu"
answers = {"account": {"bound": True,"username": "模拟账号"}, "groups": {"groups": [
    {"id":"oc_ab11","name":"星港测试群"},{"id":"oc_cd22","name":"灯会测试群"}]}}
print(json.dumps({"ok":True,"data":answers[p["op"]]}))
''',encoding="utf8")
    general = base / "workspaces/deepseek-harness/default-workspace"
    general.mkdir(parents=True)
    config = profile / "cordis.patch.yml"
    cfg = json.loads(config.read_text(encoding="utf8"))
    for row in cfg:
        if row["id"] == "workspace-controller":
            row["config"]["documentsDirectory"] = str(base/"workspaces")
    write_json(config, cfg)
    keep = "SYSTEMROOT WINDIR COMSPEC PROCESSOR_ARCHITECTURE OS NUMBER_OF_PROCESSORS PATHEXT PROGRAMFILES PROGRAMFILES(X86) PROGRAMDATA PUBLIC TEMP TMP PATH LANG"
    env = {k:v for k,v in os.environ.items() if k.upper() in keep.split()}
    for name in ("USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        folder = base / name
        folder.mkdir()
        env[name] = str(folder)
    for special in ("Desktop", "Documents", "Downloads"):
        (base/"USERPROFILE"/special).mkdir()
    env.update(DSH_HOME=str(base/"home"), YEEHE_ASSISTANT_DATA=str(base), YEEHE_DSH_REPO=str(ROOT.parent),
               YEEHE_PYTHON=sys.executable, PYTHONUTF8="1", YEEHE_DSH_RELEASE="0", YEEHE_PREVIEW_MARKER="offline")
    output = ROOT.parent / "output/playwright/project-isolation"
    output.mkdir(parents=True,exist_ok=True)
    print("Disposable profile:",base,flush=True)
    with (base/"desktop.log").open("wb") as log:
        desktop = subprocess.Popen([str(exe),"--user-data-dir="+str(base/"desktop-data"),
            "--remote-debugging-address=127.0.0.1","--remote-debugging-port=0","--lang=zh-CN"],
            cwd=general, env=env, stdout=log, stderr=log)
        try:
            for _ in range(160):
                if (base/"desktop-data/DevToolsActivePort").is_file():
                    break
                if desktop.poll() is not None:
                    raise RuntimeError("The isolated desktop exited before it was ready")
                time.sleep(.25)
            subprocess.run(["node", str(Path(__file__).with_suffix(".cjs")), str(base), str(output), *sys.argv[1:]],
                           cwd=ROOT.parent,check=True,timeout=140)
        finally:
            if desktop.poll() is None:
                desktop.terminate()
                desktop.wait(timeout=10)
    with sqlite3.connect(base/"home/yeehe-workbench/projects.sqlite") as db:
        projects = db.execute("SELECT module, name, cwd, session_id FROM projects").fetchall()
    assert len(projects) == len(set(p[3] for p in projects)) == 6, projects
    assert len(set(p[2] for p in projects)) == 4, projects
    print("Six independent sessions, with exactly three sessions intentionally bound to one directory.")

if __name__ == "__main__":
    run()

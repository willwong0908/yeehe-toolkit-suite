"""Exercise the actual desktop selectors in an isolated profile with a synthetic memoQ catalog."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from translation_preview import desktop_program, prepare, write_json


CATALOG = '''from uuid import UUID
def catalog(request):
    if request["op"] != "catalog":
        raise ValueError("Only the offline catalog is available")
    kind = request["kind"]
    return [dict(id=str(UUID(int=i + (1000 if kind == "tb" else 0))),
                 name=f"QA {kind.upper()} {i:03d}", project="模拟项目",
                 languages=["zho-CN", "eng"], modified="2026-12-01") for i in range(1, 146)]
'''


def main():
    base = Path(tempfile.mkdtemp(prefix="yeehe-library-footer-"))
    program, _ = desktop_program(base)
    prepare(base, program)
    profile = base / "home/profiles/desktop"
    plugins = profile / "node_modules/@yeehe"
    # Only the installed test copies change. The production UI, saves and project state are real.
    for plugin, source in [("review", "operations.py"), ("preprocess", "classic.py")]:
        folder = plugins / ("dsh-" + plugin)
        (folder / "footer_catalog.py").write_text(CATALOG, encoding="utf8")
        script = folder / source
        original = script.read_text(encoding="utf8")
        actual = "from term_extractor_app.ai_review.memoq_references import main as memoq_references"
        assert original.count(actual) == 1
        script.write_text(original.replace(actual, "from footer_catalog import catalog as memoq_references"), encoding="utf8")
    bridge = plugins / "dsh-translation-preview/memoq_resources.py"
    bridge.write_text(CATALOG + "\nimport json, sys\nprint(json.dumps(catalog(json.load(sys.stdin))))\n", encoding="utf8")
    project = base / "workspaces/deepseek-harness/default-workspace"
    project.mkdir(parents=True)
    settings = profile / "cordis.patch.yml"
    config = json.loads(settings.read_text(encoding="utf8"))
    for item in config:
        if item["id"] == "workspace-controller":
            item["config"]["documentsDirectory"] = str(base / "workspaces")
        if item["id"] == "agent-default-model":
            item["config"] = dict(provider="deepseek-official", model="deepseek-flash")
    write_json(settings, config)
    names = "SYSTEMROOT WINDIR COMSPEC PROCESSOR_ARCHITECTURE OS NUMBER_OF_PROCESSORS PATHEXT PROGRAMFILES PROGRAMFILES(X86) PROGRAMDATA PUBLIC TEMP TMP USERPROFILE USERNAME HOMEPATH HOMEDRIVE PATH LANG"
    env = {k:v for k,v in os.environ.items() if k.upper() in names.split()}
    for name in ["APPDATA", "LOCALAPPDATA"]:
        (base / name).mkdir()
        env[name] = str(base / name)
    repo = Path(__file__).resolve().parents[2]
    env.update(DSH_HOME=str(base/"home"), YEEHE_ASSISTANT_DATA=str(base), YEEHE_DSH_REPO=str(repo),
               YEEHE_PYTHON=sys.executable, YEEHE_DSH_RELEASE="0", PYTHONUTF8="1", YEEHE_PREVIEW_MARKER="offline-fixture")
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    print("Disposable test profile:", base, flush=True)
    with (base/"desktop.log").open("wb") as log:
        desktop = subprocess.Popen([str(program), "--user-data-dir="+str(base/"desktop-data"),
                                    "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                                    "--lang=zh-CN"], env=env, cwd=project, stdout=log, stderr=log)
        try:
            for _ in range(120):
                if (base/"desktop-data/DevToolsActivePort").is_file():
                    break
                if desktop.poll() is not None:
                    raise RuntimeError("The isolated desktop exited")
                time.sleep(0.25)
            return subprocess.run(["node", str(Path(__file__).with_suffix(".cjs")), str(base), str(output)], cwd=repo).returncode
        finally:
            if desktop.poll() is None:
                desktop.terminate()
                desktop.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(main())

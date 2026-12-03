import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_repairs as repairs


@pytest.fixture(params=["source","installed"])
def project(tmp_path, monkeypatch, request):
    root=tmp_path/"app"
    root.mkdir()
    manifest=json.dumps({"files":["index.mjs","operations.py"]})
    originals={"package.json":manifest,"index.mjs":"export const n=1\n","operations.py":"def run(): return 1\n"}
    if request.param=="installed":
        (root/"package-build.json").write_text("{}")
        with zipfile.ZipFile(root/"profile-seed.zip","w") as out:
            for name,text in originals.items():
                out.writestr("node_modules/@yeehe/dsh-review/"+name,text)
    else:
        (root/"review").mkdir()
        for name,text in originals.items():
            (root/"review"/name).write_text(text)
    monkeypatch.setattr(repairs,"ROOT",root)
    monkeypatch.setenv("YEEHE_CHECK_NODE",shutil.which("node"))
    ws=tmp_path/"project"
    ws.mkdir()
    base=tmp_path/"assistant"
    args={"workspace":str(ws),"plugin":"review"}
    checked=repairs.repair({**args,"op":"checkout"},base)
    return base,Path(checked["directory"]),{**args,"ticket":checked["ticket"],"baseHash":checked["baseHash"]}


def test_activate_report_restart_and_restore(project):
    base,copy,args=project
    file=copy/"operations.py"
    before=file.read_bytes()
    file.write_bytes(b"def run(): return 2\n")
    diff=repairs.repair({**args,"op":"inspect"},base)
    assert diff["files"]==["operations.py"] and "-def run(): return 1" in diff["diff"]
    (copy/"user-notes.txt").write_text("cannot be uploaded")
    with pytest.raises(ValueError,match="补丁已变化"):
        repairs.repair({**args,"op":"apply","patchHash":"stale"},base)
    args["patchHash"]=diff["patchHash"]
    assert repairs.repair({**args,"op":"apply"},base)["restartRequired"]
    profile=base/"profile"
    dest=profile/"node_modules/@yeehe/dsh-review/operations.py"
    repairs.restore_overlays(base,profile)
    assert dest.read_bytes()==file.read_bytes()
    report=repairs.repair({**args,"op":"report"},base)
    assert report["diff"]==diff["diff"] and "user-notes" not in report["diff"]
    handoff=repairs.repair({**args,"op":"report","summary":"复现并验证","prepareHandoff":True},base)["handoff"]
    assert Path(handoff["patch"]).read_bytes()==diff["diff"].encode()
    assert "复现并验证" in Path(handoff["summary"]).read_text("utf8")
    with pytest.raises(ValueError,match="版本已变化"):
        repairs.repair({**args,"op":"apply"},base)
    repairs.repair({**args,"op":"reset"},base)
    repairs.restore_overlays(base,profile)
    assert dest.read_bytes()==before


def test_invalid_edits_and_traversal(project):
    base,copy,args=project
    with pytest.raises(ValueError,match="无效"):
        repairs.repair({**args,"op":"inspect","ticket":"../project"},base)
    (copy/"index.mjs").write_text("export const =")
    with pytest.raises(ValueError,match="语法"):
        repairs.repair({**args,"op":"inspect"},base)
    assert not (base/"plugin-repairs/review.json").exists()

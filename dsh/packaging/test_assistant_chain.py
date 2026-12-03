import json
import hashlib
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from term_extractor_app import assistant_update_chain as chain
import assistant_patch as patch


def test_chain_resumes_after_a_completed_step_without_repeating_it(tmp_path, monkeypatch):
    root = tmp_path
    build = root / "app/dsh/package-build.json"
    build.parent.mkdir(parents=True)
    build.write_text('{"version":"0.1.4"}')
    calls = []

    def write_json(path, value):
        path.write_text(json.dumps(value))

    def apply(root, path, digest, source, target):
        calls.append((source, target))
        build.write_text(json.dumps({"version": target}))
        if target == "0.1.5":
            raise KeyboardInterrupt()

    fake = SimpleNamespace(BUILD="app/dsh/package-build.json", recover=lambda root: None,
        atomic_json=write_json, apply=apply, installed_version=lambda *args: None)
    monkeypatch.setattr(chain, "helper", lambda root: fake)
    steps = [{"from":"0.1.4","to":"0.1.5","file":str(root/"a"),"hash":"a"},
             {"from":"0.1.5","to":"0.1.6","file":str(root/"b"),"hash":"b"}]
    with pytest.raises(KeyboardInterrupt):
        chain.run(root, steps)
    assert (root / ".yeehe-update/chain.json").exists()
    chain.run(root, [], resume=True)
    assert calls == [("0.1.4","0.1.5"),("0.1.5","0.1.6")]
    assert json.loads(build.read_text())["version"] == "0.1.6"
    assert not (root / ".yeehe-update/chain.json").exists()


def test_two_real_patches_are_applied_and_invalid_second_step_keeps_first(tmp_path, monkeypatch):
    root = tmp_path / "installed"
    root.mkdir()
    monkeypatch.setattr(chain, "helper", lambda root: patch)
    monkeypatch.setattr(patch, "installed_version", lambda *args: None)
    initial = {patch.BUILD:b'{"version":"0.1.4"}', patch.ASAR:b"version 14"}
    for name, content in initial.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    def package(source, target, old, new):
        path = tmp_path / (source + "-" + target + ".zip")
        files = []
        with zipfile.ZipFile(path, "w") as archive:
            for i, name in enumerate(old):
                before, after = old[name], new[name]
                files.append({"path":name,"old":hashlib.sha256(before).hexdigest(),
                              "new":hashlib.sha256(after).hexdigest(),"size":len(after)})
                archive.writestr(f"data/{i}", after)
            archive.writestr("patch.json", json.dumps({"format":patch.FORMAT,"from":source,"to":target,"files":files}))
        return {"from":source,"to":target,"file":str(path),"hash":patch.sha(path)}
    middle = {patch.BUILD:b'{"version":"0.1.5"}',patch.ASAR:b"version 15"}
    final = {patch.BUILD:b'{"version":"0.1.6"}',patch.ASAR:b"version 16"}
    one=package("0.1.4","0.1.5",initial,middle)
    two=package("0.1.5","0.1.6",middle,final)
    broken={**two,"hash":"0"*64}
    with pytest.raises(ValueError):
        chain.run(root,[one,broken])
    assert (root / patch.BUILD).read_bytes()==middle[patch.BUILD]
    assert (root / patch.ASAR).read_bytes()==middle[patch.ASAR]
    assert json.loads((tmp_path/"patch-failed.json").read_text())["hash"]=="0"*64
    chain.run(root,[two])
    assert (root / patch.BUILD).read_bytes()==final[patch.BUILD]
    assert (root / patch.ASAR).read_bytes()==final[patch.ASAR]

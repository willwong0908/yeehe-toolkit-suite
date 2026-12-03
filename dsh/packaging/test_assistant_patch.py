import json
import hashlib
from pathlib import Path
import zipfile

import pytest

import assistant_patch as patch


@pytest.fixture
def update(tmp_path):
    root = tmp_path / "installed"
    items = {
        patch.ASAR: (b"keep this block", b"prefix: keep this block"),
        patch.BUILD: (b'{"version":"0.1.4"}', b'{"version":"0.1.5"}'),
        "app/term_extractor_app/keep.py": (b"old code", None),
        "app/term_extractor_app/new.py": (None, b"new code"),
    }
    package = tmp_path / "patch.zip"
    entries = []
    def hash_bytes(data):
        return hashlib.sha256(data).hexdigest() if data is not None else None

    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        for i, (name, (old, new)) in enumerate(items.items()):
            if old is not None:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(old)
            entry = {"path": name, "old": hash_bytes(old), "new": hash_bytes(new), "size": len(new or b"")}
            if name == patch.ASAR:
                entry["ranges"] = [["data", 0, 8], ["base", 0, len(old)]]
                archive.writestr(f"data/{i}", new[:8])
            elif new is not None:
                archive.writestr(f"data/{i}", new)
            entries.append(entry)
        archive.writestr("patch.json", json.dumps(
            {"format": patch.FORMAT, "from": "0.1.4", "to": "0.1.5", "files": entries}))
    (root / "workspace.txt").write_text("user")
    return root, package, items


def assert_tree(root, items, column):
    for name, pair in items.items():
        path = root / name
        content = pair[column]
        if content is None:
            assert not path.exists()
        else:
            assert path.read_bytes() == content
    assert (root / "workspace.txt").read_text() == "user"


def test_differential_patch_and_base_hash(update):
    root, package, items = update
    (root / patch.ASAR).write_bytes(b"local edit")
    with pytest.raises(ValueError, match="本机文件已改动"):
        patch.apply(root, package, patch.sha(package), "0.1.4", "0.1.5")
    assert (root / patch.ASAR).read_bytes() == b"local edit"
    (root / patch.ASAR).write_bytes(items[patch.ASAR][0])
    patch.apply(root, package, patch.sha(package), "0.1.4", "0.1.5")
    assert_tree(root, items, 1)


def test_rollback_after_multiple_live_replacements(update, monkeypatch):
    root, package, items = update
    replace = Path.replace

    def fail_after_partial_change(source, target):
        if root / patch.JOURNAL / "stage" in source.parents and source.name == "new.py":
            raise PermissionError("simulated Windows write failure")
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", fail_after_partial_change)
    with pytest.raises(PermissionError):
        patch.apply(root, package, patch.sha(package), "0.1.4", "0.1.5")
    assert_tree(root, items, 0)


def test_startup_recovers_abandoned_transaction(update):
    root, _, items = update
    with patch.transaction(root) as work:
        entries = [(name, old is not None) for name, (old, _) in items.items()]
        for name, (old, _) in items.items():
            if old is not None:
                saved = work / "backup" / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_bytes(old)
        patch.atomic_json(work / "state.json", {"files": entries, "committed": False})
        (root / patch.ASAR).write_bytes(b"interrupted")
        added = root / "app/term_extractor_app/new.py"
        added.write_bytes(b"incomplete")
    patch.recover(root)
    assert_tree(root, items, 0)
    assert not (root / patch.JOURNAL / "state.json").exists()


def test_builder_reuses_overlapping_asar_entries(tmp_path):
    from scripts.build_assistant_patch import differential

    base = tmp_path / "base.asar"
    target = tmp_path / "target.asar"
    base.write_bytes(b"abcdefgh")
    target.write_bytes(b"new:abcdefgh")

    def members(path):
        offset = 0 if path == base else 4
        return {"a": (offset, 6), "alias": (offset, 6), "tail": (offset + 3, 5)}

    archive = tmp_path / "result.zip"
    with zipfile.ZipFile(archive, "w") as out:
        assert differential(out, "data/0", base, target, members) == [
            ("data", 0, 4), ("base", 0, 8),
        ]
    with zipfile.ZipFile(archive) as result:
        assert result.read("data/0") == b"new:"

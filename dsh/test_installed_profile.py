import hashlib
import json
import os
from pathlib import Path
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_windows
import launch


def test_reproducible_plugin_payload(tmp_path):
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "package.json").write_text('{"files":["index.js"]}')
    src = plugin / "index.js"
    src.write_bytes(b"example")
    package = launch.plugin_archive(tmp_path / "cache-1", plugin)
    os.utime(src, (1710000000, 1710000000))
    rebuilt = launch.plugin_archive(tmp_path / "cache-2", plugin)
    assert package.read_bytes() == rebuilt.read_bytes()
    seed = tmp_path / "seed"
    bundles = seed / "bundles"
    bundles.mkdir(parents=True)
    dest = bundles / "plugin.tgz"
    dest.write_bytes(package.read_bytes())
    first, second = tmp_path / "first.zip", tmp_path / "second.zip"
    build_windows.write_profile_seed(seed, first)
    os.utime(dest, (1710000000, 1710000000))
    build_windows.write_profile_seed(seed, second)
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as archive:
        assert archive.read("bundles/plugin.tgz") == package.read_bytes()


def test_legacy_upgrade_repair_and_rollback(tmp_path, monkeypatch):
    build_dir, profile = tmp_path / "dsh", tmp_path / "profile"
    build_dir.mkdir()
    profile.mkdir()
    monkeypatch.setattr(launch, "ROOT", build_dir)
    pkg = "node_modules/@yeehe/test"
    name = f"{pkg}/package.json"
    data = {name: b"{}", f"{pkg}/a.js": b"one", f"{pkg}/b.js": b"two"}
    def release(version, payload, year):
        seed = build_dir / "profile-seed.zip"
        with zipfile.ZipFile(seed, "w") as archive:
            for key, content in payload.items():
                archive.writestr(zipfile.ZipInfo(key, (year, 1, 1, 0, 0, 0)), content)
        metadata = {"digest": hashlib.sha256(seed.read_bytes()).hexdigest(),
                    "plugins": ["@yeehe/test"], "version": version}
        launch.write_json(build_dir / "package-build.json", metadata)
        return metadata

    release("0.1.4", data, 2024)
    launch.installed_profile(profile, tmp_path)
    changed = []
    replace = Path.replace
    fail = None
    def record(path, target):
        if target.is_relative_to(profile / "node_modules"):
            if target == fail:
                raise PermissionError("locked")
            changed.append(target.name)
        return replace(path, target)
    monkeypatch.setattr(Path, "replace", record)
    release("0.1.5", data, 2025)
    launch.installed_profile(profile, tmp_path)
    assert not changed
    marker = tmp_path / "installed-profile.json"
    build = release("0.1.6", data, 2025)
    launch.installed_profile(profile, tmp_path)
    assert not changed and json.loads(marker.read_text()) == build

    updated = {**data, f"{pkg}/a.js": b"new", f"{pkg}/b.js": b"too"}
    release("0.1.7", updated, 2025)
    fail = profile / pkg / "b.js"
    with pytest.raises(PermissionError, match="locked"):
        launch.installed_profile(profile, tmp_path)
    assert changed == ["a.js"] and not json.loads(marker.read_text())["digest"]
    fail = None
    release("0.1.6", data, 2025)
    launch.installed_profile(profile, tmp_path)
    assert changed == ["a.js", "a.js"]
    assert (profile / pkg / "a.js").read_bytes() == b"one"
    (profile / name).unlink()
    (profile / pkg / "b.js").write_bytes(b"bad")
    launch.installed_profile(profile, tmp_path)
    assert changed[-2:] == ["package.json", "b.js"]
    assert sorted(p.name for p in (profile / pkg).iterdir()) == ["a.js", "b.js", "package.json"]

def test_native_install_preserves_preset_and_build_preferences(tmp_path):
    import tarfile
    plugin = tmp_path / "workbench"
    plugin.mkdir()
    (plugin / "package.json").write_text('{"files":[]}')
    preset = tmp_path / "preset-context.patch.yml"
    preset.write_bytes(b"- id: preset-cordis")
    with tarfile.open(launch.plugin_archive(tmp_path, plugin, preset)) as tar:
        assert tar.extractfile("package/preset-context.patch.yml").read() == preset.read_bytes()
    launch.prepare_pnpm_settings(tmp_path)
    settings = tmp_path / "pnpm-workspace.yaml"
    assert "protobufjs@7.6.6: false" in settings.read_text()
    settings.write_text("allowBuilds: {}")
    launch.prepare_pnpm_settings(tmp_path)
    assert settings.read_text() == "allowBuilds: {}"

def test_all_native_presets_enable_adaptive_pressure():
    template = """- insert:
    name: '@deepseek-ai/dsh-agent-preset'
    config:
      name: {name}
      plugins:
        - id: compaction-basic
          name: '@deepseek-ai/dsh-compaction-basic'
"""
    presets = ('standard','ptc','minimal','cordis')
    rendered = launch.render_preset_limits([template.format(name=preset) for preset in presets])
    assert rendered.count('headroomTokens: 8192\n') == len(presets)
    assert rendered.count('maxTokens: 8192\n') == len(presets)
    for config in rendered.split("name: '@deepseek-ai/dsh-compaction-basic'")[1:]:
        lines = [line.strip() for line in config.splitlines()]
        assert 'auto: true' in lines and 'thresholdRatio: 0.70' in lines
        assert lines.count('maxTokens: 65536') == 2

"""Immutable GitHub assets and an atomic, independently selectable update feed."""
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path.home() / ".local/share/yeehe-releases"
REPO = "willwong0908/yeehe-toolkit-suite"
ORIGIN = "https://biz.iyeely.com:28480/model-relay/downloads/"
VERSION = r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
PATCH = re.compile(rf"YeeheAssistant-({VERSION})-to-({VERSION})\.zip")


def key(version):
    return tuple(map(int, version.removeprefix("v").split(".")))


def read():
    path = ROOT / "index.json"
    return json.loads(path.read_bytes()) if path.exists() else {"versions": {}, "current": None}


def save(state):
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False, mode="w") as out:
        json.dump(state, out)
    os.replace(out.name, ROOT / "index.json")


def store(client, asset, version):
    name = asset["name"]
    url = f"https://github.com/{REPO}/releases/download/assistant-v{version}/{name}"
    digest = asset["digest"].removeprefix("sha256:")
    if not re.fullmatch("[a-f0-9]{64}", digest) or not 0 < asset["size"] <= 1024**3:
        raise ValueError("Invalid asset metadata")
    target = ROOT / name
    if target.exists():
        with target.open("rb") as src:
            if target.stat().st_size != asset["size"] or hashlib.file_digest(src, "sha256").hexdigest() != digest:
                raise ValueError("Existing release differs")
    else:
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as out:
            tmp = Path(out.name)
            try:
                sha = hashlib.sha256()
                with client.stream("GET", url) as response:
                    response.raise_for_status()
                    for block in response.iter_bytes():
                        if out.tell() + len(block) > asset["size"]:
                            raise ValueError("Oversize asset")
                        out.write(block)
                        sha.update(block)
                if out.tell() != asset["size"] or sha.hexdigest() != digest:
                    raise ValueError("Asset checksum mismatch")
            except BaseException:
                out.close()
                tmp.unlink(missing_ok=True)
                raise
        tmp.replace(target)
    return dict(asset_name=name, sha256=digest, size_bytes=asset["size"],
                download_url=ORIGIN + name, fallback_download_url=url)


def reachable_versions(installer_version, patches):
    reachable = {installer_version}
    for patch in sorted(patches, key=lambda p: key(p["to_version"])):
        if patch["from_version"] in reachable:
            reachable.add(patch["to_version"])
    return reachable


def build(client, previous, release, version):
    manifest = dict(previous)
    patches = list(previous.get("patches", []))
    installer = False
    direct = []
    for asset in release["assets"]:
        name = asset["name"]
        if name == f"YeeheAssistant-{version}-x64.exe":
            manifest.update(store(client, asset, version))
            manifest["installer_version"] = "v" + version
            installer = True
        elif match := PATCH.fullmatch(name):
            source, target = match.groups()
            if target != version or key(source) >= key(target):
                raise ValueError("Invalid patch direction")
            direct.append(dict(store(client, asset, version), format="yeehe-patch-v1",
                               from_version="v"+source, to_version="v"+target))
    if not installer and not any(p["from_version"] == previous["latest_version"] for p in direct):
        raise ValueError("Missing incremental path")
    manifest.pop("patch", None)
    if direct:
        manifest["patch"] = max(direct, key=lambda p: key(p["from_version"]))
    manifest.update(latest_version="v"+version, release_notes=release.get("body") or "",
                    published_at=release["published_at"], patches=(direct + patches)[:32])
    if manifest["latest_version"] not in reachable_versions(manifest["installer_version"], manifest["patches"]):
        raise ValueError("Publish a new installer before retiring the base patch")
    return manifest


def bootstrap(client, manifest):
    for item in [manifest, *manifest["patches"]]:
        version = item.get("to_version", manifest["installer_version"]).lstrip("v")
        name = item["asset_name"]
        if not re.fullmatch(VERSION, version) or not (PATCH.fullmatch(name) or name == f"YeeheAssistant-{version}-x64.exe"):
            raise ValueError("Invalid bootstrap file")
        item.update(store(client, dict(name=name, size=item["size_bytes"], digest=item["sha256"]), version))
    manifest["patch"] = manifest["patches"][0]
    version = manifest["latest_version"].lstrip("v")
    return dict(versions={version: manifest}, current=version, checked=int(time.time()))


def sync(seed=None, select=None):
    import fcntl
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (ROOT / ".lock").open("a") as lock, httpx.Client(follow_redirects=True, timeout=60) as client:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = read()
        versions = state["versions"]
        if select:
            if select not in versions:
                raise ValueError("Unknown version")
            state.update(current=select, paused=select != max(versions, key=key))
        elif seed and not versions:
            state = bootstrap(client, seed)
        else:
            if not versions:
                raise ValueError("No validated installer baseline")
            try:
                data = client.get(f"https://api.github.com/repos/{REPO}/releases?per_page=100").raise_for_status().json()
                available = {r["tag_name"][11:]: r for r in data if not r["draft"] and not r["prerelease"]
                             and re.fullmatch("assistant-v"+VERSION, r["tag_name"])}
                latest = max(versions, key=key)
                baseline = versions[latest]
                # Recover the history covered by the imported, verified installer.
                base = baseline["installer_version"].lstrip("v")
                for version in sorted(available, key=key):
                    if key(base) <= key(version) < key(latest) and version not in versions:
                        history = dict(baseline, latest_version="v"+version,
                                       release_notes=available[version].get("body") or "",
                                       published_at=available[version]["published_at"])
                        history["patches"] = [p for p in baseline["patches"] if key(p["to_version"]) <= key(version)]
                        reachable = reachable_versions(history["installer_version"], history["patches"])
                        if history["latest_version"] not in reachable:
                            continue
                        history.pop("patch", None)
                        incoming = [p for p in history["patches"] if p["to_version"] == history["latest_version"]
                                    and p["from_version"] in reachable]
                        if incoming:
                            history["patch"] = max(incoming, key=lambda p: key(p["from_version"]))
                        versions[version] = history
                for version in sorted(available, key=key):
                    if key(version) > key(latest) and available[version]["published_at"] > baseline["published_at"]:
                        versions[version] = build(client, versions[latest], available[version], version)
                        latest = version
                        if not state.get("paused"):
                            state["current"] = latest
                state["versions"] = dict(sorted(versions.items(), key=lambda item: key(item[0])))
                state.pop("error", None)
            except Exception as error:
                state["error"] = type(error).__name__
                save(state)
                raise
            state["checked"] = int(time.time())
        save(state)


if __name__ == "__main__":
    import sys
    sync(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig")) if len(sys.argv) > 1 else None)

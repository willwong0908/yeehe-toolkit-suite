"""Verify and announce a Windows assistant installer on its dedicated update feed."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib import request
from urllib.parse import quote, unquote, urlsplit, urlunsplit

if __package__:
    from .atomgit_release_mirror import mirror_asset, mirror_installer
    from .sync_latest_release_to_worker import DEFAULT_REPO, DEFAULT_TOKEN_ENV, DEFAULT_WORKER_URL
else:
    from atomgit_release_mirror import mirror_asset, mirror_installer
    from sync_latest_release_to_worker import DEFAULT_REPO, DEFAULT_TOKEN_ENV, DEFAULT_WORKER_URL


TAG = re.compile(r"assistant-v((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*))")
BLOCK_SIZE = 1024 * 1024
USER_AGENT = "Yeehe-Assistant-Release"


def check_https(url: str) -> str:
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None or
            parts.password is not None or parts.fragment or "\\" in url or
            any(ord(char) < 32 or ord(char) == 127 for char in url)):
        raise ValueError("Expected an HTTPS URL without embedded credentials or a fragment.")
    if any(unquote(part) in {".", ".."} for part in parts.path.split("/")):
        raise ValueError("Expected a canonical download URL without dot segments.")
    host = parts.hostname.encode("idna").decode("ascii").lower()
    if ":" in host:
        host = f"[{host}]"
    if parts.port is not None and parts.port != 443:
        host += f":{parts.port}"
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
    return urlunsplit(("https", host, path, query, ""))


class DownloadRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, check_https(newurl))


class NoAdminRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("The Worker administration endpoint redirected. Check --worker-url.")


def verify_download(url: str, size: int, sha256: str, output=None) -> None:
    download = request.Request(check_https(url), headers={
        "User-Agent": USER_AGENT, "Accept-Encoding": "identity",
    })
    digest = hashlib.sha256()
    received = 0
    with request.build_opener(DownloadRedirect).open(download, timeout=90) as stream:
        if stream.status != 200:
            raise ValueError(f"Expected a complete installer, received HTTP {stream.status}.")
        while data := stream.read(BLOCK_SIZE):
            received += len(data)
            if received > size:
                raise ValueError("Download exceeds the local installer's size.")
            digest.update(data)
            if output is not None:
                output.write(data)
    if received != size or digest.hexdigest() != sha256:
        raise ValueError("Public download differs from the local installer (size or SHA-256).")


def github_release(repo: str, tag: str) -> dict:
    version = TAG.fullmatch(tag)
    if not version or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII):
        raise ValueError("Use an OWNER/REPO and an explicit assistant-vX.Y.Z release tag.")
    proc = subprocess.run([
        "gh", "release", "view", tag, "--repo", repo, "--json",
        "tagName,isDraft,isPrerelease,publishedAt,body,assets",
    ], check=True, capture_output=True, encoding="utf-8")
    release = json.loads(proc.stdout)
    if release["tagName"] != tag or release["isDraft"] or release["isPrerelease"] or not release["publishedAt"]:
        raise ValueError("Only a published stable assistant release may be announced.")
    return release


def verified_github_manifest(repo: str, tag: str, installer: Path, asset_name: str) -> dict:
    release = github_release(repo, tag)
    if not re.fullmatch(r'[^/\\\x00-\x1f:<>|"?*]+\.exe', asset_name, re.I):
        raise ValueError("Expected the exact Windows installer asset name.")
    with installer.open("rb") as source:
        if source.read(2) != b"MZ":
            raise ValueError("The local file has no Windows executable header.")
        source.seek(0)
        size = os.fstat(source.fileno()).st_size
        sha256 = hashlib.file_digest(source, "sha256").hexdigest()
    assets = [asset for asset in release["assets"] if asset["name"] == asset_name]
    if len(assets) != 1 or assets[0]["size"] != size:
        raise ValueError("GitHub must contain the named installer with the matching size.")
    expected = assets[0].get("digest")
    if expected and expected.lower() != "sha256:" + sha256:
        raise ValueError("GitHub asset digest differs from the local installer.")
    # Use the public release URL so this also rejects private or sign-in-only downloads.
    github_url = f"https://github.com/{repo}/releases/download/{tag}/{quote(asset_name, safe='')}"
    verify_download(github_url, size, sha256)
    return {
        "product": "yeehe-assistant", "platform": "win32-x64", "latest_version": tag.removeprefix("assistant-"),
        "asset_name": asset_name, "size_bytes": size, "sha256": sha256,
        "release_notes": release["body"] or "", "published_at": release["publishedAt"],
        "download_url": github_url, "fallback_download_url": github_url,
    }


def add_verified_mirror(manifest: dict, mirror_url: str) -> dict:
    mirror_url = check_https(mirror_url)
    if urlsplit(mirror_url).query:
        raise ValueError("Use a permanent mirror URL without a query string or temporary access token.")
    size = manifest["size_bytes"]
    sha256 = manifest["sha256"]
    verify_download(mirror_url, size, sha256)
    return {**manifest, "download_url": mirror_url,
            "mirror_verification": {"url": mirror_url, "size_bytes": size, "sha256": sha256}}


def verified_patch(manifest: dict, repo: str, tag: str, patch: Path, mirror_url: str | None = None) -> dict:
    if not re.fullmatch(r"[\w.-]+\.zip", patch.name, re.ASCII | re.I):
        raise ValueError("Use a release patch ZIP with a versioned filename.")
    with zipfile.ZipFile(patch) as archive:
        info = archive.getinfo("patch.json")
        if info.file_size > 8 * BLOCK_SIZE:
            raise ValueError("Patch metadata is oversized.")
        metadata = json.loads(archive.read(info))
    source, target = metadata.get("from"), metadata.get("to")
    if (metadata.get("format") != "yeehe-patch-v1" or
            not isinstance(source, str) or not TAG.fullmatch("assistant-v" + source) or
            not isinstance(target, str) or tag != "assistant-v" + target or
            tuple(map(int, source.split("."))) >= tuple(map(int, target.split(".")))):
        raise ValueError("Patch versions do not match the release tag.")
    url = f"https://github.com/{repo}/releases/download/{tag}/{quote(patch.name, safe='')}"
    with patch.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if not 0 < size < manifest["size_bytes"]:
            raise ValueError("The patch must be smaller than the full installer.")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    verify_download(url, size, digest)
    value = {"format": metadata["format"], "from_version": "v" + source, "asset_name": patch.name,
             "size_bytes": size, "sha256": digest, "download_url": url, "fallback_download_url": url}
    return add_verified_mirror(value, mirror_url) if mirror_url else value


def publish(worker_url: str, token: str, manifest: dict) -> None:
    endpoint = check_https(worker_url.rstrip("/") + "/admin/assistant-update")
    data = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    post = request.Request(endpoint, data=data, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8",
        "User-Agent": USER_AGENT,
    })
    with request.build_opener(NoAdminRedirect).open(post, timeout=30) as stream:
        if json.load(stream).get("ok") is not True:
            raise RuntimeError("The Worker did not acknowledge the new release.")
    read_back = request.Request(worker_url.rstrip("/") + "/assistant-update?patch_only=1",
                                headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with request.build_opener(DownloadRedirect).open(read_back, timeout=30) as stream:
        public = json.load(stream)
    for key, expected in manifest.items():
        if key == "patch":
            expected = {k: v for k, v in expected.items() if k != "mirror_verification"}
        if key == "patches":
            expected = [{k: v for k, v in p.items() if k != "mirror_verification"} for p in expected]
            # The service also retains verified entries from older releases.
            if any(p not in public.get("patches", []) for p in expected):
                raise RuntimeError("Published manifest does not contain every submitted patch.")
            continue
        if key not in {"published_at", "mirror_verification"} and public.get(key) != expected:
            raise RuntimeError(f"Published manifest differs at {key}. Check the public feed.")


def public_release(worker_url):
    url = check_https(worker_url.rstrip("/") + "/assistant-update?patch_only=1")
    req = request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with request.build_opener(DownloadRedirect).open(req, timeout=30) as response:
        return None if response.status == 204 else json.load(response)


def previous_version_patch(previous, manifest, installer, repo, tag, dry_run):
    """Prepare one delta against the actual public release; reuse immutable assets on retries."""
    if not previous:
        return None
    source = str(previous["latest_version"])
    target = manifest["latest_version"]
    if not TAG.fullmatch("assistant-" + source) or not TAG.fullmatch("assistant-" + target):
        raise ValueError("Invalid public release version.")
    if source == target:
        if previous["sha256"] != manifest["sha256"]:
            raise ValueError("Changed installer bytes require a new version.")
        return None
    if tuple(map(int, source[1:].split("."))) > tuple(map(int, target[1:].split("."))):
        raise ValueError("The public release is newer than the target.")
    name = f"YeeheAssistant-{source[1:]}-to-{target[1:]}.zip"
    patch = installer.with_name(name)
    assets = json.loads(subprocess.check_output(
        ["gh", "release", "view", tag, "--repo", repo, "--json", "assets"], encoding="utf-8"))["assets"]
    existing = next((a for a in assets if a["name"] == name), None)
    if existing:
        digest = (existing.get("digest") or "").removeprefix("sha256:")
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("GitHub did not return a SHA-256 for the existing patch.")
        if patch.is_file() and file_matches(patch, existing["size"], digest):
            return patch
        url = f"https://github.com/{repo}/releases/download/{tag}/{name}"
        with tempfile.TemporaryDirectory(dir=patch.parent) as tmp:
            pending = Path(tmp) / name
            with pending.open("wb") as stream:
                verify_download(url, existing["size"], digest, stream)
            pending.replace(patch)
        return patch
    if dry_run:
        raise ValueError("The adjacent-version patch has not yet been uploaded to GitHub.")
    if __package__:
        from .build_assistant_patch import FullInstallerRequired, build_from_installers
    else:
        from build_assistant_patch import FullInstallerRequired, build_from_installers
    with tempfile.TemporaryDirectory(prefix="yeehe-base-") as tmp:
        # Derive the local name from a validated version, never from a server-provided path.
        base = installer.with_name(f"YeeheAssistant-{source[1:]}-x64.exe")
        if previous.get("installer_version", source) != source:
            if not base.is_file():
                print("采用整包升级：缺少上一版本本地安装包，无法生成相邻补丁。", file=sys.stderr)
                return None
        elif not file_matches(base, previous["size_bytes"], previous["sha256"]):
            base = Path(tmp) / "base.exe"
            urls = list(dict.fromkeys((previous["download_url"], previous["fallback_download_url"])))
            for index, url in enumerate(urls):
                try:
                    with base.open("wb") as stream:
                        verify_download(url, previous["size_bytes"], previous["sha256"], stream)
                    break
                except (ValueError, OSError):
                    if index == len(urls) - 1:
                        raise
        try:
            build_from_installers(base, installer, patch)
        except FullInstallerRequired as exc:
            print(f"采用整包升级：{exc}", file=sys.stderr)
            return None
    with zipfile.ZipFile(patch) as archive:
        identity = json.loads(archive.read("patch.json"))
    if (identity.get("format"), identity.get("from"), identity.get("to")) != ("yeehe-patch-v1", source[1:], target[1:]):
        raise ValueError("The installer-embedded versions do not match the public base and release tag.")
    subprocess.run(["gh", "release", "upload", tag, str(patch), "--repo", repo], check=True)
    return patch


def file_matches(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def patch_only_manifest(args, previous, atomgit_token):
    if not previous or previous.get("patch_only_supported") is not True:
        raise ValueError("Publish a complete installer that supports patch-only updates first.")
    release = github_release(args.repo, args.tag)
    latest = args.tag.removeprefix("assistant-")
    patch = verified_patch(previous, args.repo, args.tag, args.patch, args.patch_mirror_url)
    expected = previous["latest_version"]
    if latest == expected and previous.get("patch"):
        expected = previous["patch"]["from_version"]
    if patch["from_version"] != expected:
        raise ValueError("Build the patch from the current public version.")
    if args.atomgit_repo:
        url = mirror_asset(args.atomgit_repo, args.tag, args.patch, release["body"] or "", atomgit_token)
        patch = add_verified_mirror(patch, url)
    return {
        "product": "yeehe-assistant", "platform": "win32-x64", "latest_version": latest,
        "installer_version": previous.get("installer_version", previous["latest_version"]),
        "release_notes": release["body"] or "", "published_at": release["publishedAt"], "patch": patch,
    }


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--tag", required=True, help="Exact release tag, for example assistant-v3.0.0.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--installer", type=Path)
    mode.add_argument("--patch-only", action="store_true", help="Publish the patch and keep the existing complete installer.")
    parser.add_argument("--asset-name", help="GitHub asset name if different from the local filename.")
    mirror = parser.add_mutually_exclusive_group()
    mirror.add_argument("--mirror-url", help="Existing permanent, anonymously downloadable HTTPS mirror URL.")
    mirror.add_argument("--atomgit-repo", help="Upload the installer to the release in this AtomGit OWNER/REPO.")
    parser.add_argument("--worker-url", default=DEFAULT_WORKER_URL)
    parser.add_argument("--patch", type=Path, help="Optional verified differential ZIP on the same release.")
    parser.add_argument("--full-only", action="store_true", help="Publish a full-only transition, e.g. for a runtime change.")
    parser.add_argument("--enable-patch-only", action="store_true",
                        help="Mark a full installer as supporting patch-only updates.")
    parser.add_argument("--additional-patch", type=Path, action="append", default=[],
                        help="Additional verified patch to this release. Repeat for multiple source versions.")
    parser.add_argument("--patch-mirror-url", help="Existing permanently downloadable patch mirror.")
    parser.add_argument("--dry-run", action="store_true", help="Read and verify existing downloads, then print the manifest.")
    args = parser.parse_args(argv)
    if args.patch_only and (not args.patch or args.full_only or args.additional_patch or
                            args.asset_name or args.mirror_url or args.enable_patch_only):
        parser.error("--patch-only requires --patch and publishes no installer.")
    if args.dry_run and args.atomgit_repo:
        parser.error("--dry-run accepts --mirror-url for an existing mirror. --atomgit-repo uploads an asset.")
    if args.patch_mirror_url and (not args.patch or args.atomgit_repo):
        parser.error("--patch-mirror-url requires --patch and cannot be combined with --atomgit-repo.")
    if args.additional_patch and not args.atomgit_repo:
        parser.error("--additional-patch requires --atomgit-repo for verified domestic uploads.")
    if args.full_only and (args.patch or args.additional_patch or args.patch_mirror_url):
        parser.error("--full-only cannot be combined with patches.")
    token = os.environ.get(DEFAULT_TOKEN_ENV, "").strip()
    if not args.dry_run and not token:
        raise ValueError(f"Set {DEFAULT_TOKEN_ENV} to publish.")
    atomgit_token = os.environ.get("ATOMGIT_TOKEN", "").strip()
    if args.atomgit_repo and not atomgit_token:
        raise ValueError("Set ATOMGIT_TOKEN to upload a release asset.")
    previous = public_release(args.worker_url)
    if args.patch_only:
        manifest = patch_only_manifest(args, previous, atomgit_token)
        if not args.dry_run:
            publish(args.worker_url, token, manifest)
        print(json.dumps(manifest, indent=2, ensure_ascii=False))
        return
    manifest = verified_github_manifest(args.repo, args.tag, args.installer, args.asset_name or args.installer.name)
    if args.enable_patch_only or (previous and previous.get("patch_only_supported")):
        manifest["patch_only_supported"] = True
    if args.patch is None and not args.full_only:
        args.patch = previous_version_patch(previous, manifest, args.installer, args.repo, args.tag, args.dry_run)
    mirror_url = args.mirror_url
    if args.atomgit_repo:
        mirror_url = mirror_installer(args.atomgit_repo, args.tag, args.installer, manifest["release_notes"], atomgit_token)
    if mirror_url:
        manifest = add_verified_mirror(manifest, mirror_url)
    if args.patch:
        patch_mirror = args.patch_mirror_url
        if args.atomgit_repo:
            patch_mirror = mirror_asset(args.atomgit_repo, args.tag, args.patch, manifest["release_notes"], atomgit_token)
        manifest["patch"] = verified_patch(manifest, args.repo, args.tag, args.patch, patch_mirror)
    if previous and previous["latest_version"] == manifest["latest_version"] and not args.patch and previous.get("patch"):
        prior = previous["patch"]
        verify_download(prior["fallback_download_url"], prior["size_bytes"], prior["sha256"])
        manifest["patch"] = add_verified_mirror(prior, prior["download_url"])
    if args.additional_patch:
        manifest["patches"] = []
        for additional in args.additional_patch:
            patch_mirror = mirror_asset(args.atomgit_repo, args.tag, additional, manifest["release_notes"], atomgit_token)
            value = verified_patch(manifest, args.repo, args.tag, additional, patch_mirror)
            manifest["patches"].append({**value, "to_version": "v" + TAG.fullmatch(args.tag)[1]})
    if not args.dry_run:
        publish(args.worker_url, token, manifest)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, RuntimeError, OSError, KeyError, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1)

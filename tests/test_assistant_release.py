import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import sync_assistant_release as release
from scripts import sync_latest_release_to_worker as legacy


class AssistantReleaseTests(unittest.TestCase):
    payload = b"MZ" + b"example" * 300000
    tag = "assistant-v3.0.0"
    asset = "assistant-x64.exe"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.installer = Path(tmp.name) / self.asset
        self.installer.write_bytes(self.payload)
        self.sha = hashlib.sha256(self.payload).hexdigest()
        self.metadata = {
            "tagName": self.tag, "body": "更新", "publishedAt": "2026-12-01T18:00:00Z",
            "isDraft": False, "isPrerelease": False,
            "assets": [{"size": len(self.payload), "digest": "sha256:" + self.sha, "name": self.asset}],
        }

    def open_downloads(self, payloads):
        def open_(req, timeout):
            stream = io.BytesIO(next(payloads))
            stream.status = 200
            return stream
        return patch.object(release.request, "build_opener", return_value=SimpleNamespace(open=open_))

    def build_manifest(self):
        results = SimpleNamespace(stdout=json.dumps(self.metadata))
        with patch.object(release.subprocess, "run", return_value=results):
            return release.verified_github_manifest("org/repo", self.tag, self.installer, self.asset)

    def test_verified_mirror_and_github_are_identical(self):
        with self.open_downloads(iter([self.payload, self.payload])):
            original = self.build_manifest()
            self.assertEqual(original["download_url"], original["fallback_download_url"])
            update = release.add_verified_mirror(original, "https://example.com/installer.exe")
        self.assertEqual(update["sha256"], self.sha)
        self.assertEqual(update["size_bytes"], len(self.payload))
        self.assertEqual(update["latest_version"], "v3.0.0")
        self.assertEqual(update["mirror_verification"]["sha256"], self.sha)
        self.assertEqual(update["fallback_download_url"], original["download_url"])

    def test_bad_downloads_never_reach_publisher(self):
        with self.open_downloads(iter([self.payload])):
            original = self.build_manifest()
        for invalid in (self.payload[:-1], self.payload + b"x", b"X" + self.payload[1:], b"<html>Login</html>"):
            with self.subTest(invalid=len(invalid)), self.open_downloads(iter([invalid])), self.assertRaises(ValueError):
                release.add_verified_mirror(original, "https://mirror.example/asset.exe")
        with self.open_downloads(iter([b"<html>Login</html>"])), self.assertRaises(ValueError):
            self.build_manifest()

    def test_unicode_and_temporary_mirror_urls(self):
        with self.open_downloads(iter([self.payload, self.payload])):
            original = self.build_manifest()
            mirrored = release.add_verified_mirror(original, "https://EXAMPLE.com:443/译禾 小助手.exe")
        expected = "https://example.com/%E8%AF%91%E7%A6%BE%20%E5%B0%8F%E5%8A%A9%E6%89%8B.exe"
        self.assertEqual(mirrored["download_url"], expected)
        self.assertEqual(mirrored["mirror_verification"]["url"], expected)
        self.assertEqual(release.check_https(expected), expected)
        for url in ("https://example.com/app.exe?signature=private", "https://u:p@example.com/app.exe"):
            with self.assertRaises(ValueError), patch.object(release.request, "build_opener") as network:
                release.add_verified_mirror(original, url)
            network.assert_not_called()

    def test_release_tags_channels_and_dry_run(self):
        with self.assertRaises(RuntimeError):
            legacy.build_payload(self.metadata)
        self.metadata["isDraft"] = True
        with self.assertRaises(ValueError):
            self.build_manifest()
        with self.assertRaises(ValueError):
            release.verified_github_manifest("org/repo", "v2.3.3", self.installer, self.asset)
        with patch.object(release, "publish") as publish, self.assertRaises(SystemExit):
            release.main(["--tag", self.tag, "--installer", str(self.installer),
                          "--dry-run", "--atomgit-repo", "org/repo"])
        publish.assert_not_called()

    def test_worker_publish_and_anonymous_readback_use_product_user_agent(self):
        calls = []

        def open_(req, timeout):
            calls.append(req)
            return io.BytesIO(b'{"ok":true}' if req.get_method() == "POST" else b'{"latest_version":"v3.0.0"}')

        with patch.object(release.request, "build_opener", return_value=SimpleNamespace(open=open_)):
            release.publish("https://worker.example", "test", {"latest_version": "v3.0.0"})
        self.assertEqual([c.get_header("User-agent") for c in calls], [release.USER_AGENT] * 2)
        self.assertIsNone(calls[1].get_header("Authorization"))

    def test_normal_publish_builds_only_from_the_public_base_and_retries_immutably(self):
        target = {"latest_version": "v3.0.0", "sha256": self.sha}
        old = {"latest_version": "v2.9.7", "sha256": self.sha, "size_bytes": len(self.payload)}
        base = self.installer.with_name("YeeheAssistant-2.9.7-x64.exe")
        base.write_bytes(self.payload)
        expected = self.installer.with_name("YeeheAssistant-2.9.7-to-3.0.0.zip")
        def build_zip(_, __, output):
            with zipfile.ZipFile(output, "w") as archive:
                archive.writestr("patch.json", json.dumps({"format":"yeehe-patch-v1", "from":"2.9.7", "to":"3.0.0"}))

        args = (old, target, self.installer, "org/repo", self.tag, False)
        with patch.object(release.subprocess, "check_output", return_value='{"assets":[]}'), \
                patch("scripts.build_assistant_patch.build_from_installers", side_effect=build_zip) as build, \
                patch.object(release.subprocess, "run") as upload:
            self.assertEqual(release.previous_version_patch(*args), expected)
            build.assert_called_once_with(base, self.installer, expected)
            upload.assert_called_once()
        expected.write_bytes(b"existing")
        asset = {"name": expected.name, "size": 8, "digest": "sha256:" + hashlib.sha256(b"existing").hexdigest()}
        with patch.object(release.subprocess, "check_output", return_value=json.dumps({"assets":[asset]})), \
                patch.object(release.subprocess, "run") as upload:
            self.assertEqual(release.previous_version_patch(*args), expected)
            upload.assert_not_called()

    def test_patch_downloads_are_verified_and_bound_to_release(self):
        delta = self.installer.with_name("assistant-2.9.0-to-3.0.0.zip")
        with zipfile.ZipFile(delta, "w") as archive:
            archive.writestr("patch.json", json.dumps(
                {"format": "yeehe-patch-v1", "from": "2.9.0", "to": "3.0.0"}))
        content = delta.read_bytes()
        manifest = {"size_bytes": len(self.payload)}
        mirror = "https://atomgit.com/example/release/patch.zip"
        with self.open_downloads(iter([content, content])):
            patch = release.verified_patch(manifest, "org/repo", self.tag, delta, mirror)
        self.assertEqual(patch["from_version"], "v2.9.0")
        self.assertEqual(patch["download_url"], mirror)
        self.assertEqual(patch["mirror_verification"]["sha256"], hashlib.sha256(content).hexdigest())
        with self.assertRaises(ValueError):
            release.verified_patch(manifest, "org/repo", "assistant-v3.0.1", delta)

    def test_patch_only_release_uploads_and_verifies_only_the_delta(self):
        delta = self.installer.with_name("YeeheAssistant-2.9.0-to-3.0.0.zip")
        with zipfile.ZipFile(delta, "w") as archive:
            archive.writestr("patch.json", json.dumps(
                {"format": "yeehe-patch-v1", "from": "2.9.0", "to": "3.0.0"}))
        content = delta.read_bytes()
        previous = {"latest_version": "v2.9.0", "installer_version": "v2.8.0",
                    "size_bytes": len(self.payload), "patch_only_supported": True}
        mirror = "https://example.com/" + delta.name
        with self.open_downloads(iter([content, content])), \
                patch.object(release, "public_release", return_value=previous), \
                patch.object(release, "github_release", return_value=self.metadata), \
                patch.object(release, "mirror_installer") as full, \
                patch.object(release, "mirror_asset", return_value=mirror) as upload, \
                patch.object(release, "publish") as publish, \
                patch.dict(release.os.environ, {release.DEFAULT_TOKEN_ENV: "test", "ATOMGIT_TOKEN": "test"}):
            release.main(["--repo", "org/repo", "--tag", self.tag, "--patch-only",
                          "--patch", str(delta), "--atomgit-repo", "org/mirror"])
        full.assert_not_called()
        upload.assert_called_once()
        manifest = publish.call_args.args[2]
        self.assertEqual(manifest["installer_version"], "v2.8.0")
        self.assertEqual(manifest["latest_version"], "v3.0.0")
        self.assertEqual(manifest["patch"]["from_version"], "v2.9.0")
        self.assertEqual(manifest["patch"]["download_url"], mirror)
        self.assertNotIn("asset_name", manifest)


if __name__ == "__main__":
    unittest.main()

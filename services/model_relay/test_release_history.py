"""Offline regression tests for restoring selectable release history."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import releases


def manifest_asset(name, body):
    return dict(asset_name=name, size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest())


def delta(source, target, body):
    return dict(
        manifest_asset(f"YeeheAssistant-{source}-to-{target}.zip", body),
        from_version="v" + source, to_version="v" + target, format="yeehe-patch-v1",
    )


class ReleaseHistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(releases, "ROOT", self.root))
        self.client = self.enterContext(patch.object(releases.httpx, "Client")).return_value.__enter__.return_value
        self.client.get.return_value.raise_for_status.return_value.json.return_value = [
            dict(tag_name="assistant-v" + version, draft=False, prerelease=False,
                 body="Notes " + version, published_at="2026-12-11T00:00:00Z", assets=[])
            for version in ("0.1.20", "0.1.21", "0.1.22", "0.1.23")
        ]

    def seed(self, latest, edges):
        body = b"verified fixture installer"
        installer = manifest_asset("YeeheAssistant-0.1.20-x64.exe", body)
        parts = [delta(source, target, data) for source, target, data in edges]
        for asset, data in [(installer, body), *zip(parts, [edge[2] for edge in edges])]:
            (self.root / asset["asset_name"]).write_bytes(data)
        self.client.stream.side_effect = AssertionError("fixture assets should already be on disk")
        releases.sync(seed=dict(installer, installer_version="v0.1.20", latest_version="v" + latest,
                                published_at="2026-12-12T00:00:00Z", patches=parts))

    def test_installer_baseline_can_be_selected_without_an_incoming_patch(self):
        self.seed("0.1.21", [("0.1.20", "0.1.21", b"delta")])
        releases.sync()
        state = releases.read()
        base = state["versions"]["0.1.20"]
        self.assertEqual(base["asset_name"], "YeeheAssistant-0.1.20-x64.exe")
        self.assertEqual(base["patches"], [])
        self.assertNotIn("patch", base)
        releases.sync(select="0.1.20")
        releases.sync()
        self.assertEqual(releases.read()["current"], "0.1.20")
        self.assertTrue(releases.read()["paused"])
        releases.sync(select="0.1.21")
        self.assertEqual(releases.read()["current"], "0.1.21")
        self.assertFalse(releases.read()["paused"])

    def test_history_can_find_exact_incoming_patch_in_an_unsorted_list(self):
        self.seed("0.1.23", [("0.1.20", "0.1.23", b"latest"),
                             ("0.1.20", "0.1.21", b"older"),
                             ("0.1.20", "0.1.22", b"middle")])
        releases.sync()
        history = releases.read()["versions"]["0.1.22"]
        self.assertEqual(history["patch"]["to_version"], "v0.1.22")
        self.assertEqual(history["release_notes"], "Notes 0.1.22")

    def test_unreachable_historical_destination_is_not_selectable(self):
        self.seed("0.1.23", [("0.1.21", "0.1.22", b"disconnected"),
                             ("0.1.20", "0.1.23", b"latest")])
        releases.sync()
        self.assertNotIn("0.1.22", releases.read()["versions"])
        with self.assertRaisesRegex(ValueError, "Unknown version"):
            releases.sync(select="0.1.22")
        self.assertEqual(releases.read()["current"], "0.1.23")

from __future__ import annotations

import hashlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import mirror_cnb as mirror
from release_lib import TARGET, ReleaseError

TAG = "riscv-v0.179.0-r1"
REPO = "example/codex-riscv64"
API = f"{mirror.CNB}{REPO}/-/releases"
NAMES = [
    "install.sh",
    "release.json",
    "SHA256SUMS",
    f"codex-package-{TARGET}.tar.gz",
    "LICENSE",
]
ASSETS = [
    {"name": name, "size": 1, "digest": "sha256:" + hashlib.sha256(b"x").hexdigest()}
    for name in NAMES
]
RELEASE = {
    "tag_name": TAG,
    "name": TAG,
    "draft": False,
    "prerelease": False,
    "body": "版本说明",
    "assets": ASSETS,
}
TARGET_RELEASE = {"id": "1", "tag_name": TAG, "assets": ASSETS}


class MirrorTests(unittest.TestCase):
    def setUp(self):
        self.github = self.enterContext(patch.object(mirror, "github_json"))
        self.github.return_value = RELEASE
        self.api = self.enterContext(patch.object(mirror, "cnb"))
        self.urlopen = self.enterContext(patch("urllib.request.urlopen"))
        self.urlopen.side_effect = lambda *args, **kwargs: io.BytesIO(b"x")

    def test_upload_missing_and_verify_all_before_latest(self):
        self.api.side_effect = [
            {**TARGET_RELEASE, "assets": ASSETS[:-1]},
            {"upload_url": "https://storage.example/item", "verify_url": "/verify"},
            {},
            {},
            {},
            TARGET_RELEASE,
        ]
        mirror.mirror(REPO, "latest")
        calls = self.api.call_args_list
        self.assertEqual(calls[1].kwargs["asset_name"], "LICENSE")
        self.assertFalse(calls[1].kwargs["overwrite"])
        self.assertEqual(calls[2].args, (mirror.CNB + "verify", "POST"))
        self.assertEqual(calls[4].kwargs, {"make_latest": "true"})
        downloads = [c.args[0] for c in self.urlopen.call_args_list]
        public = [url for url in downloads if isinstance(url, str) and "cnb.cool" in url]
        self.assertEqual(len(public), len(NAMES))
        put = next(req for req in downloads if not isinstance(req, str))
        self.assertEqual(put.method, "PUT")
        self.assertFalse(put.has_header("Authorization"))

    def test_existing_history_is_verified_without_writes(self):
        self.github.side_effect = [RELEASE, {"tag_name": "riscv-v0.180.0-r1"}]
        self.api.return_value = TARGET_RELEASE
        mirror.mirror(REPO, TAG)
        self.api.assert_called_once_with(f"{API}/tags/{TAG}")
        self.assertEqual(self.urlopen.call_count, len(NAMES))

    def test_bad_existing_asset_stops_without_overwrite_or_promotion(self):
        self.api.return_value = TARGET_RELEASE
        self.urlopen.side_effect = lambda *args, **kwargs: io.BytesIO(b"y")
        with self.assertRaisesRegex(ReleaseError, "SHA-256"):
            mirror.mirror(REPO, TAG)
        self.api.assert_called_once_with(f"{API}/tags/{TAG}")

    def test_new_release_rejects_bad_source_before_upload(self):
        self.api.side_effect = [{}, {**TARGET_RELEASE, "assets": None}]
        self.urlopen.side_effect = lambda *args, **kwargs: io.BytesIO(b"y")
        with self.assertRaisesRegex(ReleaseError, "SHA-256"):
            mirror.mirror(REPO, TAG)
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(self.api.call_args.kwargs["make_latest"], "false")

    def test_unpublished_release_is_rejected(self):
        self.github.return_value = {**RELEASE, "draft": True}
        with self.assertRaises(ReleaseError):
            mirror.mirror(REPO, TAG)
        self.api.assert_not_called()

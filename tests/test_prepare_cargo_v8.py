import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.prepare_cargo_v8 import V8_GIT, prepare


class PrepareCargoV8Tests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = self.root / "codex-rs"
        self.workspace.mkdir()
        self.lock = self.workspace / "Cargo.lock"
        self.home = self.root / "cargo-home"
        self.repo = self.root / "rusty_v8"
        self.enterContext(
            patch.dict(
                os.environ,
                GIT_CONFIG_COUNT="1",
                GIT_CONFIG_KEY_0=f"url.{self.repo.as_uri()}.insteadOf",
                GIT_CONFIG_VALUE_0=V8_GIT,
                GIT_ALLOW_PROTOCOL="file",
            )
        )

    def commit_v8(self, *, symlink: bool = False) -> str:
        self.repo.mkdir()

        def git(*args: str) -> str:
            return subprocess.check_output(
                ["git", *args], cwd=self.repo, text=True
            ).strip()

        git("init", "--quiet")
        (self.repo / "Cargo.toml").write_text(
            '[package]\nname = "v8"\nversion = "1.0.0"\nedition = "2021"\n'
        )
        (self.repo / "src").mkdir()
        (self.repo / "src/lib.rs").write_text("pub const VALUE: usize = 1;\n")
        (self.repo / ".gitmodules").write_text(
            '[submodule "v8"]\npath = v8\nurl = ../unavailable\n'
        )
        if symlink:
            (self.repo / "link").symlink_to("Cargo.toml")
        git("add", ".")
        git("update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},v8")
        git(
            "-c",
            "user.name=ci",
            "-c",
            "user.email=ci@example.org",
            "commit",
            "--no-gpg-sign",
            "-qm",
            "测试依赖",
        )
        revision = git("rev-parse", "HEAD")
        self.lock.write_text(
            'version = 3\n[[package]]\nname = "demo"\nversion = "1.0.0"\n'
            'dependencies = ["v8"]\n[[package]]\nname = "v8"\nversion = "1.0.0"\n'
            f'source = "git+{V8_GIT}?rev={revision}#{revision}"\n'
        )
        return revision

    @unittest.skipUnless(shutil.which("cargo"), "需要 Cargo 验证离线依赖解析")
    def test_frozen_metadata_after_moving_cargo_home(self) -> None:
        revision = self.commit_v8()
        lock_before = self.lock.read_bytes()
        (self.workspace / "Cargo.toml").write_text(
            '[package]\nname = "demo"\nversion = "1.0.0"\nedition = "2021"\n'
            f'[dependencies]\nv8 = {{ git = "{V8_GIT}", rev = "{revision}" }}\n'
        )
        (self.workspace / "src").mkdir()
        (self.workspace / "src/lib.rs").touch()
        self.home.mkdir()
        (self.home / "config.toml").touch()
        prepare(self.root, self.home)
        restored = self.root / "runner" / self.home.name
        restored.parent.mkdir()
        self.home.rename(restored)
        result = json.loads(
            subprocess.check_output(
                ["cargo", "metadata", "--frozen", "--format-version=1"],
                cwd=self.workspace,
                env={**os.environ, "CARGO_HOME": str(restored)},
            )
        )
        v8 = next(pkg for pkg in result["packages"] if pkg["name"] == "v8")
        crate = restored / "cargo-v8/v8"
        self.assertEqual(Path(v8["manifest_path"]), crate / "Cargo.toml")
        self.assertEqual(v8["source"], f"git+{V8_GIT}?rev={revision}#{revision}")
        self.assertEqual(self.lock.read_bytes(), lock_before)
        checks = json.loads((crate / ".cargo-checksum.json").read_text())
        self.assertEqual(
            checks["files"]["src/lib.rs"],
            hashlib.sha256((self.repo / "src/lib.rs").read_bytes()).hexdigest(),
        )
        self.assertFalse((crate / ".git").exists())
        self.assertFalse(any((crate / "v8").glob("*")))

    def test_rejects_symlink(self) -> None:
        self.commit_v8(symlink=True)
        with self.assertRaisesRegex(ValueError, "符号链接"):
            prepare(self.root, self.home)
        self.assertEqual((self.home / "config.toml").read_text(), "")

    def test_preserves_existing_cargo_config(self) -> None:
        self.commit_v8()
        self.home.mkdir()
        config = self.home / "config.toml"
        original = "[net]\noffline = true\n"
        config.write_text(original)
        with self.assertRaisesRegex(ValueError, "拒绝覆盖"):
            prepare(self.root, self.home)
        self.assertEqual(config.read_text(), original)
        self.assertFalse((self.home / "cargo-v8").exists())

    def test_registry_uses_regular_cargo_resolution(self) -> None:
        self.lock.write_text(
            '[[package]]\nname = "v8"\nversion = "1.0.0"\n'
            'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
        )
        prepare(self.root, self.home)
        self.assertEqual((self.home / "config.toml").read_text(), "")
        self.assertEqual(list((self.home / "cargo-v8").iterdir()), [])

    def test_requires_one_v8_package(self) -> None:
        for names in (["other"], ["v8", "v8"]):
            with self.subTest(names=names):
                self.lock.write_text(
                    "".join(f'[[package]]\nname = "{n}"\n' for n in names)
                )
                with self.assertRaisesRegex(ValueError, "唯一"):
                    prepare(self.root, self.home)

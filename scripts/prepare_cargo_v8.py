"""为使用预编译 V8 的 Cargo 构建准备锁定版本的 Rust 源码。"""

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import tomllib
from pathlib import Path

V8_GIT = "https://github.com/openai-oss-forks/rusty_v8.git"


def export_v8(revision: str, destination: Path) -> None:
    with tempfile.TemporaryDirectory() as repo:
        git = ["git", "-C", repo]
        subprocess.run([*git, "init", "--quiet", "--bare"], check=True)
        subprocess.run(
            [
                *git,
                "fetch",
                "--depth=1",
                "--no-tags",
                "--no-recurse-submodules",
                V8_GIT,
                revision,
            ],
            check=True,
        )
        fetched = subprocess.check_output(
            [*git, "rev-parse", "--verify", "FETCH_HEAD^{commit}"], text=True
        ).strip()
        if fetched != revision:
            raise ValueError("rusty_v8 提交与 Cargo.lock 不一致")
        destination.mkdir()
        subprocess.run(
            [
                *git,
                f"--work-tree={destination}",
                "checkout",
                "--no-recurse-submodules",
                revision,
                "--",
                ".",
            ],
            check=True,
        )

    files = {}
    for path in destination.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"rusty_v8 源码中存在符号链接 {path}")
        if path.is_file():
            files[path.relative_to(destination).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    (destination / ".cargo-checksum.json").write_text(
        json.dumps({"files": files, "package": None}, sort_keys=True), encoding="utf-8"
    )


def prepare(source: Path, cargo_home: Path) -> None:
    with (source / "codex-rs" / "Cargo.lock").open("rb") as lock:
        packages = tomllib.load(lock)["package"]
    v8 = [pkg for pkg in packages if pkg["name"] == "v8"]
    if len(v8) != 1:
        raise ValueError("Cargo.lock 必须包含唯一的 v8 依赖")

    cargo_home = cargo_home.resolve()
    config = cargo_home / "config.toml"
    if config.is_symlink() or (config.exists() and config.stat().st_size):
        raise ValueError(f"拒绝覆盖已有的 Cargo 配置 {config}")
    vendor = cargo_home / "cargo-v8"
    vendor.mkdir(parents=True)
    config.touch()
    match = re.fullmatch(
        rf"git\+{re.escape(V8_GIT)}\?rev=([0-9a-f]{{40}})#\1", v8[0].get("source", "")
    )
    if not match:
        return
    revision = match.group(1)
    export_v8(revision, vendor / "v8")
    # Cargo 将配置中的相对路径解析为相对于配置目录的上一级。
    directory = vendor.relative_to(cargo_home.parent).as_posix()
    config.write_text(
        f'[source.rusty-v8]\ngit = "{V8_GIT}"\nrev = "{revision}"\n'
        'replace-with = "local-rusty-v8"\n\n'
        f"[source.local-rusty-v8]\ndirectory = {json.dumps(directory)}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("cargo_home", type=Path)
    args = parser.parse_args()
    prepare(args.source, args.cargo_home)

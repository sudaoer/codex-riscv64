#!/usr/bin/env python3
"""按 GitHub 正式版的附件摘要同步并核验 CNB 镜像。"""

import argparse
import hashlib
import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin

from release_lib import (
    RELEASE_TAG_RE,
    TARGET,
    ReleaseError,
    github_json,
    load_policy,
    release_asset_map,
)

CNB = "https://api.cnb.cool/"
POLICY = Path(__file__).resolve().parents[1] / "release/policy.toml"


def cnb(url: str, method: str = "GET", **fields: Any) -> dict[str, Any]:
    if not url.startswith(CNB):
        raise ReleaseError("无效的 CNB 接口地址")
    request = urllib.request.Request(
        url,
        data=json.dumps(fields).encode() if fields else None,
        method=method,
        headers={
            "Accept": "application/vnd.cnb.api+json",
            "Content-Type": "application/json",
        },
    )
    request.add_unredirected_header(
        "Authorization", f"Bearer {os.environ['CNB_TOKEN']}"
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        if method == "GET" and error.code == 404:
            return {}
        raise ReleaseError(f"CNB {method} 请求失败，HTTP {error.code}") from None


def upload(endpoint: str, path: Path) -> None:
    size = path.stat().st_size
    ticket = cnb(
        f"{endpoint}/asset-upload-url",
        "POST",
        asset_name=path.name,
        size=size,
        overwrite=False,
        ttl=0,
    )
    verify = urljoin(CNB, ticket["verify_url"])
    if not ticket["upload_url"].startswith("https://") or not verify.startswith(CNB):
        raise ReleaseError("无效的附件上传地址")
    with path.open("rb") as stream:
        request = urllib.request.Request(
            ticket["upload_url"],
            data=stream,
            method="PUT",
            headers={
                "Content-Length": str(size),
                "Content-Type": "application/octet-stream",
            },
        )
        with urllib.request.urlopen(request, timeout=300):
            pass
    cnb(verify, "POST")


def download(url: str, path: Path, size: int, digest: str) -> None:
    checksum = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=180) as response, path.open("wb") as file:
        while chunk := response.read(1024 * 1024):
            checksum.update(chunk)
            file.write(chunk)
    if path.stat().st_size != size or "sha256:" + checksum.hexdigest() != digest:
        raise ReleaseError(f"附件长度或 SHA-256 校验失败：{path.name}")


def mirror(repo: str, requested: str) -> None:
    if not re.fullmatch(r"(?:[\w-][\w.-]*/)+[\w-][\w.-]*", repo):
        raise ReleaseError("CNB 仓库路径无效")
    if requested != "latest" and not RELEASE_TAG_RE.fullmatch(requested):
        raise ReleaseError("只支持正式版标签或 latest")
    source = load_policy(POLICY).distribution.repository
    github = f"https://api.github.com/repos/{source}/releases"
    token = os.environ.get("GH_TOKEN")
    ref = "latest" if requested == "latest" else f"tags/{requested}"
    release = github_json(f"{github}/{ref}", token=token)
    tag = release["tag_name"]
    if (
        not RELEASE_TAG_RE.fullmatch(tag)
        or requested not in (tag, "latest")
        or release["draft"]
        or release["prerelease"]
    ):
        raise ReleaseError("GitHub 发布不是指定的正式版本")
    assets = release_asset_map(release)
    required = {
        "release.json", "install.sh", "SHA256SUMS", f"codex-package-{TARGET}.tar.gz"
    }
    if not required.issubset(assets):
        raise ReleaseError("GitHub 发布缺少必要附件")
    for name, asset in assets.items():
        if not re.fullmatch(r"[\w-][\w.-]*", name) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", asset.get("digest") or ""
        ):
            raise ReleaseError("GitHub 附件名称或摘要无效")

    api = f"{CNB}{repo}/-/releases"
    target = cnb(f"{api}/tags/{tag}")
    if not target:
        target = cnb(
            api,
            "POST",
            tag_name=tag,
            name=release["name"] or tag,
            body=release["body"] or "",
            make_latest="false",
        )
    if target["tag_name"] != tag or target.get("draft") or target.get("prerelease"):
        raise ReleaseError("CNB 发布状态与 GitHub 不一致")
    endpoint = f"{api}/{target['id']}"
    origin = f"https://github.com/{source}/releases/download/{tag}"
    public = f"https://cnb.cool/{repo}/-/releases/download/{tag}"
    existing = {item["name"] for item in target.get("assets") or []}
    if existing - assets.keys():
        raise ReleaseError("CNB 发布包含 GitHub 以外的附件")
    with tempfile.TemporaryDirectory() as directory:
        for name, asset in assets.items():
            print(f"{tag} 同步校验 {name}", flush=True)
            path = Path(directory) / name
            if name not in existing:
                download(f"{origin}/{quote(name)}", path, asset["size"], asset["digest"])
                upload(endpoint, path)
            download(f"{public}/{quote(name)}", path, asset["size"], asset["digest"])
            path.unlink()

    if github_json(f"{github}/latest", token=token)["tag_name"] == tag:
        if cnb(f"{api}/latest").get("tag_name") != tag:
            cnb(endpoint, "PATCH", make_latest="true")
            if cnb(f"{api}/latest").get("tag_name") != tag:
                raise ReleaseError("CNB 最新版标记未生效")
    print(f"CNB {tag} 已校验 {len(assets)} 个附件")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    if not os.environ.get("CNB_TOKEN"):
        parser.error("未设置 CNB_TOKEN")
    try:
        mirror(args.repo, args.tag)
    except (ReleaseError, OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"同步失败：{exc}") from None

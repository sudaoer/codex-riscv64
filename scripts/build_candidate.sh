#!/usr/bin/env bash
# shellcheck source-path=SCRIPTDIR
set -euo pipefail

usage() {
  cat <<'EOF'
用法
  build_candidate.sh --source-dir DIR --v8-dir DIR --candidate-dir DIR \
    --source-info FILE --release-lock FILE [--local-candidate-id ID] [--prebuilt-dir DIR]

构建并封装 riscv64gc-unknown-linux-musl 稳定候选版本。V8 工件须已完成下载和验证。
传入 --prebuilt-dir 时使用其中的二进制和 Cargo 元数据。直接编译时须先初始化 musl 工具链。
EOF
}

source_dir=""
v8_dir=""
candidate_dir=""
source_info=""
release_lock=""
local_candidate_id=""
prebuilt_dir=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --source-dir)
      source_dir="${2:?--source-dir requires a value}"
      shift 2
      ;;
    --candidate-dir)
      candidate_dir="${2:?--candidate-dir requires a value}"
      shift 2
      ;;
    --v8-dir)
      v8_dir="${2:?--v8-dir requires a value}"
      shift 2
      ;;
    --source-info)
      source_info="${2:?--source-info requires a value}"
      shift 2
      ;;
    --release-lock)
      release_lock="${2:?--release-lock requires a value}"
      shift 2
      ;;
    --local-candidate-id)
      local_candidate_id="${2:?--local-candidate-id 需要值}"
      shift 2
      ;;
    --prebuilt-dir)
      prebuilt_dir="${2:?--prebuilt-dir 需要值}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unexpected argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$source_dir" || -z "$v8_dir" || -z "$candidate_dir" || -z "$source_info" || -z "$release_lock" ]]; then
  usage >&2
  exit 2
fi
: "${RUNNER_TEMP:?RUNNER_TEMP is required}"
if [[ -z "$prebuilt_dir" ]]; then
  : "${CARGO_HOME:?CARGO_HOME is required}"
  : "${STRIP:?需要先由 install-musl-build-tools.sh 设置 STRIP}"
fi
v8_validation_args=()
build_info_args=()
if [[ -n "$local_candidate_id" ]]; then
  : "${DOWNSTREAM_SOURCE_SHA:?需要下游源码提交 SHA}"
  candidate_args=(--local-candidate-id "$local_candidate_id" --head-sha "$DOWNSTREAM_SOURCE_SHA")
  build_info_args=(--local-candidate-id "$local_candidate_id")
  v8_validation_args=(--local)
  namespace_seed="$local_candidate_id:$DOWNSTREAM_SOURCE_SHA"
else
  : "${GITHUB_RUN_ID:?GITHUB_RUN_ID is required}"
  : "${GITHUB_SHA:?GITHUB_SHA is required}"
  candidate_args=(
    --run-id "$GITHUB_RUN_ID" --head-sha "${DOWNSTREAM_SOURCE_SHA:-$GITHUB_SHA}"
    --workflow-head-sha "$GITHUB_SHA"
  )
  namespace_seed="$GITHUB_RUN_ID:$GITHUB_SHA"
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=compile_candidate.sh
source "$script_dir/compile_candidate.sh"
repo_root="$(cd -- "${CODEX_RELEASE_REPO_ROOT:-$script_dir/..}" && pwd)"
source_dir="$(cd "$source_dir" && pwd)"
export CODEX_REPO_ROOT="$source_dir"
v8_dir="$(cd "$v8_dir" && pwd)"
source_info="$(cd "$(dirname "$source_info")" && pwd)/$(basename "$source_info")"
release_lock="$(cd "$(dirname "$release_lock")" && pwd)/$(basename "$release_lock")"
mkdir -p "$candidate_dir"
candidate_dir="$(cd "$candidate_dir" && pwd)"
if [[ -n "$(find "$candidate_dir" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  echo "Candidate directory must be empty: $candidate_dir" >&2
  exit 1
fi
target="$candidate_target"
if [[ -n "$prebuilt_dir" ]]; then
  prebuilt_dir="$(cd -- "$prebuilt_dir" && pwd)"
  for path in bwrap codex codex-code-mode-host codex-exec-server \
    codex-responses-api-proxy codex-app-server rg \
    codex-cargo-metadata.json ripgrep-cargo-metadata.json; do
    if [[ ! -f "$prebuilt_dir/$path" || ! -s "$prebuilt_dir/$path" ]]; then
      echo "缺少预编译文件 $prebuilt_dir/$path" >&2
      exit 1
    fi
  done
fi

v8_archive="$candidate_dir/librusty_v8_ptrcomp_sandbox_release_${target}.a.gz"
v8_binding="$candidate_dir/src_binding_ptrcomp_sandbox_release_${target}.rs"
v8_checksums="$candidate_dir/rusty_v8_ptrcomp_sandbox_release_${target}.sha256"

python3 "$repo_root/scripts/release.py" --release-lock "$release_lock" validate-v8 \
  --source-dir "$source_dir" \
  --v8-dir "$v8_dir" "${v8_validation_args[@]}" >/dev/null
cp "$v8_dir/$(basename "$v8_archive")" "$v8_archive"
cp "$v8_dir/$(basename "$v8_binding")" "$v8_binding"
cp "$v8_dir/$(basename "$v8_checksums")" "$v8_checksums"

cd "$source_dir/codex-rs"
if [[ -n "$prebuilt_dir" ]]; then
  release_dir="$prebuilt_dir"
  rg_binary="$prebuilt_dir/rg"
  metadata_dir="$prebuilt_dir"
else
  set_candidate_v8_env "$candidate_dir"
  export AWS_LC_SYS_NO_JITTER_ENTROPY=1
  release_dir="$source_dir/codex-rs/target/$target/release"
  build_candidate_binaries "$release_dir" bwrap
  set_candidate_bwrap_digest "$release_dir/bwrap"
  build_candidate_binaries "$release_dir" \
    codex codex-code-mode-host codex-exec-server codex-responses-api-proxy codex-app-server

  rg_root="$RUNNER_TEMP/ripgrep-$target"
  install_candidate_ripgrep "$rg_root"
  rg_binary="$rg_root/bin/rg"
  metadata_dir="$RUNNER_TEMP"
fi

for bundle in primary app-server; do
  GITHUB_WORKSPACE="$source_dir" RUNNER_TEMP="$RUNNER_TEMP" \
    bash "$source_dir/.github/scripts/build-codex-package-archive.sh" \
      --target "$target" \
      --bundle "$bundle" \
      --entrypoint-dir "$release_dir" \
      --archive-dir "$candidate_dir" \
      --rg-bin "$rg_binary"
done
tar -C "$release_dir" -czf \
  "$candidate_dir/codex-responses-api-proxy-${target}.tar.gz" \
  codex-responses-api-proxy

cp "$repo_root/scripts/install.sh" "$candidate_dir/install.sh"
cp "$repo_root/LICENSE" "$candidate_dir/LICENSE"
cp "$repo_root/NOTICE" "$candidate_dir/NOTICE"
cp "$release_lock" "$candidate_dir/release-lock.json"
if [[ -z "$prebuilt_dir" ]]; then
  cargo metadata \
    --locked \
    --format-version 1 \
    --filter-platform "$target" \
    >"$metadata_dir/codex-cargo-metadata.json"
  write_ripgrep_metadata "$metadata_dir/ripgrep-cargo-metadata.json"
fi
python3 "$repo_root/scripts/release.py" --release-lock "$release_lock" sbom \
  --cargo-metadata "$metadata_dir/codex-cargo-metadata.json" \
  --cargo-metadata "$metadata_dir/ripgrep-cargo-metadata.json" \
  --namespace-seed "$namespace_seed" \
  --output "$candidate_dir/sbom.spdx.json"
python3 "$repo_root/scripts/release.py" --release-lock "$release_lock" build-info \
  --source-info "$source_info" \
  --source-dir "$source_dir" \
  --v8-build "$v8_dir/v8-build.json" \
  --output "$candidate_dir/build-info.json" "${build_info_args[@]}"
python3 "$repo_root/scripts/release.py" --release-lock "$release_lock" finalize-candidate \
  --candidate-dir "$candidate_dir" \
  --source-info "$source_info" \
  "${candidate_args[@]}"
python3 "$repo_root/scripts/release.py" --release-lock "$release_lock" validate-candidate \
  --candidate-dir "$candidate_dir" >/dev/null

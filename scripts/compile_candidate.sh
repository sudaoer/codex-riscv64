#!/usr/bin/env bash

candidate_target="riscv64gc-unknown-linux-musl"

set_candidate_v8_env() {
  local v8_dir="$1"
  export RUSTY_V8_ARCHIVE="$v8_dir/librusty_v8_ptrcomp_sandbox_release_${candidate_target}.a.gz"
  export RUSTY_V8_SRC_BINDING_PATH="$v8_dir/src_binding_ptrcomp_sandbox_release_${candidate_target}.rs"
}

set_candidate_bwrap_digest() {
  export CODEX_BWRAP_SHA256
  CODEX_BWRAP_SHA256="$(sha256sum <"$1" | awk '{print $1}')"
}

strip_candidate_binary() {
  "$STRIP" --strip-debug --strip-unneeded "$1"
}

build_candidate_binaries() {
  local release_dir="$1"
  shift
  local binary
  local cargo_args=()
  for binary in "$@"; do
    cargo_args+=(--bin "$binary")
  done
  cargo build --timings --locked --target "$candidate_target" --release "${cargo_args[@]}"
  for binary in "$@"; do
    strip_candidate_binary "$release_dir/$binary"
  done
}

install_candidate_ripgrep() {
  local rg_root="$1"
  cargo install ripgrep \
    --version 15.2.0 \
    --locked \
    --features pcre2 \
    --target "$candidate_target" \
    --root "$rg_root"
  strip_candidate_binary "$rg_root/bin/rg"
}

write_ripgrep_metadata() {
  local ripgrep_manifests=()
  mapfile -t ripgrep_manifests < <(
    find "${CARGO_HOME:?需要设置 CARGO_HOME}/registry/src" \
      -type f \
      -path '*/ripgrep-15.2.0/Cargo.toml' \
      -print
  )
  if [[ "${#ripgrep_manifests[@]}" -ne 1 ]]; then
    echo "ripgrep 15.2.0 的缓存清单应有一份，实际找到 ${#ripgrep_manifests[@]} 份" >&2
    printf '  %s\n' "${ripgrep_manifests[@]}" >&2
    return 1
  fi
  cargo metadata \
    --locked \
    --format-version 1 \
    --filter-platform "$candidate_target" \
    --features pcre2 \
    --manifest-path "${ripgrep_manifests[0]}" \
    >"$1"
}

compile_candidate_usage() {
  cat <<'EOF'
用法
  compile_candidate.sh {bwrap|ripgrep} SOURCE_DIR OUTPUT_DIR
  compile_candidate.sh {cli|app-server} SOURCE_DIR OUTPUT_DIR BWRAP_FILE V8_DIR

编译并裁剪所选发布目标，将二进制写入 OUTPUT_DIR。ripgrep 分组同时输出 Cargo 元数据。
EOF
}

compile_candidate() {
  local group="${1:-}"
  local expected_args
  case "$group" in
    bwrap|ripgrep) expected_args=3 ;;
    cli|app-server) expected_args=5 ;;
    -h|--help) compile_candidate_usage; return ;;
    *) compile_candidate_usage >&2; return 2 ;;
  esac
  if [[ "$#" -ne "$expected_args" ]]; then
    compile_candidate_usage >&2
    return 2
  fi
  : "${STRIP:?需要先由 install-musl-build-tools.sh 设置 STRIP}"

  local source_dir output_dir release_dir
  source_dir="$(cd -- "$2" && pwd)"
  mkdir -p -- "$3"
  output_dir="$(cd -- "$3" && pwd)"
  release_dir="$source_dir/codex-rs/target/$candidate_target/release"
  export CODEX_REPO_ROOT="$source_dir"
  export AWS_LC_SYS_NO_JITTER_ENTROPY=1

  if [[ "$group" == "cli" || "$group" == "app-server" ]]; then
    set_candidate_bwrap_digest "$4"
    local v8_dir
    v8_dir="$(cd -- "$5" && pwd)"
    set_candidate_v8_env "$v8_dir"
  fi
  cd -- "$source_dir/codex-rs"

  local binaries=()
  case "$group" in
    bwrap) binaries=(bwrap) ;;
    cli) binaries=(codex) ;;
    app-server) binaries=(codex-app-server codex-exec-server codex-code-mode-host codex-responses-api-proxy) ;;
    ripgrep)
      local rg_root="${RUNNER_TEMP:?需要设置 RUNNER_TEMP}/ripgrep-$candidate_target"
      install_candidate_ripgrep "$rg_root"
      cp "$rg_root/bin/rg" "$output_dir/rg"
      write_ripgrep_metadata "$output_dir/ripgrep-cargo-metadata.json"
      return
      ;;
  esac
  local binary
  for binary in "${binaries[@]}"; do
    build_candidate_binaries "$release_dir" "$binary"
    cp "$release_dir/$binary" "$output_dir/$binary"
  done
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  set -euo pipefail
  compile_candidate "$@"
fi

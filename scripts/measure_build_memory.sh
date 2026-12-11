#!/usr/bin/env bash
set -euo pipefail

if [[ $# -eq 0 ]]; then
  printf '用法：%s 命令 [参数...]\n' "$0" >&2
  exit 2
fi

cgroup_dir=""
if [[ -r /proc/self/cgroup ]]; then
  cgroup_path="$(sed -n 's/^0:://p' /proc/self/cgroup)"
  if [[ -n "$cgroup_path" && -r "/sys/fs/cgroup${cgroup_path%/}/memory.current" ]]; then
    cgroup_dir="/sys/fs/cgroup${cgroup_path%/}"
  fi
fi

SECONDS=0
peak_used_kib=0
sample_memory() {
  local total_kib available_kib swap_total_kib swap_used_kib used_kib
  local line metric value host_oom_kills
  if ! read -r total_kib available_kib swap_total_kib swap_used_kib < <(
    awk '
      $1 == "MemTotal:" { total = $2 }
      $1 == "MemAvailable:" { available = $2 }
      $1 == "SwapTotal:" { swap_total = $2 }
      $1 == "SwapFree:" { swap_free = $2 }
      END {
        if (total && available != "") {
          print total, available, swap_total + 0, swap_total - swap_free
        }
      }
    ' /proc/meminfo
  ); then
    return 0
  fi
  used_kib=$((total_kib - available_kib))
  if (( used_kib > peak_used_kib )); then
    peak_used_kib=$used_kib
  fi

  printf -v line '[build-memory] phase=%s elapsed_s=%s host_total_mib=%s host_available_mib=%s host_sampled_peak_used_mib=%s swap_total_mib=%s swap_used_mib=%s' \
    "$1" "$SECONDS" "$((total_kib / 1024))" "$((available_kib / 1024))" \
    "$((peak_used_kib / 1024))" "$((swap_total_kib / 1024))" "$((swap_used_kib / 1024))"

  if [[ -r /proc/vmstat ]]; then
    host_oom_kills="$(awk '$1 == "oom_kill" { print $2; exit }' /proc/vmstat)"
    if [[ -n "$host_oom_kills" ]]; then
      line+=" host_oom_kill_total=$host_oom_kills"
    fi
  fi
  if [[ -n "$cgroup_dir" ]]; then
    # memory.peak 从控制组创建时开始累计。
    for metric in current peak max; do
      if [[ -r "$cgroup_dir/memory.$metric" ]] &&
        read -r value < "$cgroup_dir/memory.$metric"; then
        line+=" cgroup_${metric}_bytes=$value"
      fi
    done
    if [[ -r "$cgroup_dir/memory.events" ]]; then
      while read -r metric value; do
        case "$metric" in
          oom|oom_kill) line+=" cgroup_${metric}_total=$value" ;;
        esac
      done < "$cgroup_dir/memory.events"
    fi
  fi
  printf '%s\n' "$line" >&2
}

coproc {
  sample_memory start
  printf 'ready\n'
  # 管道关闭时立即采集结束样本。超时退出码大于 128。
  while true; do
    read_status=0
    read -r -t 10 || read_status=$?
    if (( read_status <= 128 )); then
      break
    fi
    sample_memory running
  done
  sample_memory finish
}
sampler_pid=$COPROC_PID
sampler_input=${COPROC[1]}
read -r _ <&"${COPROC[0]}"

stop_sampler() {
  exec {sampler_input}>&-
  wait "$sampler_pid" || true
}
trap stop_sampler EXIT
"$@"

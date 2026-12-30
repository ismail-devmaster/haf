#!/usr/bin/env bash
# Read-only Home Assistant runtime resource sampler for long-run stability checks.
#
# It samples an existing process (by PID) and system memory/disk/load. It does
# NOT send signals to, restart, or reconfigure Home Assistant.
#
# Usage:
#   bash scripts/performance/ha-runtime-sampler.sh --pid 1234 --interval 5 --duration 300 --out /tmp/opencode/ha-run.csv

set -u

PID=""
INTERVAL="5"
DURATION="60"
OUT=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --pid) PID="${2:-}"; shift 2 ;;
    --interval) INTERVAL="${2:-}"; shift 2 ;;
    --duration) DURATION="${2:-}"; shift 2 ;;
    --out) OUT="${2:-}"; shift 2 ;;
    -h|--help)
      sed -n '2,10p' "$0"
      exit 0
      ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ -z "$PID" ] || ! [ -d "/proc/$PID" ]; then
  echo "Usage: $0 --pid PID [--interval seconds] [--duration seconds] [--out file.csv]" >&2
  exit 2
fi

if [ -n "$OUT" ]; then
  : > "$OUT" || { echo "Cannot write $OUT" >&2; exit 1; }
  emit() { printf '%s\n' "$*" >> "$OUT"; }
else
  emit() { printf '%s\n' "$*"; }
fi

CLK_TCK="$(getconf CLK_TCK 2>/dev/null || printf 100)"
START_NS="$(date +%s)"
DEADLINE=$((START_NS + DURATION))

proc_ticks() {
  local stat_line rest
  stat_line="$(cat "/proc/$PID/stat" 2>/dev/null || printf '')"
  if [ -z "$stat_line" ]; then
    return 1
  fi
  rest="${stat_line##*) }"
  # shellcheck disable=SC2086
  set -- $rest
  printf '%s' "$(( ${12:-0} + ${13:-0} ))"
}

meminfo_kb() {
  awk -v key="$1" '$1 == key":" {print $2; found=1; exit} END {if (!found) print 0}' /proc/meminfo 2>/dev/null
}

proc_status_kb() {
  awk -v key="$1" '$1 == key":" {print $2; found=1; exit} END {if (!found) print 0}' "/proc/$PID/status" 2>/dev/null
}

disk_used_pct() {
  df -Pk / 2>/dev/null | awk 'NR==2 {gsub(/%/,"",$5); print $5}'
}

emit "timestamp_utc,elapsed_s,pid,cpu_pct,proc_rss_kb,proc_hwm_kb,proc_threads,mem_total_kb,mem_available_kb,swap_total_kb,swap_free_kb,load1,root_disk_used_pct"

PREV_TICKS="$(proc_ticks || printf 0)"
PREV_TIME="$(date +%s.%N 2>/dev/null || date +%s)"
FIRST=1

while :; do
  NOW_EPOCH="$(date +%s)"
  if [ "$NOW_EPOCH" -ge "$DEADLINE" ] && [ "$FIRST" -eq 0 ]; then
    break
  fi
  NOW_NS="$(date +%s.%N 2>/dev/null || date +%s)"
  TICKS="$(proc_ticks || printf "$PREV_TICKS")"
  ELAPSED="$(awk -v now="$NOW_NS" -v start="$START_NS" 'BEGIN {printf "%.1f", now - start}')"
  CPU_PCT="$(awk -v t1="$TICKS" -v t0="$PREV_TICKS" -v now="$NOW_NS" -v prev="$PREV_TIME" -v hz="$CLK_TCK" 'BEGIN {
    dt = now - prev;
    if (dt <= 0 || hz <= 0) { print "0.0"; exit }
    pct = ((t1 - t0) / hz) / dt * 100.0;
    if (pct < 0) pct = 0;
    printf "%.1f", pct
  }')"
  RSS="$(proc_status_kb VmRSS)"
  HWM="$(proc_status_kb VmHWM)"
  THREADS="$(proc_status_kb Threads)"
  MEM_TOTAL="$(meminfo_kb MemTotal)"
  MEM_AVAIL="$(meminfo_kb MemAvailable)"
  SWAP_TOTAL="$(meminfo_kb SwapTotal)"
  SWAP_FREE="$(meminfo_kb SwapFree)"
  LOAD1="$(awk '{print $1}' /proc/loadavg 2>/dev/null || printf 0)"
  DISK_PCT="$(disk_used_pct || printf 0)"
  emit "$(date -u +%Y-%m-%dT%H:%M:%SZ),$ELAPSED,$PID,$CPU_PCT,$RSS,$HWM,$THREADS,$MEM_TOTAL,$MEM_AVAIL,$SWAP_TOTAL,$SWAP_FREE,$LOAD1,$DISK_PCT"
  PREV_TICKS="$TICKS"
  PREV_TIME="$NOW_NS"
  FIRST=0
  if [ "$NOW_EPOCH" -ge "$DEADLINE" ]; then
    break
  fi
  sleep "$INTERVAL"
done

if [ -n "$OUT" ]; then
  echo "Wrote $OUT"
fi

#!/usr/bin/env bash
# Read-only Linux hardware/firmware discovery for Domolux feasibility checks.
#
# This script NEVER changes firmware, disks, packages, services or config.
# It may be run as a normal user. Optional privileged readers (dmidecode,
# smartctl) are skipped when not root or not installed.
#
# Usage:
#   bash scripts/performance/hardware-discover.sh > target-hardware.txt
#   bash scripts/performance/hardware-discover.sh --out /tmp/opencode/target-hardware.txt

set -u

OUT=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --out)
      if [ "$#" -lt 2 ]; then
        echo "Missing value for --out" >&2
        exit 2
      fi
      OUT="$2"
      shift 2
      ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [ -n "$OUT" ]; then
  : > "$OUT" || { echo "Cannot write $OUT" >&2; exit 1; }
  emit() { printf '%s\n' "$*" >> "$OUT"; }
else
  emit() { printf '%s\n' "$*"; }
fi

have() { command -v "$1" >/dev/null 2>&1; }
emit_block() {
  local line
  while IFS= read -r line; do
    emit "  $line"
  done
}
read_file() {
  if [ -r "$1" ]; then
    tr -d '\r\n' < "$1"
  else
    printf 'unavailable'
  fi
}
flag_state() {
  local name="$1"
  if [ -r /proc/cpuinfo ] && grep -m1 '^flags' /proc/cpuinfo >/dev/null 2>&1; then
    if grep -m1 '^flags' /proc/cpuinfo | tr ' ' '\n' | grep -qx "$name"; then
      printf 'present'
    else
      printf 'absent'
    fi
  else
    printf 'unknown'
  fi
}

emit "# Hardware discovery report (read-only)"
emit ""
emit "generated_at_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
emit "hostname: $(hostname 2>/dev/null || printf unknown)"
emit "script_user: $(id -un 2>/dev/null || printf unknown)"
emit "is_root: $([ "$(id -u)" -eq 0 ] && printf yes || printf no)"
emit ""
emit "## OS and kernel"
emit "uname: $(uname -a 2>/dev/null || printf unavailable)"
if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  emit "os_pretty_name: ${PRETTY_NAME:-unknown}"
  emit "os_id: ${ID:-unknown}"
  emit "os_version: ${VERSION_ID:-unknown}"
else
  emit "os_release: unavailable"
fi
if have systemd-detect-virt; then
  virt="$(systemd-detect-virt 2>/dev/null || true)"
  emit "virtualization: ${virt:-unknown}"
else
  emit "virtualization: unknown (systemd-detect-virt not installed)"
fi
emit ""
emit "## Firmware / boot mode"
if [ -d /sys/firmware/efi ]; then
  emit "uefi_boot: yes (/sys/firmware/efi present)"
  emit "secure_boot: $(have mokutil && mokutil --sb-state 2>/dev/null || printf 'unknown (mokutil unavailable)')"
else
  emit "uefi_boot: no (/sys/firmware/efi absent -> legacy BIOS/CSM boot)"
  emit "secure_boot: n/a under legacy boot"
fi
emit "bios_vendor: $(read_file /sys/class/dmi/id/bios_vendor)"
emit "bios_version: $(read_file /sys/class/dmi/id/bios_version)"
emit "bios_date: $(read_file /sys/class/dmi/id/bios_date)"
emit "sys_vendor: $(read_file /sys/class/dmi/id/sys_vendor)"
emit "product_name: $(read_file /sys/class/dmi/id/product_name)"
emit "product_version: $(read_file /sys/class/dmi/id/product_version)"
emit ""
emit "## CPU"
if have lscpu; then
  lscpu 2>/dev/null | grep -Ev '^(CPU\(s\)|On-line|Off-line|NUMA|Vulnerability|Flags)' | emit_block || true
fi
emit "cpu_model: $(awk -F: '/^model name/{gsub(/^ +/,"",$2); print $2; exit}' /proc/cpuinfo 2>/dev/null || printf unavailable)"
emit "cpu_logical_count: $(getconf _NPROCESSORS_ONLN 2>/dev/null || grep -c '^processor' /proc/cpuinfo 2>/dev/null || printf unknown)"
emit "cpu_flags: $(grep -m1 '^flags' /proc/cpuinfo 2>/dev/null | sed 's/^flags[[:space:]]*: //' || printf unavailable)"
emit "cpu_flag_checks:"
for f in lm sse2 ssse3 sse4_1 sse4_2 avx avx2 popcnt cx16 vmx; do
  emit "  $f: $(flag_state "$f")"
done
emit ""
emit "## Memory and swap"
emit "memory_mb:"
if have free; then
  free -m 2>/dev/null | emit_block || true
fi
if [ -r /proc/meminfo ]; then
  grep -E '^(MemTotal|MemAvailable|SwapTotal|SwapFree|HugePages_Total):' /proc/meminfo | emit_block || true
fi
if [ -r /proc/swaps ]; then
  emit "swaps:"
  emit_block < /proc/swaps
fi
emit ""
emit "## Storage"
if have lsblk; then
  emit "block_devices:"
  { lsblk -b -o NAME,TYPE,SIZE,LOG-SEC,PHY-SEC,ROTA,MODEL 2>/dev/null || lsblk 2>/dev/null; } | emit_block || true
else
  emit "lsblk: unavailable"
fi
if have df; then
  emit "root_filesystem:"
  df -B1 / 2>/dev/null | emit_block || true
fi
emit "smart_status: skipped (read-only script; SMART needs root/smartctl and must be run explicitly if desired)"
if [ "$(id -u)" -eq 0 ] && have smartctl; then
  for disk in /dev/sd? /dev/hd? /dev/nvme?n1; do
    [ -b "$disk" ] || continue
    emit "smartctl_read_only: $disk (run manually: smartctl -a $disk)"
  done
else
  emit "smartctl_note: not run (root=$( [ "$(id -u)" -eq 0 ] && printf yes || printf no ), smartctl=$(have smartctl && printf installed || printf missing))"
fi
emit ""
emit "## Network and graphics adapters"
if have lspci; then
  emit "pci_adapters:"
  lspci -nn 2>/dev/null | grep -Ei 'ethernet|network|vga|display' | emit_block || emit "  no matching PCI adapters reported"
else
  emit "lspci: unavailable"
fi
if have ip; then
  emit "network_links:"
  ip -brief link 2>/dev/null | emit_block || true
else
  emit "ip: unavailable"
fi
emit ""
emit "## Runtime tooling present (informational)"
for tool in docker podman python3 node sudo smartctl dmidecode; do
  if have "$tool"; then
    case "$tool" in
      docker) emit "$tool: $(docker --version 2>/dev/null || printf present)" ;;
      python3) emit "$tool: $(python3 --version 2>&1 || printf present)" ;;
      node) emit "$tool: $(node --version 2>&1 || printf present)" ;;
      *) emit "$tool: present" ;;
    esac
  else
    emit "$tool: absent"
  fi
done
if have dmidecode && [ "$(id -u)" -eq 0 ]; then
  emit "dmidecode_memory:"
  dmidecode -t memory 2>/dev/null | grep -E 'Size:|Speed:|Type:|Manufacturer:|Part Number:' | emit_block || true
fi

if [ -n "$OUT" ]; then
  echo "Wrote $OUT"
fi

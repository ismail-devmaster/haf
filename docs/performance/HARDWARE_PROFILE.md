# Domolux Target Hardware Profile

Status: **Partially blocked**. The reported target is an HP Compaq dc5100,
but no session had access to that machine. Everything in the "Target" section
is therefore reported/specification data, not a fresh measurement. The "Dev
host" section is measured, but only to validate the discovery tooling.

Labels used in this directory: **Measured** (captured in this session),
**Estimated** (reasoned budget, not measured), **User-reported** (provided by
the requester, not verified), **Blocked** (requires target access), and
**Incompatible** (contradicts documented requirements).

## 1. Reported target

| Item      | Value                                | Status        | Notes                                                                 |
| --------- | ------------------------------------ | ------------- | --------------------------------------------------------------------- |
| System    | HP Compaq dc5100                     | User-reported | Exact sub-model, BIOS version, chipset and PSU health unknown.        |
| CPU       | Intel Pentium 4 630 (3.0 GHz)        | User-reported | Verify exact model, stepping, microcode and CPU flags on the target.  |
| CPU cores | 1 core / 2 threads (Hyper-Threading) | Spec/expected | Not measured on target.                                               |
| RAM       | 1 GB                                 | User-reported | Verify `MemTotal` (marketing GB vs MiB and firmware/GPU reservation). |
| Storage   | 80 GB HDD                            | User-reported | HDD interface, health/SMART, sector size and I/O speed unknown.       |
| Network   | Unknown                              | Blocked       | Onboard NIC model/link speed must be checked on target.               |
| Firmware  | Legacy BIOS expected                 | Expected      | dc5100-era platform predates UEFI; verify `/sys/firmware/efi` absent. |
| GPU       | Onboard/integrated, unknown          | Blocked       | Shared memory reservation can reduce usable RAM.                      |

### Documented CPU characteristics (Pentium 4 630)

These are architecture/vendor specifications, **not target measurements**.
Run `scripts/performance/hardware-discover.sh` on the target to confirm.

- 90 nm Prescott 2M, 3.0 GHz, 2 MB L2 cache, 800 MT/s FSB.
- 1 physical core with 2 logical threads (Hyper-Threading).
- 64-bit capable (Intel 64 / EM64T) and NX/XD bit.
- SSE, SSE2, SSE3; expected to lack SSSE3, SSE4.1, SSE4.2, AVX, AVX2, POPCNT,
  and to lack VT-x (hardware virtualization). CMPXCHG16B should also be
  verified on target; do not assume it is present.
- Practical consequence: modern x86-64-v2/v3 prebuilt userspaces may fail
  with illegal-instruction errors. A legacy-compatible 64-bit Linux userspace
  and container image must be proven on this CPU, not assumed.

### What must be verified on the physical target

Run the read-only script (no writes, no install):

```bash
bash scripts/performance/hardware-discover.sh --out /tmp/dc5100-hardware.txt
```

It captures OS/kernel, UEFI vs legacy boot, DMI model/BIOS, CPU model and
flags (`lm`, `sse2`, `ssse3`, `sse4_1`, `sse4_2`, `avx`, `avx2`, `popcnt`,
`cx16`, `vmx`), memory/swap, block devices/logical sector size, filesystem
free space, PCI adapters and available tooling. It does not modify firmware,
disks, or the installed OS.

## 2. Development host (Measured, format validation only — NOT target)

Captured 2026-12-24 on the session laptop with
`scripts/performance/hardware-discover.sh`; full output was saved at
`/tmp/opencode/perf/devhost-hardware.txt`.

| Item          | Measured value                                                                                 |
| ------------- | ---------------------------------------------------------------------------------------------- |
| OS / kernel   | Kali GNU/Linux Rolling 2026.2; `6.19.14+kali-amd64` x86_64                                     |
| System        | Dell Inc. Vostro 15-3568; BIOS 01.00.01 (2016-08-03)                                           |
| Boot mode     | Legacy BIOS/CSM (`/sys/firmware/efi` absent)                                                   |
| CPU           | Intel Core i3-6100U @ 2.30 GHz; 2 cores / 4 threads; VT-x present                              |
| CPU flags     | `lm`, `sse2`, `ssse3`, `sse4_1`, `sse4_2`, `avx`, `avx2`, `popcnt`, `cx16`, `vmx` all present  |
| RAM / swap    | 7,917,012 kB (~7.55 GiB) total; ~3.1 GiB available; 8,167,420 kB swap (~7.79 GiB)              |
| Storage       | Kingston SA400S37240G, 240,057,409,536 bytes, 512-byte logical/physical sectors; root 85% used |
| GPU / network | Intel HD 520; Qualcomm QCA9377 Wi-Fi; Realtek RTL8111/8168/8211/8411 Ethernet                  |
| Tooling       | Docker 28.5.2; Python 3.14.7; Node v22.23.2; `smartctl` absent                                 |

This host has 4 logical CPUs, ~7.7 GiB RAM, an SSD, and x86-64-v2+ flags. Its
timings in `BACKEND_BASELINE.md` and `FRONTEND_BASELINE.md` must **not** be
presented as dc5100 performance. They overstate target capability
substantially.

## 3. Target risk register

| Risk                             | Why it matters                                                           | Status / next check                                            |
| -------------------------------- | ------------------------------------------------------------------------ | -------------------------------------------------------------- |
| Legacy BIOS vs UEFI-only HAOS    | Official HAOS mini-PC install requires UEFI boot mode.                   | **Incompatible** with official HAOS path.                      |
| 1 GB RAM                         | Official VM minimum is 2 GB; Supervisor/Apps add overhead.               | **Below documented minimum**; Container path must be measured. |
| Old x86-64 CPU without x86-64-v2 | Modern distro/container images may use unsupported instructions.         | **Blocked**; verify flags and test image startup on target.    |
| 80 GB spinning HDD               | Slow random I/O; SQLite commits/recorder writes can stall; wear/failure. | **Blocked**; inspect SMART/IO and enable recorder tuning.      |
| No hardware virtualization       | VMs would be very slow/unsupported without VT-x.                         | **Incompatible** for VM-assisted HAOS.                         |
| Thermal/PSU/CMOS age             | 20-year-old hardware may throttle or fail under sustained load.          | **Blocked**; observe temperatures, uptime and SMART.           |
| Integrated GPU shared memory     | Can reserve RAM from the 1 GB total.                                     | **Blocked**; verify `MemTotal` and BIOS shared-memory setting. |

## 4. Conclusion

The target profile is below the official Home Assistant OS hardware baseline:
legacy BIOS, 1 GB RAM, and an old single-core 64-bit CPU. A physical pass with
the discovery script and a Container smoke test is required before making any
viability claim. See `HARDWARE_FEASIBILITY.md` and `COMPATIBILITY_MATRIX.md`.

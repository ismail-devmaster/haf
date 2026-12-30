# Domolux Hardware Feasibility — HP Compaq dc5100

Date: 2026-12-24
Target (user-reported): HP Compaq dc5100, Pentium 4 630, 1 GB RAM, 80 GB HDD,
legacy hardware.

## Verdict

| Path                                         | Verdict                             | Basis                                                                                                              |
| -------------------------------------------- | ----------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| Official Home Assistant OS (generic x86-64)  | **Incompatible**                    | Official HAOS requires UEFI boot; target is legacy BIOS. 1 GB RAM is below the documented 2 GB VM minimum.         |
| HAOS in a VM on the dc5100                   | **Incompatible**                    | Same RAM/UEFI requirements, plus the Pentium 4 630 has no VT-x; no hypervisor path is viable.                      |
| HA Supervised on generic Linux               | **Not recommended / blocked**       | Supervisor stack expects a supported Debian/UEFI environment and adds memory/CPU overhead the target cannot spare. |
| **HA Container on lightweight 64-bit Linux** | **Primary candidate — conditional** | Docker Engine >=23.0.0; no Supervisor/Apps; still must pass target CPU/RAM/disk smoke and stability tests.         |
| HA Core in a Python venv                     | **Conditional fallback**            | Same Core requirements (Python >=3.14.2), but you own OS/Python updates and native builds; not easier on this CPU. |

**Bottom line:** Do not attempt or claim official HAOS support on this machine.
The only plausible software path is Home Assistant Container (Core only, no
Apps) on a lightweight 64-bit legacy-BIOS Linux, provided the physical target
passes the acceptance checks below. Domolux itself is a custom integration
loaded from `config/custom_components/domolux_roles`; its frontend assets are
static JS served by HA and executed in the client browser, so it does not add
server-side browser rendering.

## Evidence and source constraints

Retrieved 2026-12-24:

- Official Mini PC / HAOS requirements:
  <https://www.home-assistant.io/installation/mini-pc/>
  - Requires 64-bit CPU **and UEFI boot**; BIOS preparation says choose UEFI,
    not Legacy/CSM.
  - Requires drive >= 32 GB with 512-byte logical sectors (512n/512e).
- Official Linux / Container documentation:
  <https://www.home-assistant.io/installation/linux/>
  - Container prerequisites: Docker Engine >= 23.0.0; Docker Desktop unsupported.
  - Does **not** support Apps; Supervisor-managed apps are unavailable.
  - VM (HAOS) minimum: 2 GB RAM, 2 vCPUs (and UEFI).
  - Recommends `stop_grace_period: 60s` (or `--stop-timeout 60`) to allow clean
    SQLite/database shutdown.
  - Container image uses jemalloc by default; `DISABLE_JEMALLOC` exists for
    page-size incompatibilities (e.g. some ARM64 systems).
- HA Core `2026.12.3` `pyproject.toml`: `requires-python = ">=3.14.2"`.
- HAOS `dev` generic x86-64 defconfig: GRUB EFI targets only
  (`BR2_TARGET_GRUB2_I386_EFI=y`, `X86_64_EFI=y`), confirming no legacy-BIOS
  boot path in the official image.

## Why official HAOS is incompatible

1. **Boot firmware:** dc5100-era hardware uses legacy BIOS/CSM, not UEFI.
   The official generic x86-64 image builds EFI GRUB only; the installer
   documentation explicitly requires UEFI boot. Secure Boot/UEFI settings do
   not exist on this machine.
2. **Memory:** The documented VM baseline is 2 GB. Expect roughly 850–980 MiB
   usable from a reported 1 GB after firmware/integrated-GPU reservation
   (estimated; verify `MemTotal`). HAOS + Supervisor + Apps on 1 GB is below
   the published minimum and would be swap-thrashing on a spinning HDD.
3. **CPU generation:** A 2005 Pentium 4 630 lacks SSSE3/SSE4/AVX and likely
   lacks x86-64-v2 features such as POPCNT/CMPXCHG16B. Even before RAM, modern
   prebuilt OS/userland assumptions must be tested.

Do not build a custom HAOS image, modify target firmware, or claim official
support as part of this work.

## Primary candidate: HA Container on legacy BIOS

### Prerequisites to prove on the physical target

1. 64-bit capability (`lm` flag present) and a Linux kernel that boots on the
   Pentium 4 630 in legacy BIOS mode. Use a lightweight 64-bit distribution
   that still targets baseline x86-64; verify its userspace itself runs on the
   target (some modern builds require x86-64-v2).
2. At least Docker Engine 23.0.0 (or another OCI runtime) with Compose v2.
3. Usable RAM verified via `/proc/meminfo`; add swap only as a safety net, not
   as a performance strategy (swap on HDD is very slow).
4. A clean 64-bit container image smoke test:
   - Pull/run the Home Assistant Container image and confirm Python starts
     without `Illegal instruction`/jemalloc errors.
   - Confirm port 8123 is reachable and the UI loads.
   - Copy `custom_components/domolux_roles` (including its built `frontend/`)
     into `config/custom_components/`, start HA, add the Domolux Roles
     integration, and verify permissions, dashboards, Arabic/English and RTL
     views from a modern browser client.
5. Storage health/space check:
   - `lsblk -o NAME,SIZE,LOG-SEC,PHY-SEC,ROTA,MODEL` (verify 512-byte logical
     sectors; 80 GB is ample for OS + HA + data if kept below ~75% used).
   - SMART if `smartctl` is available and the user authorizes it; monitor old
     HDD reliability.
   - Put Docker data/config on the HDD unless a better disk exists; avoid
     heavy recorder retention.

### Proposed acceptance criteria (not measured yet)

These thresholds are proposed engineering gates for the physical target, not
claims about measured performance:

- No OOM kills and no sustained swap-in/out during a 24-hour idle + normal-use
  soak.
- HA Core reaches ready state within 5 minutes cold boot on the HDD (target to
  refine after first boot).
- Steady-state HA container RSS <= 512 MiB, host `MemAvailable` >= 200 MiB at
  idle, and UI remains usable with 1–2 concurrent browser clients.
- Recorder database and logs stay within disk budget; no corrupt-shutdown
  warnings after `docker compose stop`.
- Domolux permission checks, view redaction, real-time WebSocket updates,
  Arabic/English and RTL all work with no feature removal.

If any gate fails, record the actual limiting factor (CPU instruction fault,
RAM/OOM, disk I/O latency, or integration load) and recommend a hardware
upgrade (minimum: 2 GB RAM, SSD, x86-64-v2 CPU with UEFI for official HAOS)
instead of claiming feasibility.

## Performance expectations and limits

- `BACKEND_BASELINE.md` improvements are measured on the dev laptop with
  synthetic repository stubs. They prove the algorithmic hotspot reduction in
  Domolux code (per-request cache reuse and batched redaction) and are valid
  unit/synthetic evidence, but target wall-clock numbers remain **blocked**.
- `FRONTEND_BASELINE.md` frontend changes reduce panel rerenders/duplicate
  fetches and add reduced-transparency/reduced-motion CSS support. Browser
  FPS/LCP on low-end clients remains **not measured**.
- On the dc5100, Python startup, SQLite writes and integration imports on a
  single-core P4 and spinning HDD will dominate perceived performance. Keep
  integrations minimal (no `default_config` bulk load unless needed), trim
  recorder retention, avoid Apps/Supervisor overhead, and keep client rendering
  on modern devices (the table/phone browser, not the server).

## Blocked items

- Physical hardware capture (`hardware-discover.sh` output, `MemTotal`,
  CPU flags, BIOS, SMART, NIC) — **Blocked: no target access**.
- HA Container boot/RSS/CPU/latency/stability on dc5100 — **Blocked**.
- Official HAOS boot/install test on dc5100 — **Blocked and expected
  incompatible** (UEFI-only image, 1 GB RAM); do not run destructively.
- Real browser/tablet profiling — **Blocked** (no staging HA/device session).

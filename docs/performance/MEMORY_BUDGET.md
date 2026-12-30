# Memory Budget — HP Compaq dc5100 (1 GB RAM)

Status: **Estimated / blocked on target measurement**. All numbers below are
engineering budget ranges to guide validation; none were measured on the
physical dc5100. Only the development-host hardware capture is measured, and it
is not comparable (7.7 GiB RAM).

## Accounting basis

- Installed/reported RAM: 1 GB. Treat as either 1024 MiB or 1000 MB until the
  target confirms `MemTotal` in `/proc/meminfo` (marketing vs binary units).
- Firmware, kernel image, memory map holes and integrated-GPU shared memory can
  reduce usable `MemTotal`. Assume **832–960 MiB usable** (1024 MiB minus
  64–192 MiB reserve); verify on target.
- Use `MemAvailable` (not raw `MemFree`) for headroom decisions, because page
  cache is reclaimable but kernel/Docker/Python anonymous memory is not.
- Container RSS/`docker stats` can double-count shared pages. Prefer host
  `MemAvailable` plus per-process RSS/PSS for trends.
- Frontend JavaScript executes in the **client browser**, not on the HA server.
  Client RAM does not consume the dc5100 budget.

## Estimated software budgets (MiB)

### Scenario A — minimal HA Container (no Supervisor, no Apps)

| Component                                                          |     Low | Typical |    High | Basis / notes                                                              |
| ------------------------------------------------------------------ | ------: | ------: | ------: | -------------------------------------------------------------------------- |
| Headless 64-bit Linux userspace (systemd, sshd, journald capped)   |      80 |     110 |     160 | Estimated; depends on distro and services disabled.                        |
| Docker Engine + containerd + networking/storage shim               |      60 |      90 |     120 | Estimated; no Desktop, log rotation enabled.                               |
| HA Core container (Python, HTTP/frontend/websocket, minimal setup) |     220 |     320 |     420 | Estimated; official VM baseline is 2 GB, container removes Supervisor.     |
| Domolux custom integration in-process state                        |      20 |      35 |      60 | Estimated; small Python objects; frontend assets are static files.         |
| Transient headroom (startup/update spikes, caches, page cache)     |     100 |     140 |     200 | Needed to avoid OOM/swap thrash.                                           |
| **Software total**                                                 | **480** | **695** | **960** | Midpoint ~0.68 GiB of 1 GiB; high end exceeds usable memory after reserve. |

**Assessment:** Minimal Container might fit at idle **only if** the low/target
range holds and recorder history is trimmed. It is close to the ceiling; any
memory leak, bulk integration load, or software update spike can trigger swap
or OOM killer. This must be proven on target, not assumed.

### Scenario B — Container with standard history/recorder and a few integrations

| Component                                                   |     Low |    Typ. |     High | Basis                                                            |
| ----------------------------------------------------------- | ------: | ------: | -------: | ---------------------------------------------------------------- |
| Linux + Docker                                              |     140 |     200 |      280 | Estimated                                                        |
| HA Core + recorder/history/logbook + 2–4 extra integrations |     300 |     410 |      520 | Estimated; DB cache/queues and integration libraries add memory. |
| Domolux integration                                         |      20 |      35 |       60 | Estimated                                                        |
| Headroom                                                    |     100 |     140 |      200 | Estimated                                                        |
| **Software total**                                          | **560** | **785** | **1060** | High end exceeds ~1 GiB; swap/OOM risk is high.                  |

### Scenario C — Container plus separate auxiliary service

A helper process required by some installations (for example an MQTT broker or
device bridge running outside HA) can add roughly **40–200 MiB** each. On 1 GB
this pushes even a lean setup near or past the usable ceiling. Avoid auxiliary
services unless proven necessary; if the user relies on HA Apps, the Container
path cannot replace them.

## Budget rules for this target

1. Do not use `default_config:` wholesale unless measured necessary; load only
   required components (`homeassistant`, `http`, `frontend`, plus the user's
   actual integrations and `recorder` as needed).
2. Cap recorder retention (`purge_keep_days: 7`, `auto_repack: false`) and
   exclude noisy domains/event types; keep SQLite on the HDD with clean
   shutdown (`stop_grace_period: 60s`).
3. Keep swap as a crash safety net only. Swap on a 5400/7200 rpm HDD will make
   the UI unresponsive; a small swap file may help avoid OOM during update
   peaks but is not a performance solution.
4. Cap Docker logs (`json-file`, 10 MB × 2–3 files) and journald (e.g. 50 MB)
   to protect the 80 GB disk.
5. Add no Supervisor, no Apps, no extra bridge services in the baseline
   deployment.
6. If `MemAvailable` drops below ~150–200 MiB or OOM/swap thrash occurs in
   soak testing, treat the target as **failed/infeasible as configured** and
   record the limiting factor rather than disabling security features.

## Measurement procedure on target

```bash
# Baseline OS/Docker memory before HA starts
free -m
cat /proc/meminfo | egrep 'MemTotal|MemAvailable|SwapTotal|SwapFree'

# Start HA Container, then sample read-only (CSV; default interval 5s)
bash scripts/performance/ha-runtime-sampler.sh \
  --pid "$(docker inspect -f '{{.State.Pid}}' homeassistant)" \
  --out /tmp/opencode/perf/dc5100-soak.csv --interval 5

# Add app-level view for the container
docker stats --no-stream homeassistant
```

Report at least: idle `MemAvailable`, HA container RSS/HWM, host swap used,
OOM kills (`dmesg | grep -i oom`), and 24-hour max/median values. Label these
measured only after collection on the target.

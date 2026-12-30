# Deployment Guide — Domolux on HP Compaq dc5100 (Conditional)

Date: 2026-12-24
Status: **Target deployment not executed in this session** (no target access).
This guide is for a human operator on the physical machine. Review every
command before running; do not erase disks, flash firmware, or modify a
production HAOS install. Preserve existing config/data with backups.

Read first: `HARDWARE_FEASIBILITY.md`, `COMPATIBILITY_MATRIX.md`,
`MEMORY_BUDGET.md`, and `LOW_RESOURCE_ARCHITECTURE.md`.

## 0. Decision gate

- **Official HAOS generic x86-64 is incompatible** with the dc5100 (legacy
  BIOS; official image requires UEFI; 1 GB below 2 GB VM minimum). Do not try
  to force it.
- Proceed only with **HA Container on lightweight 64-bit legacy-BIOS Linux**
  (or HA Core venv fallback), and only if the target passes preflight and
  acceptance checks.
- If the user requires HA Apps/one-click Supervisor backups, the dc5100 is not
  a suitable target; recommend supported UEFI hardware.

## 1. Preflight on target (read-only, no changes)

```bash
# Capture hardware/firmware evidence for reports (no writes)
bash scripts/performance/hardware-discover.sh --out /tmp/dc5100-hardware.txt
cat /tmp/dc5100-hardware.txt
```

Confirm:

- `lm` CPU flag present (64-bit) and legacy BIOS boot (`/sys/firmware/efi`
  absent is expected).
- `MemTotal` / `MemAvailable` and swap (`free -m`).
- `lsblk -o NAME,SIZE,LOG-SEC,PHY-SEC,ROTA,MODEL` (capacity, 512-byte logical
  sectors; old HDD health via SMART only if authorized).
- Ethernet link (prefer wired over old Wi-Fi).
- Docker Engine >= 23.0.0 is available/installable:
  `docker --version && docker compose version`.

Stop if the chosen Linux userspace cannot boot/run on the Pentium 4 630
(x86-64-v1 compatibility) or if the HA container image faults with illegal
instruction/jemalloc errors. Record the limiting factor.

## 2. Base OS and Docker

Use a maintained lightweight 64-bit Linux distribution that still supports
baseline x86-64 and legacy BIOS. Keep it headless; disable unneeded services.
Install Docker Engine (not Docker Desktop) and Compose v2. Verify:

```bash
docker run --rm hello-world
```

The target host needs internet access for the initial image pull and updates;
LAN operation afterwards does not need cloud for Domolux.

## 3. Prepare deployment files

Templates live in `deploy/low-resource/`:

- `compose.yaml`
- `configuration.yaml.example`
- `systemd/domolux-ha.service` (optional)
- `BACKUP_ROLLBACK.md`

On the target (paths are suggestions; use the operator's chosen directory):

```bash
sudo mkdir -p /opt/domolux/config/custom_components
sudo chown -R "$USER:$USER" /opt/domolux
cp deploy/low-resource/compose.yaml /opt/domolux/compose.yaml
```

Copy the Domolux integration from a trusted checkout:

```bash
cp -a custom_components/domolux_roles /opt/domolux/config/custom_components/
```

Important: the tracked `custom_components/domolux_roles/frontend/` assets were
**not rebuilt** in this performance pass. If deploying the 2026-12-24 panel/
client source changes, run on the development machine first:

```bash
pnpm build:domolux
# verifies build and deploys assets into custom_components/domolux_roles/frontend
```

Then copy the integration directory. Do not build on the dc5100 (Node build
would be slow/impractical there).

Create `config/configuration.yaml` by **merging** the example (do not blindly
overwrite an existing config). At minimum the HA Container needs valid
`homeassistant:`, `http:`, `frontend:` and your integrations; the example
avoids `default_config:` and includes low-resource recorder/logging settings.
Keep secrets/backups private; back up first per `BACKUP_ROLLBACK.md`.

Set timezone in `compose.yaml` (e.g. `TZ=Africa/Cairo` via environment/.env)
and adjust `volumes` if config lives elsewhere.

## 4. Start and verify

```bash
cd /opt/domolux
docker compose pull
docker compose up -d
docker compose ps
docker compose logs -f --tail=200 homeassistant
```

Expected:

- Container starts without jemalloc/page-size or illegal-instruction errors.
- UI reachable at `http://<dc5100-ip>:8123` from a modern browser client.
- No SQLite corrupt-shutdown warning; `stop_grace_period: 60s` lets shutdown
  complete cleanly (`docker compose stop`).

Domolux setup in the HA UI:

1. Settings > Devices & services > Add integration > **Domolux Roles**
   (Container has no App store; do not look for it under Add-ons).
2. Verify `.storage/domolux_auth` is created after saving; admin/father roles
   work.
3. Open Domolux Roles, Domolux Dashboard, family/manage panels; verify
   permission redaction/revocation, real-time updates, Arabic/English and RTL
   from a modern browser.

## 5. Low-resource operation checks

```bash
# Host baseline
free -m
cat /proc/meminfo | egrep 'MemTotal|MemAvailable|SwapTotal|SwapFree'

# Container/resource sampling (read-only; adjust PID/interval)
bash scripts/performance/ha-runtime-sampler.sh \
  --pid "$(docker inspect -f '{{.State.Pid}}' homeassistant)" \
  --out /tmp/opencode/perf/dc5100-soak.csv --interval 5

# Disk/log health
df -h /
du -sh /opt/domolux/config /var/lib/docker
docker stats --no-stream homeassistant
dmesg | grep -i -E 'oom|out of memory' || true
```

Run at least a 24-hour soak with normal state traffic and 1–2 browser clients.
Compare against acceptance gates in `HARDWARE_FEASIBILITY.md` and record
Measured values in the reports. Watch for sustained swap-in/out, OOM kills,
UI timeouts, and HDD I/O stalls.

Tuning notes:

- Leave jemalloc enabled (HA Container default); only set
  `DISABLE_JEMALLOC: "true"` if logs show unsupported page-size error.
- Do not set a hard `mem_limit` until you have measured headroom; a too-low
  limit causes OOM kills. Example is commented in `compose.yaml`.
- Optional zram/swap: a small swap file can prevent OOM crashes but swap on an
  old HDD is very slow. If using zram, verify CPU cost on the single-core P4;
  do not enable zram/swap blindly without measuring.
- Cap logs/journald and rotate backups; keep disk usage below ~75%.
- No Supervisor, no Apps, no default_config bulk load unless required.

## 6. Backup / rollback

Follow `deploy/low-resource/BACKUP_ROLLBACK.md`. Always stop HA cleanly before
copying SQLite for a consistent backup; keep secrets encrypted/private.

## 7. What was not done here

- No files were copied to a target, no container was started on dc5100, no
  firmware/disk/OS changes were made.
- No target benchmark, memory, or stability numbers exist yet; all target
  measurements are **Blocked**.

Report results back with: `hardware-discover.sh` output, `ha-runtime-sampler.sh`
CSV, `docker stats` samples, image tag/digest, Linux distro/kernel, and any
errors. That evidence determines whether the dc5100 deployment is accepted or
which hardware upgrade is needed.

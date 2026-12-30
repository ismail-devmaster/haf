# Backup and Rollback (Low-Resource Deployment)

These are manual procedures for the target host. Nothing here runs
automatically; do not execute destructive/restore steps on production without
explicit authorization and a verified backup.

## What to back up

`./config` contains:

- `configuration.yaml` and any package/themes files,
- `.storage/` (HA auth/registries + Domolux `.storage/domolux_auth`,
  `.storage/domolux_views`, etc.),
- `custom_components/domolux_roles/` (Python integration + built frontend),
- `home-assistant_v2.db` (SQLite recorder).

Treat `./config` as sensitive: it holds authentication and household data. Do
not commit it to git or copy it to untrusted locations. Restrict permissions
(`chmod 700` on backup directory, `600` on archives) and encrypt off-host
backups if used.

## Planned backup (prefer clean SQLite snapshot)

```bash
cd /opt/domolux
mkdir -p ~/domolux-backups
chmod 700 ~/domolux-backups
STAMP=$(date -u +%Y%m%dT%H%M%SZ)

# Best for SQLite integrity: stop HA first (honors 60s grace period),
# copy config, then start again.
docker compose stop
tar -C /opt/domolux -czf "$HOME/domolux-backups/domolux-config-$STAMP.tar.gz" config
docker compose start
```

If downtime is not acceptable, copy while running and accept a less consistent
SQLite snapshot (prefer stopping or using SQLite online backup tooling when
available). Keep at least two rotating backups on different storage/media if
possible; old 80 GB HDDs can fail.

## Rollback

```bash
cd /opt/domolux
STAMP=<timestamp-of-good-backup>

# Preserve the broken state for inspection before restoring.
docker compose stop
mv config "config.failed-$STAMP"
tar -xzf "$HOME/domolux-backups/domolux-config-$STAMP.tar.gz" -C /opt/domolux
docker compose up -d
```

Verify:

- `docker compose ps` shows running,
- logs show clean startup (`docker compose logs --tail=200 homeassistant`),
- no SQLite corrupt-shutdown warning,
- Domolux panels and permissions load from a modern browser,
- config/custom integration versions match the restored backup.

## Upgrade rollback checklist

1. Capture a fresh backup before changing image tag or config.
2. Pull/start the new image; watch logs and memory (`ha-runtime-sampler.sh`).
3. If memory/CPU or compatibility fails, restore the previous known-good
   config/backup and pin/recreate the previous image tag.
4. Record image tag/commit and changes in the deployment log.

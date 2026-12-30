# Low-Resource Deployment Artifacts (HP Compaq dc5100 candidate)

These files are **templates** for the conditional HA Container path described
in `docs/performance/DEPLOYMENT_GUIDE.md`. They are not applied automatically
and nothing here claims official Home Assistant support for the dc5100.

Files:

- `compose.yaml` — Home Assistant Container (`ghcr.io/home-assistant/home-assistant:stable`),
  host network, 60 s stop grace period, log rotation, least-privilege default.
- `configuration.yaml.example` — minimal explicit config (no `default_config:`),
  recorder retention/commit tuning. Merge into an existing config; do not
  overwrite blindly.
- `systemd/domolux-ha.service` — optional boot wrapper for Docker Compose.
- `BACKUP_ROLLBACK.md` — manual backup/rollback procedure; backups contain
  secrets and household data.

Quick outline (run on the target after hardware validation, with user approval):

```bash
sudo mkdir -p /opt/domolux/config/custom_components
sudo chown -R "$USER:$USER" /opt/domolux
cp compose.yaml /opt/domolux/compose.yaml
# Copy the built integration directory from this repo:
cp -a custom_components/domolux_roles /opt/domolux/config/custom_components/
# Create/merge config/configuration.yaml from configuration.yaml.example,
# then pull and start:
cd /opt/domolux
docker compose pull
docker compose up -d
docker compose logs -f homeassistant
```

Keep existing target config/work; never erase disks or flash firmware as part
of this deployment. See the full guide for prerequisites and acceptance gates.

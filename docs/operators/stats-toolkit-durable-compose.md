# Durable Compose Operator Guide

This guide covers running BioModStack Stats Toolkit with Docker Compose (`compose.stats-toolkit.yml`), isolated state and backup volumes, optional reverse-proxy mounting, and offline backup restore verification.

## Runtime contract

- The API container runs as non-root `10001:10001` with a read-only root filesystem, all Linux capabilities dropped, and `no-new-privileges`.
- A one-shot initializer (`bms-stats-toolkit-volume-init`) validates that `/var/lib/bms-stats-toolkit` and `/var/backups/bms-stats-toolkit` are distinct mounted directories (rejecting symlinks or aliases), sets `10001:10001` and `mode 0700`, creates `.tmp` inside active state, and exits before the API starts.
- Active metadata (SQLite), analytics (DuckDB), and content-addressed artifacts live in `bms_stats_toolkit_state` (`/var/lib/bms-stats-toolkit`).
- Verified backups live in the separate volume `bms_stats_toolkit_backups` (`/var/backups/bms-stats-toolkit`).
- By default, the web UI binds to `http://127.0.0.1:18180/stats/` and the API binds to `http://127.0.0.1:18181`.
- Nginx blocks `/api/v1/admin` and all child routes (`404`) across direct and namespaced mounts; backup and reconciliation endpoints remain loopback-only.

## First boot and upgrades

From a clean checkout, run:

```bash
scripts/deploy-stats-toolkit.sh --execute
```

To target an existing Compose project or override file (for example, external volumes):

```bash
scripts/deploy-stats-toolkit.sh --execute \
  --project my-stats-toolkit \
  --compose-override path/to/volumes-override.yml
```

The script requires a clean git tree, embeds the exact 40-hex commit in `org.opencontainers.image.revision` and `BMS_STATS_BUILT_SOURCE_REVISION`, builds the images, inspects the resulting `sha256:` API image ID, renders Compose with that immutable image reference, starts with `up -d --no-build`, and verifies that `/api/v1/capabilities` reports matching `source_revision` and `image_digest`.

Check container status and health:

```bash
docker compose -f compose.stats-toolkit.yml ps -a
curl --fail --silent --show-error http://127.0.0.1:18181/health/ready
curl --fail --silent --show-error http://127.0.0.1:18180/stats/ >/dev/null
```

## Optional reverse-proxy / Tailnet mount

To expose the workbench behind a private reverse proxy such as Tailscale Serve, map the mount path to the web origin only:

```bash
tailscale serve --set-path /stats/embed http://127.0.0.1:18180
```

Do not append `/stats/` or `/api/v1/` to the upstream URL. When the proxy strips `/stats/embed`, exact `/` serves `/stats/index.html` with `Cache-Control: no-store` and no redirect, while `/api/v1/*` routes forward to the loopback API with `/api/v1/admin*` returning `404`. If your proxy forwards `/stats/embed` without stripping, Nginx also handles `/stats/embed/` and `/stats/embed/assets/` directly.

## Inspect volume separation

Verify ownership, permissions, and distinct filesystem mounts from inside the API container:

```bash
docker compose -f compose.stats-toolkit.yml exec bms-stats-toolkit-api \
  stat -c 'path=%n uid=%u gid=%g mode=%a dev=%d inode=%i' \
  /var/lib/bms-stats-toolkit /var/backups/bms-stats-toolkit
```

Both paths should report `uid=10001 gid=10001 mode=700` on distinct `(dev, inode)` identities.

## Sealed backups and restarts

Create and verify a sealed backup via the loopback API before upgrades or maintenance:

```bash
curl -fsS -X POST http://127.0.0.1:18181/api/v1/admin/backups
curl -fsS http://127.0.0.1:18181/api/v1/admin/backups/<backup_id>
```

Standard restarts and container recreations preserve both named volumes:

```bash
docker compose -f compose.stats-toolkit.yml restart bms-stats-toolkit-api
docker compose -f compose.stats-toolkit.yml up -d --force-recreate bms-stats-toolkit-api
```

Do not pass `--volumes` to `docker compose down` during routine maintenance.

## Isolated offline restore verification

Restore is offline and fail-closed. `compose.stats-toolkit.recovery-acceptance.yml` mounts the backup volume read-only into a fresh scratch volume, runs `python -m bms_stats_toolkit.restore_cli`, and boots an isolated API on a separate loopback port without touching active state.

To run an isolated end-to-end persistence and restore acceptance check against a built image:

```bash
IMAGE_ID="$(docker image inspect --format '{{.Id}}' bms-stats-toolkit-api:local)"
scripts/accept-stats-toolkit-recovery.sh --execute \
  --image "$IMAGE_ID" \
  --source-revision "$(git rev-parse HEAD)" \
  --api-port 18281 \
  --restore-port 18282
```

Both temporary Compose projects and acceptance volumes are removed automatically on exit.

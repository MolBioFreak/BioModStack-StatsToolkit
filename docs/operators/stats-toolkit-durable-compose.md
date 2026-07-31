# Stats Toolkit durable Compose operator runbook

This runbook covers the Phase 2 Development Compose contract only. It does not authorize a production or `main` deployment, a canonical live rollout, or promotion of this branch. The service remains private and loopback-only; this document contains no access material.

## Contract at a glance

- The API process always runs as `10001:10001` with a read-only root filesystem, all capabilities dropped, and `no-new-privileges`.
- A bounded one-shot service runs first as root. It opens only the two fixed mounted roots, rejects symlinks/non-directories/aliases, sets owner `10001:10001` and `mode=700`, verifies the result, and exits. It does not walk either volume or the checkout.
- Active state uses the named volume `bms_stats_toolkit_state` at `/var/lib/bms-stats-toolkit`.
- Verified backup output uses the distinct named volume `bms_stats_toolkit_backups` at `/var/backups/bms-stats-toolkit`.
- The API has only one bounded generic tmpfs, `/tmp:size=16m,mode=1777`. Database, artifact, and staging writes belong under the active state root; backup output belongs under the backup root.
- Development web is `http://127.0.0.1:18180/stats/`; Development API is `http://127.0.0.1:18181`. Port 18182 remains closed, and no SQLite or DuckDB listener exists.
- The canonical namespaced route remains `https://stats.example.ts.net/stats`. This runbook does not deploy it.

## First boot

From the reviewed checkout, render the complete contract before starting anything:

```bash
docker compose -f compose.stats-toolkit.yml config --quiet
docker compose -f compose.stats-toolkit.yml up -d --build
```

Compose creates exactly two project-scoped named volumes. The `bms-stats-toolkit-volume-init` service must complete successfully before the API is created, and the web service waits for API readiness.

Inspect the one-shot result and service health:

```bash
docker compose -f compose.stats-toolkit.yml ps -a bms-stats-toolkit-volume-init
docker compose -f compose.stats-toolkit.yml ps
docker compose -f compose.stats-toolkit.yml exec bms-stats-toolkit-api id
curl --fail --silent --show-error http://127.0.0.1:18181/health/ready
curl --fail --silent --show-error http://127.0.0.1:18180/stats/ >/dev/null
```

Expected API identity is `uid=10001` and `gid=10001`. A failed initializer is a hard stop: inspect its logs and the two volume mount definitions; do not bypass the dependency or run the API as root.

## Inspect ownership, modes, and mount separation

Read the roots from inside the non-root API container:

```bash
docker compose -f compose.stats-toolkit.yml exec bms-stats-toolkit-api \
  stat -c 'path=%n uid=%u gid=%g mode=%a dev=%d inode=%i' \
  /var/lib/bms-stats-toolkit /var/backups/bms-stats-toolkit
```

Both rows must report `uid=10001 gid=10001 mode=700`. Their `(dev,inode)` identities must not be identical.

Confirm Docker mounted two different named volumes and no host bind path:

```bash
api_id="$(docker compose -f compose.stats-toolkit.yml ps -q bms-stats-toolkit-api)"
docker inspect "$api_id" \
  --format '{{range .Mounts}}{{println .Type .Name .Destination .RW}}{{end}}'
```

Require two `volume` rows: one ending in `bms_stats_toolkit_state` for `/var/lib/bms-stats-toolkit`, and one ending in `bms_stats_toolkit_backups` for `/var/backups/bms-stats-toolkit`. Both are writable mounts, their names differ, and neither is a bind or tmpfs alias. The backup root is not a subdirectory or logical view of active state.

## Backup destination separation

Application backup operations must write only verified backup sets beneath `/var/backups/bms-stats-toolkit`. The active SQLite, DuckDB, artifacts, and workspace manifests remain beneath `/var/lib/bms-stats-toolkit`.

Do not call a copy of live SQLite/DuckDB files a backup. A valid application backup must use the service write barrier and database-specific snapshot/checkpoint procedures, emit hashes and a manifest into the distinct backup volume, and read the bytes back before reporting success. Hard links or a directory inside the active volume do not satisfy this contract.

After a backup operation, repeat the mount inspection above and verify the backup appears under the backup root while active files remain under the state root. Do not copy backup output back into active state as part of this check.

## Restart and container replacement

A process restart must preserve the named volumes:

```bash
docker compose -f compose.stats-toolkit.yml restart bms-stats-toolkit-api
```

A container replacement must also preserve them and rerun the bounded initializer before the API starts:

```bash
docker compose -f compose.stats-toolkit.yml up -d --force-recreate bms-stats-toolkit-api
```

After either operation, wait for `/health/ready`, then reload an already-recorded workspace/run through the API and compare its durable identity and stored receipt. `docker compose down` preserves named volumes by default. Never add `--volumes` during ordinary restart/replacement work.

## Recovery and restore isolation

Restore is offline, maintenance-gated, and fail-closed. It must validate a backup manifest, hashes, SQLite/DuckDB integrity, schemas, references, and required artifacts in an isolated staging root before any switch is considered.

During restore qualification, never mount the active state volume into a restore container. Create a new project-scoped scratch volume for the candidate restore, mount the backup volume read-only, and never overwrite the active root. Do not merge restored records into the live SQLite/DuckDB files. Preserve the replaced state as rollback material until an operator explicitly accepts the restored candidate.

This deployment tranche does not add or authorize a destructive restore command. Until separately reviewed restore tooling exists and passes the full recovery drill, stop after isolated validation; do not manually copy database files into `bms_stats_toolkit_state`.

## Development-only shutdown

Stop containers without removing durable data:

```bash
docker compose -f compose.stats-toolkit.yml down
```

Removing either named volume is destructive and outside routine operation. Use `down --volumes` only for an explicitly named disposable test project after confirming it is not the canonical Development project.

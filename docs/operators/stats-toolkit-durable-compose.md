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

## Existing recovered installation

On an existing host deployment use project `bms-stats-toolkit` and the installed `volumes-override.yml` and `deploy.env` alongside the release checkout. The override names the external state and backup volumes. From the clean candidate use `scripts/deploy-stats-toolkit.sh --execute --project bms-stats-toolkit --compose-override ../volumes-override.yml`; retain the inspected image and source in `deploy.env` after verification. Never start a new project or remove either volume to repair a backup. For existing installations, pass the same `-p`, `--env-file` and both `-f` files to all Compose commands below. First back up the databases; keep the previous release and image IDs for rollback.

Create a sealed backup with `POST /api/v1/admin/backups` on the loopback API. Then GET `/api/v1/admin/backups/{backup_id}` and require `status: verified` before archiving acceptance workspaces. Archive only the named fixtures using `PATCH /api/v1/workspaces/{workspace_id}` with status `archived` and their current `expected_revision`. The list still contains archived items; leave `ws_default` active.

## Private Tailnet mount

After the loopback web service has passed its local health checks, a separately
authorized ingress owner may map the browser mount to the web **origin only**:

```bash
tailscale serve --set-path /stats/embed http://127.0.0.1:18180
```

A reverse proxy forwarding `/stats/embed` to `http://127.0.0.1:18180/stats` and `/stats/assets` to `http://127.0.0.1:18180/stats/assets`. The bare upstream `/stats` redirects to `/stats/embed/`, not back into the BMS shell. Bare `/stats` on the external host belongs to BMS, not this container. Preserve the separate assets handler for the absolute Vite bundle URLs. When switching to the origin-only handler, test both the bare and slash entry and the document-relative API paths before removing redundant aliases.

The intended mapping is `/stats/embed -> http://127.0.0.1:18180`. Do not append
`/stats/`, `/api/v1/`, a collection name, or a resource path to the proxy target.
Tailscale Serve strips the configured `/stats/embed` prefix before forwarding:
an external GET or HEAD for `/stats/embed/` reaches the web origin as exact `/`,
while `/stats/embed/api/v1/workspaces` reaches it as `/api/v1/workspaces`. The
exact stripped root directly serves the immutable `/stats/index.html` entry with
`Cache-Control: no-store`, ETags disabled, and no redirect or `Location` header,
so the browser remains inside the external mount. POST at exact `/` is denied,
and no other root-relative static path is exposed; local `/stats/` still serves the standalone workbench.

Origin-only routing preserves dynamic collection and resource-ID suffixes such
as `/api/v1/workspaces`, `/api/v1/runs/{run_id}`, and
`/api/v1/datasets/{version_id}/preview`; fixed backend-path mappings can collapse
or duplicate those suffixes. The web proxy accepts the non-administrative portion
of the complete versioned API namespace directly and beneath both `/stats/` and
the origin-preserving `/stats/embed/` mount. It returns `404` at Nginx for the
exact `/api/v1/admin` namespace and every child under that namespace across all
three paths; administrative backup and reconciliation operations remain
available only through the loopback API and its private-client boundary. Nginx
matches the normalized URI, so decoded percent escapes, merged adjacent slashes,
resolved dot segments, and query-bearing variants cannot evade that denial.
Health remains limited to the exact `live` and `ready` routes, and arbitrary
`/api/` paths are not proxied. Exercise the fail-closed matrix without touching
a live ingress or API by running:

```bash
tests/deployment/test_nginx_private_admin_smoke.py
```

The probe creates only disposable, isolated Nginx containers and removes them in
a `finally` path. It proves stripped-root GET and HEAD return the toolkit entry
without a `Location`, stripped-root POST is denied, root-relative static paths
remain closed, and stripped API suffixes still reach the API. It also covers GET
and POST for reconcile, backups, exact and trailing-slash namespaces, queries,
duplicate slashes, percent escapes, and dot-segment normalization; no denied
request reaches the upstream stub while ordinary durable, health, static, and
1 MiB-bound behavior remains.

This command is documentation, not deployment authorization. Snapshot and
preserve unrelated Serve handlers, keep Funnel/public exposure disabled, and
verify the HTML, immutable assets, both health routes, and representative GET
and POST durable API paths from the genuine private URL after an authorized
mapping change.

## First boot

From the reviewed checkout, use the deployment tool. It refuses a dirty tree,
resolves the exact commit, passes it as a Docker build argument, and embeds it
as both the immutable `org.opencontainers.image.revision` OCI label and
`BMS_STATS_BUILT_SOURCE_REVISION` image environment value. The application
fails before opening durable stores unless the operator-supplied source receipt
exactly matches that image-built value.

```bash
scripts/deploy-stats-toolkit.sh --execute
```

The tool builds before inspecting the API image ID, validates exact lowercase
`sha256:` plus 64-hex form, switches Compose from its mutable build tag to that
exact ID, renders, and starts with `up -d --no-build`. After start it inspects
the running container's `.Image` and requires it to equal the inspected ID. It
then requires `/api/v1/capabilities` to report the same source revision and
image ID. No Docker socket is mounted into the application. Values such as
`not-a-commit`, `latest`, uppercase hex, short values, whitespace-padded values,
a source-revision spoof, a moved tag, or a different running image fail closed.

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

For manual follow-up Compose operations, resolve the same clean commit and
re-inspect the same local image ID into `BMS_STATS_SOURCE_REVISION`,
`BMS_STATS_IMAGE_DIGEST`, and `BMS_STATS_IMAGE_REFERENCE`. Missing or changed
receipts are a hard stop, not a reason to substitute a tag. Prefer rerunning the
deployment tool for a new build-and-start cycle.

A container replacement must also preserve them and rerun the bounded initializer before the API starts:

```bash
docker compose -f compose.stats-toolkit.yml up -d --force-recreate bms-stats-toolkit-api
```

After either operation, wait for `/health/ready`, then reload an already-recorded workspace/run through the API and compare its durable identity and stored receipt. `docker compose down` preserves named volumes by default. Never add `--volumes` during ordinary restart/replacement work.

## Recovery and restore isolation

Restore is offline, maintenance-gated, and fail-closed. It must validate a backup manifest, hashes, SQLite/DuckDB integrity, schemas, references, and required artifacts in an isolated staging root before any switch is considered.

During restore qualification, never mount the active state volume into a restore container. The bounded offline restore CLI and recovery Compose overlay create a new project-scoped scratch volume for the candidate restore, mount the backup volume read-only, and never overwrite the active root. They do not merge restored records into the live SQLite/DuckDB files. Preserve the active state as rollback material until an operator separately reviews and authorizes a cutover.

Run the destructive acceptance drill only against disposable noncanonical ports.
It force-replaces an isolated API container, verifies persisted state, creates a
sealed backup, restores into a fresh volume with networking disabled, serves
that restored volume on a second loopback port, verifies the marker, and removes
both isolated projects and all their volumes on success or failure:

```bash
source_revision="$(git rev-parse --verify HEAD^{commit})"
image_id="$(docker image inspect --format '{{.Id}}' bms-stats-toolkit-api:local)"
scripts/accept-stats-toolkit-recovery.sh --execute \
  --image "$image_id" --source-revision "$source_revision" \
  --api-port 49181 --restore-port 49182
```

Do not use ports `18180` or `18181`, the canonical Compose project, or a
Production volume for this drill. Successful isolated restore qualification is
not authority to replace active state; no active-volume cutover command is
provided.

## Development-only shutdown

Stop containers without removing durable data:

```bash
docker compose -f compose.stats-toolkit.yml down
```

Removing either named volume is destructive and outside routine operation. Use `down --volumes` only for an explicitly named disposable test project after confirming it is not the canonical Development project.

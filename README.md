# BioModStack Stats Toolkit

A standalone, agent-callable service for runtime status, versioned capability discovery, and retained generic statistical kernels.

## Contract

Discovery and execution entry points are listed below. The durable API also owns workspaces, datasets, runs and artifacts; `/openapi.json` on the loopback API lists the complete contract.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health/live` | Report process liveness. |
| `GET` | `/health/ready` | Report readiness and every declared external dependency check. |
| `GET` | `/api/v1/capabilities` | Return discovery metadata from the explicit versioned capability registry. |
| `GET` | `/api/v1/tools` | List retained tools with contract and execution URLs. |
| `GET` | `/api/v1/tools/{tool_id}` | Return the tool's JSON request schema and executable example. |
| `POST` | `/api/v1/tools/{tool_id}/execute` | Execute an allowlisted tool with a JSON object body. |

Only explicitly registered generic statistical tools are executable. Unknown IDs, platform capabilities, and registry-only entries return 404. Scientific input errors return HTTP 422 with an actionable `detail` message.

Execution requests are bounded to 1 MiB, 10,000 values per vector, 5,000 response-surface rows, and eight response-surface factors.

### Agent/terminal use

The API binds to localhost by default, so Hermes or a local Codex terminal can discover and invoke it with ordinary HTTP:

```bash
# Discover tool IDs and their machine-readable contract/execution URLs.
curl -sS http://127.0.0.1:18181/api/v1/tools | python -m json.tool

# Fetch the exact schema and an executable example.
curl -sS http://127.0.0.1:18181/api/v1/tools/inference.one_sample_t | python -m json.tool

# Execute with plain JSON.
curl -sS \
  -H 'Content-Type: application/json' \
  -d '{"values":[9,10,11,12],"population_mean":10,"alpha":0.05}' \
  http://127.0.0.1:18181/api/v1/tools/inference.one_sample_t/execute \
  | python -m json.tool
```

The durable deployment checks SQLite, DuckDB, artifact storage, startup reconciliation and the tool registry. `/health/ready` returns 503 if a check fails. Use `/health/live` for process liveness only.

### Stdio MCP

Start the canonical API owner on its fixed loopback origin before launching MCP:

```bash
BMS_STATS_STATE_ROOT=/var/lib/bms-stats-toolkit \
BMS_STATS_BACKUP_ROOT=/var/backups/bms-stats-toolkit \
.venv/bin/uvicorn --app-dir src bms_stats_toolkit.app:app \
  --host 127.0.0.1 --port 18181
```

Then launch the bounded stdio adapter against that exact origin:

```bash
BMS_STATS_API_BASE_URL=http://127.0.0.1:18181 \
PYTHONPATH=src python -m bms_stats_toolkit.mcp
```

Installed packages also provide `bms-stats-mcp`. The adapter is a bounded client of the canonical API: it forwards only fixed `/api/v1/` operations and does not open the durable stores itself. It communicates only through newline-delimited UTF-8 JSON-RPC on stdin/stdout, starts no listener, and requires no additional Compose port. The configured API origin must be plain HTTP on literal loopback (`127.0.0.1` or `::1`); callers cannot supply an origin or arbitrary route. The client disables environment proxies and rejects redirects so the effective destination remains the configured loopback owner.

### Portable workspaces

Export creates a deterministic immutable bundle artifact and returns its durable receipt. Download the receipt's `artifact_id` through `GET /api/v1/artifacts/{artifact_id}`. The equivalent MCP operation is `stats_export_workspace`.

```bash
curl -sS -X POST -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:18181/api/v1/workspaces/ws_default/export
```

Import accepts bundle bytes only—never a caller-controlled host path—and requires an idempotency key. The service validates archive structure, member bounds, canonical manifest, hashes, immutable artifacts, relation receipts, and collisions before publication. Reusing a key is safe only for the exact same verified bundle.

```bash
curl -sS -X POST \
  -H 'Content-Type: application/vnd.bms-stats-workspace' \
  -H 'Idempotency-Key: operator-selected-stable-key' \
  --data-binary @workspace.bmsstats \
  http://127.0.0.1:18181/api/v1/workspaces/import
```

## Local development

### API

```bash
python3.12 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock
.venv/bin/uvicorn --app-dir src bms_stats_toolkit.app:app --host 127.0.0.1 --port 18181
```

`requirements-runtime.lock` and `requirements-dev.lock` are the committed, hash-verified install inputs. `uv.lock` is tracked; the API image and CI install from the two requirements locks. The web image uses `ui/package-lock.json`.

### UI

```bash
cd ui
npm ci
npm run dev
```

The browser workbench discovers the executable tool catalog, per-tool request schemas, examples, and execution URLs at runtime. The catalog contains 21 tools. Open a tool to see its current schema and example. CSV/TSV import is available for inference, regression, quality, and response-surface data; the imported values are converted into the same validated JSON request used by programmatic clients.

Completed analyses render tool-specific scientific views rather than a generic response card: sample distributions and paired changes, regression fit and residual diagnostics, individuals/control and capability views, DOE run matrices and factor space, and two-factor response-surface maps with fit, residual, and coefficient diagnostics. Users can download the plotted analysis table as CSV plus the exact request and result as JSON. Advanced JSON and the exact request schema remain available as explicit disclosure panels. Validation and scientific errors are displayed from the API's structured `detail`; the browser invokes the registered API kernels and does not implement a second set of statistical algorithms.

The browser uses document-relative, same-origin URLs so the same bundle works at `/stats/` locally and through a namespaced Tailnet mount. The Vite development server and production web container expose exact health aliases plus the complete bounded, non-administrative `/api/v1/` namespace needed by durable workspaces, datasets, runs, artifacts, portable bundles, and tools. Nginx returns `404` for `/api/v1/admin` and its children across the direct and both namespaced web paths; backup and reconciliation administration remains loopback-only. The web container does not support a cross-origin browser API override, an arbitrary `/api/` proxy, or a caller-selected upstream.

## Validation

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/pip-audit --strict
npm --prefix ui ci
npm --prefix ui run build
# After building the candidate API image, validate with its real identity:
export BMS_STATS_SOURCE_REVISION="$(git rev-parse HEAD)"
export BMS_STATS_IMAGE_DIGEST="$(docker image inspect --format '{{.Id}}' bms-stats-toolkit-api:local)"
docker compose -f compose.stats-toolkit.yml config --quiet
```

## Containers

```bash
scripts/deploy-stats-toolkit.sh --execute
```

The tool refuses dirty source, embeds the exact commit in immutable image
metadata, starts the exact inspected lowercase `sha256:` image ID without a
second build, and compares the running container and API-reported deployment
identity. The API receives no container-engine control endpoint.

The full validated identity and replacement/recovery procedure is documented
in `docs/operators/stats-toolkit-durable-compose.md`.

The web surface is available at `http://127.0.0.1:18180/stats/`; the API listens on `http://127.0.0.1:18181`. Port `18182` remains closed. For the private origin-only Tailnet mount, Tailscale strips its configured prefix before proxying; exact origin `/` therefore serves `/stats/index.html` directly without redirecting outside that mount, while all non-root static and privileged API boundaries remain explicit. The API keeps its root filesystem read-only and runs as `10001:10001`; a bounded one-shot initializer owns the separate active-state and backup named-volume roots before the API starts.

See [the durable Compose operator runbook](docs/operators/stats-toolkit-durable-compose.md) for first boot, ownership and mount inspection, backup separation, restart/container-replacement checks, and isolated recovery rules. This Phase 2 deployment contract is Development-only and does not authorize a production or `main` deployment.

## Extracted generic numerical kernels

The original release introduced these presentation-free numerical kernels under `src/bms_stats_toolkit/tools/`:

- individuals control limits and capability indices;
- one-sample, Welch, and paired t-tests with explicit effect sizes;
- simple ordinary least squares;
- full/fractional factorial, central-composite, Box–Behnken, and Plackett–Burman generation;
- quadratic response-surface fitting.

These retained kernels are public Python callables behind an allowlisted, stateless JSON execution route. They add no persistence owner or domain-specific application workflow.

Frozen generic numerical references live under `tests/fixtures/legacy/`. They are marked `characterized_extracted_kernel`, record their immutable source commit/router fingerprint and extracted module/test provenance, are excluded from runtime package data, and contain neither executable routes nor API response contracts.

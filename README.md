# BioModStack Stats Toolkit

A standalone, durable statistical analysis service and web workbench for scientific data. It exposes 34 validated statistical tools across 8 families behind a versioned REST API, a stdio MCP adapter, and an interactive React + Plotly browser UI backed by SQLite, DuckDB, and content-addressed Parquet/JSON artifacts.

## Using with BioModStack

BioModStack Stats Toolkit runs standalone or as a companion add-on for [BioModStack](https://github.com/MolBioFreak/BioModStack). BioModStack connects over loopback HTTP with zero code coupling or git submodules:

- API endpoint: `BMS_STATS_TOOLKIT_URL` (BioModStack default: `http://127.0.0.1:18181`)
- Embedded UI entry: `BMS_STATS_TOOLKIT_ENTRY_URL` (BioModStack default: `http://127.0.0.1:18180/stats/`)
- Optional zero-copy Parquet sharing: set `BMS_STATS_ALLOWED_PARQUET_ROOTS` on the API and `BMS_STATS_PARQUET_ROOT_MAP` in BioModStack
- Discovery contract: `addon-manifest.json`

Start the service with `scripts/deploy-stats-toolkit.sh --execute` (or local `uvicorn`), and BioModStack detects it automatically on the default loopback ports.

## Statistical tool families (34 tools)

- **Descriptive**: `descriptive.summary`, `descriptive.hierarchical_summary`
- **Inference**: `inference.one_sample_t`, `inference.welch_t`, `inference.paired_t`, `inference.one_way_anova`, `inference.factorial_anova`, `inference.repeated_measures_anova`, `inference.adjust_p_values`, `inference.mann_whitney_u`, `inference.wilcoxon_signed_rank`, `inference.kruskal_wallis`, `inference.permutation_test`, `inference.bootstrap_interval`, `inference.binomial_exact`, `inference.two_proportion_test`, `inference.hypergeometric_enrichment`, `inference.correlation_matrix`, `inference.distribution_comparison`
- **Models**: `models.simple_ols`, `models.multiple_ols`, `models.linear_mixed_effects`, `models.robust_linear`, `models.logistic_regression`
- **Design of experiments (DOE)**: `doe.generate_design`, `doe.fit_quadratic_response_surface`
- **Quality**: `quality.individuals_limits`, `quality.individuals_capability`, `quality.process_capability`
- **Multivariate**: `multivariate.pca`, `multivariate.distance_clustering`
- **Ranking & screening**: `ranking.classification_metrics`, `ranking.pareto_front`
- **Time series**: `timeseries.convergence_diagnostics`

## API surface

The API binds to `127.0.0.1:18181` by default. `/openapi.json` publishes the complete OpenAPI schema.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health/live` | Process liveness check. |
| `GET` | `/health/ready` | Readiness check across SQLite, DuckDB, artifact storage, and the tool registry. |
| `GET` | `/api/v1/capabilities` | Service version, deployment identity, persistence status, and capability registry. |
| `GET` | `/api/v1/tools` | List all registered tools with contract and execution URLs. |
| `GET` | `/api/v1/tools/{tool_id}` | Fetch a tool JSON request schema and executable example. |
| `POST` | `/api/v1/tools/{tool_id}/execute` | Execute an allowlisted tool directly with inline JSON. |
| `GET/POST/PATCH` | `/api/v1/workspaces...` | Manage workspaces and portable workspace export/import bundles. |
| `GET/POST` | `/api/v1/datasets...` | Import Parquet/CSV/TSV/JSONL/XLSX datasets, inspect schema/preview/profile, and run immutable transforms. |
| `GET/POST` | `/api/v1/runs...` | Validate, execute, list, inspect, and rerun durable inline or dataset-backed analyses. |
| `GET` | `/api/v1/artifacts/{artifact_id}` | Download immutable SHA-256-verified request, result, or dataset artifacts. |

Only explicitly registered tools are executable; unknown tool IDs return `404` and validation or scientific input errors return `422` with a structured `detail` message.

Default bounds (configurable via `BMS_STATS_*` environment variables):
- Inline run request body: `16 MiB` (`BMS_STATS_MAX_EXECUTION_BODY_BYTES`)
- Dataset upload body: `512 MiB` (`BMS_STATS_MAX_UPLOAD_BYTES`)
- Inline vector length: `10,000` values (`BMS_STATS_MAX_VECTOR_ITEMS`)
- Columnar dataset rows: up to `5,000,000` rows (`BMS_STATS_MAX_IMPORT_ROWS`, `BMS_STATS_MAX_COLUMNAR_ROWS`)
- Response-surface fitting: up to `5,000` rows and `8` factors

### HTTP quickstart

```bash
# List all tools and their contract/execution URLs
curl -sS http://127.0.0.1:18181/api/v1/tools | python -m json.tool

# Inspect a tool schema and example request
curl -sS http://127.0.0.1:18181/api/v1/tools/inference.one_sample_t | python -m json.tool

# Execute a tool with plain JSON
curl -sS \
  -H 'Content-Type: application/json' \
  -d '{"values":[9,10,11,12],"population_mean":10,"alpha":0.05}' \
  http://127.0.0.1:18181/api/v1/tools/inference.one_sample_t/execute \
  | python -m json.tool
```

### Stdio MCP adapter

Start the API on loopback, then point the stdio MCP adapter at it:

```bash
BMS_STATS_API_BASE_URL=http://127.0.0.1:18181 \
PYTHONPATH=src python -m bms_stats_toolkit.mcp
```

Installed environments also expose the `bms-stats-mcp` console script. The adapter communicates over newline-delimited UTF-8 JSON-RPC on stdin/stdout, forwards only fixed `/api/v1/` operations to a loopback HTTP origin (`127.0.0.1` or `::1`), ignores proxy environment variables, and rejects redirects.

### Portable workspace bundles

Export produces a verified, immutable `.bmsstats` archive artifact; import accepts raw bundle bytes with an `Idempotency-Key` header and verifies all manifests, hashes, and relation receipts before publishing:

```bash
curl -sS -X POST -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:18181/api/v1/workspaces/ws_default/export

curl -sS -X POST \
  -H 'Content-Type: application/vnd.bms-stats-workspace' \
  -H 'Idempotency-Key: unique-import-key' \
  --data-binary @workspace.bmsstats \
  http://127.0.0.1:18181/api/v1/workspaces/import
```

## Local development

### API

Requires Python 3.12. `requirements-runtime.lock` and `requirements-dev.lock` are hash-verified pip lockfiles (`uv.lock` is also tracked for `uv` users).

```bash
python3.12 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock

REV="$(git rev-parse HEAD)"
BMS_STATS_STATE_ROOT=/tmp/bms-stats-state \
BMS_STATS_BACKUP_ROOT=/tmp/bms-stats-backups \
BMS_STATS_SOURCE_REVISION="$REV" \
BMS_STATS_BUILT_SOURCE_REVISION="$REV" \
BMS_STATS_IMAGE_DIGEST="sha256:$(printf '%064x' 0)" \
.venv/bin/uvicorn --app-dir src bms_stats_toolkit.app:app --host 127.0.0.1 --port 18181
```

### Web UI

```bash
cd ui
npm ci
npm run dev
```

The React + TypeScript workbench discovers the 34-tool catalog and schemas at runtime, supports guided input forms, Parquet/CSV/TSV/JSONL/XLSX dataset uploads, an interactive dataset EDA explorer (table preview, column profiling, plotting, and immutable transforms), durable workspace and run history views, and interactive Plotly visualizations with a Figure Inspector and CSV export. It uses document-relative same-origin URLs so the same build runs at `/stats/` locally or behind an embedded reverse proxy mount.

## Validation

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/pip-audit --strict
npm --prefix ui ci
npm --prefix ui test
npm --prefix ui run build
```

## Container deployment

```bash
scripts/deploy-stats-toolkit.sh --execute
```

The deployment script verifies a clean git checkout, embeds the exact commit revision into the API image, starts the exact inspected `sha256:` image ID via `compose.stats-toolkit.yml`, and confirms `/api/v1/capabilities` reports matching deployment identity. By default, the web UI listens on `http://127.0.0.1:18180/stats/` and the API on `http://127.0.0.1:18181`. Administrative endpoints (`/api/v1/admin/*`) are blocked at Nginx and remain accessible on loopback only.

See [docs/operators/stats-toolkit-durable-compose.md](docs/operators/stats-toolkit-durable-compose.md) for Compose volume isolation, reverse-proxy mounting, backups, restarts, and offline restore verification.

## License

MIT — see [LICENSE](LICENSE).

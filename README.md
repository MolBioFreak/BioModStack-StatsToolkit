# BioModStack Stats Toolkit

A standalone, agent-callable service for runtime status, versioned capability discovery, and retained generic statistical kernels.

## Contract

The public API surface is deliberately small and versioned:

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

The default deployment declares no external runtime dependencies. Readiness therefore returns an empty `dependencies` list. A deployment that supplies checks reports each check's actual result and returns HTTP 503 whenever one is not ready.

## Local development

### API

```bash
python3.12 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock
.venv/bin/uvicorn --app-dir src bms_stats_toolkit.app:app --host 127.0.0.1 --port 18181
```

`requirements-runtime.lock` and `requirements-dev.lock` are the committed, hash-verified install inputs. A local `uv.lock` is intentionally ignored and is not a build, CI, or audit input.

### UI

```bash
cd ui
npm ci
npm run dev
```

The browser workbench discovers the executable tool catalog, per-tool request schemas, examples, and execution URLs at runtime. A user can select any allowlisted tool, edit the example JSON, run the analysis, inspect the structured result, and view the exact request schema. Validation and scientific errors are displayed from the API's structured `detail`; the browser performs no duplicate statistical computation.

The browser uses relative, same-origin URLs. The Vite development server and production web container proxy `/health/*` and `/api/*` to the API; no cross-origin browser API override is supported.

## Validation

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/pip-audit --strict
npm --prefix ui ci
npm --prefix ui run build
docker compose -f compose.stats-toolkit.yml config --quiet
```

## Containers

```bash
docker compose -f compose.stats-toolkit.yml up --build
```

The web surface is available at `http://127.0.0.1:18180/stats/`; the API listens on `http://127.0.0.1:18181`.

## Extracted generic numerical kernels

Phase P1 retains only presentation-free numerical kernels under `src/bms_stats_toolkit/tools/`:

- individuals control limits and capability indices;
- one-sample, Welch, and paired t-tests with explicit effect sizes;
- simple ordinary least squares;
- full/fractional factorial, central-composite, Box–Behnken, and Plackett–Burman generation;
- quadratic response-surface fitting.

These retained kernels are public Python callables behind an allowlisted, stateless JSON execution route. They add no persistence owner or domain-specific application workflow.

Frozen generic numerical references live under `tests/fixtures/legacy/`. They are marked `characterized_extracted_kernel`, record their immutable source commit/router fingerprint and extracted module/test provenance, are excluded from runtime package data, and contain neither executable routes nor API response contracts.

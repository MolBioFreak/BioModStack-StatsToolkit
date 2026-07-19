# BioModStack Stats Toolkit

A minimal standalone platform skeleton for runtime status and versioned capability discovery.

## Contract

The public API surface contains exactly four `GET` operations:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health/live` | Report process liveness. |
| `GET` | `/health/ready` | Report readiness and every declared external dependency check. |
| `GET` | `/api/v1/capabilities` | Return discovery metadata from the explicit versioned capability registry. |
| `GET` | `/api/v1/tools` | Return discovery metadata for retained public Python tool callables. |

The two versioned catalog operations return discovery metadata only. They do not execute or dispatch tools. Public execution and registry dispatch remain later-phase work.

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

These retained kernels are public Python callables listed as discovery metadata in P1. They add no public run route, renderer, persistence owner, or domain-specific workflow. Public execution and registry dispatch remain later-phase work.

Frozen generic numerical references live under `tests/fixtures/legacy/`. They are marked `characterized_extracted_kernel`, record their immutable source commit/router fingerprint and extracted module/test provenance, are excluded from runtime package data, and contain neither executable routes nor API response contracts.

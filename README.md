# BioModStack Stats Toolkit

Optional BioModStack add-on for real assay analytics: qPCR, chromatography/HPLC/Empower, DOE/statistics, assay QC, Plotly payloads, and R/Python statistics package checks.

## Boundary

- This repo owns Stats Toolkit implementation code and assay/statistics dependencies.
- Core BioModStack owns dashboard, workflows, results, Host Agent, and **BMS DB service**.
- Stats Toolkit connects to `bms_analytical_data`; it does **not** run or own Postgres.
- No fake/demo operator outputs. Empty/offline means explicit degraded status.

## Local API smoke

```bash
uv run python -m pytest tests/api -q
uv run uvicorn bms_stats_toolkit.app:app --host 127.0.0.1 --port 18181
```

Useful endpoints:

- `GET /health`
- `GET /capabilities`
- `GET /packages`
- `GET /api/assay-analytics/tools`
- `GET /api/assay-analytics/analytical-store/status`

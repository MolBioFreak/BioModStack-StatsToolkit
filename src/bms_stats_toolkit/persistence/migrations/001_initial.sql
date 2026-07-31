PRAGMA foreign_keys = ON;

CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    application_version TEXT NOT NULL
);

CREATE TABLE workspaces (
    workspace_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('active','archived','recovery_required')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    manifest_artifact_id TEXT,
    revision INTEGER NOT NULL CHECK (revision >= 1)
);

CREATE TABLE sources (
    source_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id),
    kind TEXT NOT NULL CHECK (kind IN ('csv','tsv','xlsx','parquet','jsonl','inline')),
    original_filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    detected_format TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    sha256 TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    import_status TEXT NOT NULL,
    import_error_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE datasets (
    dataset_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id),
    name TEXT NOT NULL,
    current_version_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE dataset_versions (
    dataset_version_id TEXT PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES datasets(dataset_id),
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id),
    parent_version_id TEXT REFERENCES dataset_versions(dataset_version_id),
    source_id TEXT REFERENCES sources(source_id),
    schema_version TEXT NOT NULL,
    operation_type TEXT NOT NULL,
    operation_json TEXT NOT NULL,
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    column_count INTEGER NOT NULL CHECK (column_count >= 0),
    schema_artifact_id TEXT NOT NULL,
    parquet_artifact_id TEXT NOT NULL,
    parquet_sha256 TEXT NOT NULL,
    duckdb_relation_key TEXT NOT NULL UNIQUE,
    dataset_fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL,
    immutable_status TEXT NOT NULL DEFAULT 'immutable'
);

CREATE TABLE columns (
    column_id TEXT PRIMARY KEY,
    dataset_version_id TEXT NOT NULL REFERENCES dataset_versions(dataset_version_id),
    source_ordinal INTEGER NOT NULL,
    source_name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    physical_type TEXT NOT NULL,
    semantic_type TEXT NOT NULL,
    nullable INTEGER NOT NULL,
    unit TEXT,
    role_hints_json TEXT NOT NULL,
    missing_count INTEGER NOT NULL,
    column_fingerprint TEXT NOT NULL,
    UNIQUE(dataset_version_id, source_ordinal)
);

CREATE TABLE runs (
    run_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id),
    dataset_version_id TEXT REFERENCES dataset_versions(dataset_version_id),
    rerun_of_run_id TEXT REFERENCES runs(run_id),
    tool_id TEXT NOT NULL,
    tool_version TEXT NOT NULL,
    kernel_module TEXT,
    kernel_callable TEXT,
    kernel_version TEXT,
    engine_package TEXT,
    engine_version TEXT,
    engine_method TEXT,
    schema_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('accepted','validating','prepared','running','materializing','completed','rejected','failed','recovery_required')),
    idempotency_key TEXT,
    canonical_request_hash TEXT NOT NULL,
    original_request_artifact_id TEXT,
    original_request_hash TEXT,
    normalized_request_artifact_id TEXT,
    normalized_request_hash TEXT,
    result_artifact_id TEXT,
    result_hash TEXT,
    error_artifact_id TEXT,
    error_hash TEXT,
    compact_summary_json TEXT NOT NULL DEFAULT '{}',
    started_at TEXT,
    completed_at TEXT,
    failed_at TEXT,
    created_at TEXT NOT NULL,
    application_version TEXT NOT NULL,
    source_revision TEXT,
    image_digest TEXT,
    python_version TEXT,
    numpy_version TEXT,
    rows_total INTEGER,
    rows_used INTEGER,
    rows_excluded INTEGER,
    warning_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX runs_history_idx ON runs(workspace_id, created_at DESC, run_id DESC);
CREATE INDEX runs_tool_status_idx ON runs(tool_id, status, created_at DESC);

CREATE TABLE run_parameters (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    name TEXT NOT NULL,
    original_value_json TEXT,
    normalized_value_json TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('selected','defaulted','method_fixed','derived','dataset_bound')),
    validator_rule TEXT NOT NULL,
    explanation TEXT NOT NULL,
    PRIMARY KEY(run_id, name)
);

CREATE TABLE run_inputs (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    logical_role TEXT NOT NULL,
    source_type TEXT NOT NULL,
    dataset_version_id TEXT REFERENCES dataset_versions(dataset_version_id),
    column_id TEXT REFERENCES columns(column_id),
    duckdb_relation_key TEXT NOT NULL,
    duckdb_column_key TEXT,
    row_locator_artifact_id TEXT,
    item_count INTEGER NOT NULL,
    content_fingerprint TEXT NOT NULL,
    PRIMARY KEY(run_id, logical_role)
);

CREATE TABLE run_outputs (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    output_name TEXT NOT NULL,
    output_type TEXT NOT NULL,
    duckdb_relation_key TEXT,
    artifact_id TEXT,
    sha256 TEXT,
    media_type TEXT,
    item_count INTEGER,
    schema_json TEXT NOT NULL,
    PRIMARY KEY(run_id, output_name)
);

CREATE TABLE artifacts (
    artifact_id TEXT PRIMARY KEY,
    workspace_id TEXT REFERENCES workspaces(workspace_id),
    run_id TEXT REFERENCES runs(run_id),
    dataset_version_id TEXT REFERENCES dataset_versions(dataset_version_id),
    kind TEXT NOT NULL,
    media_type TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    availability_state TEXT NOT NULL CHECK (availability_state IN ('present','missing','hash_mismatch','quarantined')),
    immutable INTEGER NOT NULL,
    UNIQUE(kind, workspace_id, run_id, dataset_version_id, sha256)
);

CREATE TABLE run_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    prior_status TEXT,
    new_status TEXT NOT NULL,
    event_code TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    actor TEXT NOT NULL
);
CREATE INDEX run_events_chronology_idx ON run_events(run_id, created_at, event_id);

CREATE TABLE idempotency_claims (
    scope TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    canonical_request_hash TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    claim_status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    PRIMARY KEY(scope, idempotency_key)
);

CREATE TABLE audit_records (
    audit_id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    workspace_id TEXT REFERENCES workspaces(workspace_id),
    entity_id TEXT,
    status TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE health_probe (
    probe_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

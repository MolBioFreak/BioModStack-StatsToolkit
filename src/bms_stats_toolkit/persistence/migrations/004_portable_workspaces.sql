CREATE TABLE workspace_exports (
    export_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id),
    artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
    bundle_sha256 TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    byte_count INTEGER NOT NULL CHECK (byte_count >= 0),
    created_at TEXT NOT NULL
);
CREATE INDEX workspace_exports_workspace_idx
    ON workspace_exports(workspace_id, created_at, export_id);

CREATE TABLE portable_imports (
    import_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    bundle_sha256 TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    source_workspace_id TEXT NOT NULL,
    target_workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id),
    bundle_artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
    status TEXT NOT NULL CHECK (status = 'completed'),
    created_at TEXT NOT NULL
);

CREATE TABLE portable_id_mappings (
    import_id TEXT NOT NULL REFERENCES portable_imports(import_id),
    entity_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    PRIMARY KEY(import_id, entity_type, source_id),
    UNIQUE(import_id, entity_type, target_id)
);

CREATE TABLE import_operations (
    import_operation_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id),
    dataset_id TEXT,
    dataset_version_id TEXT,
    source_id TEXT REFERENCES sources(source_id),
    operation_type TEXT NOT NULL CHECK (operation_type IN ('import','transform')),
    status TEXT NOT NULL CHECK (status IN ('accepted','validating','prepared','materializing','completed','failed','recovery_required')),
    error_code TEXT,
    error_json TEXT,
    expected_dataset_revision INTEGER,
    expected_workspace_revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX import_operations_workspace_idx
    ON import_operations(workspace_id, created_at DESC, import_operation_id DESC);

CREATE TABLE import_artifacts (
    import_operation_id TEXT NOT NULL REFERENCES import_operations(import_operation_id),
    artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
    stage TEXT NOT NULL CHECK (stage IN ('source','source_manifest','normalized','schema','dataset_manifest','workspace_manifest')),
    PRIMARY KEY(import_operation_id, artifact_id)
);

ALTER TABLE sources ADD COLUMN manifest_artifact_id TEXT;
ALTER TABLE dataset_versions ADD COLUMN manifest_artifact_id TEXT;

ALTER TABLE columns RENAME TO columns_v1;
CREATE TABLE columns (
    column_record_id TEXT PRIMARY KEY,
    column_id TEXT NOT NULL,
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
    UNIQUE(dataset_version_id, column_id),
    UNIQUE(dataset_version_id, source_ordinal)
);
INSERT INTO columns (
    column_record_id,column_id,dataset_version_id,source_ordinal,source_name,
    display_name,physical_type,semantic_type,nullable,unit,role_hints_json,
    missing_count,column_fingerprint
)
SELECT column_id,column_id,dataset_version_id,source_ordinal,source_name,
       display_name,physical_type,semantic_type,nullable,unit,role_hints_json,
       missing_count,column_fingerprint
FROM columns_v1;

ALTER TABLE run_inputs RENAME TO run_inputs_v1;
CREATE TABLE run_inputs (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    logical_role TEXT NOT NULL,
    source_type TEXT NOT NULL,
    dataset_version_id TEXT REFERENCES dataset_versions(dataset_version_id),
    column_id TEXT,
    duckdb_relation_key TEXT NOT NULL,
    duckdb_column_key TEXT,
    row_locator_artifact_id TEXT,
    item_count INTEGER NOT NULL,
    content_fingerprint TEXT NOT NULL,
    PRIMARY KEY(run_id, logical_role),
    FOREIGN KEY(dataset_version_id,column_id)
        REFERENCES columns(dataset_version_id,column_id)
);
INSERT INTO run_inputs SELECT * FROM run_inputs_v1;
DROP TABLE run_inputs_v1;
DROP TABLE columns_v1;

CREATE TABLE column_lineage (
    child_dataset_version_id TEXT NOT NULL,
    child_column_id TEXT NOT NULL,
    parent_dataset_version_id TEXT NOT NULL,
    parent_column_id TEXT NOT NULL,
    edge_type TEXT NOT NULL,
    PRIMARY KEY(child_dataset_version_id,child_column_id,parent_dataset_version_id,parent_column_id),
    FOREIGN KEY(child_dataset_version_id,child_column_id)
        REFERENCES columns(dataset_version_id,column_id),
    FOREIGN KEY(parent_dataset_version_id,parent_column_id)
        REFERENCES columns(dataset_version_id,column_id)
);

CREATE TABLE row_lineage (
    child_dataset_version_id TEXT NOT NULL REFERENCES dataset_versions(dataset_version_id),
    child_row_locator TEXT NOT NULL,
    parent_dataset_version_id TEXT NOT NULL REFERENCES dataset_versions(dataset_version_id),
    parent_row_locator TEXT NOT NULL,
    edge_type TEXT NOT NULL,
    PRIMARY KEY(child_dataset_version_id,child_row_locator,parent_dataset_version_id,parent_row_locator)
);

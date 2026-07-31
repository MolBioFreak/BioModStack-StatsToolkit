ALTER TABLE run_inputs ADD COLUMN schema_fingerprint TEXT;
ALTER TABLE run_inputs ADD COLUMN row_locator_sha256 TEXT;
ALTER TABLE run_outputs ADD COLUMN schema_fingerprint TEXT;
ALTER TABLE run_outputs ADD COLUMN content_fingerprint TEXT;

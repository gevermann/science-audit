-- Preserve fields without a v2 equivalent and the additional v1 work queues.
ALTER TABLE papers ADD COLUMN IF NOT EXISTS source_metadata JSONB;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS source_metadata JSONB;
ALTER TABLE scanner_hits ADD COLUMN IF NOT EXISTS source_metadata JSONB;
ALTER TABLE sweep_runs ADD COLUMN IF NOT EXISTS source_metadata JSONB;
CREATE TABLE IF NOT EXISTS audit_runs (id bigint PRIMARY KEY, record jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS focus_areas (slug text PRIMARY KEY, record jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS mission_queue (pmcid text PRIMARY KEY, record jsonb NOT NULL);

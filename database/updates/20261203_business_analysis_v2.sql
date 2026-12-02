-- Run once in Supabase SQL Editor before restarting the updated API and worker.
-- Additive and repeatable: existing sessions, snapshots and responses are preserved.
BEGIN;
ALTER TABLE conversation_evidence ADD COLUMN IF NOT EXISTS schema_version varchar(20) NOT NULL DEFAULT '1.0';
ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS analysis_schema_version varchar(20);
ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS analysis_policy_version integer;
ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS analysis_policy_snapshot jsonb;
ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS presentation_policy_version integer;
ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS visit_outcome varchar(50);
ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS products_discussed_count integer;
ALTER TABLE analysis_runs ADD COLUMN IF NOT EXISTS products_accepted_count integer;
CREATE INDEX IF NOT EXISTS ix_analysis_runs_visit_outcome ON analysis_runs (visit_outcome) WHERE status = 'completed';
-- A visit can have multiple runs. Aggregate dashboards must select one successful
-- run per session and exclude test sessions, rather than summing all runs.
COMMIT;

-- Separate demo activity without deleting or moving any historical data.
-- Existing rows remain non-demo. Safe to rerun.
BEGIN;

ALTER TABLE sessions ADD COLUMN IF NOT EXISTS is_demo BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE scheduled_visits ADD COLUMN IF NOT EXISTS is_demo BOOLEAN NOT NULL DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS ix_sessions_demo_scope
    ON sessions (organization_id, is_demo, created_at);
CREATE INDEX IF NOT EXISTS ix_scheduled_visits_demo_scope
    ON scheduled_visits (organization_id, is_demo, visit_date);

COMMIT;

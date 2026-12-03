BEGIN;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS address VARCHAR(1000) NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS scheduled_visits (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    visit_date DATE NOT NULL,
    store VARCHAR(200) NOT NULL,
    address VARCHAR(1000) NOT NULL DEFAULT '',
    salesperson VARCHAR(200) NOT NULL DEFAULT '',
    configuration_id UUID REFERENCES configurations(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_scheduled_visits_organization_id ON scheduled_visits(organization_id);
CREATE INDEX IF NOT EXISTS ix_scheduled_visits_visit_date ON scheduled_visits(visit_date);
ALTER TABLE scheduled_visits ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE scheduled_visits FROM anon, authenticated;
COMMIT;

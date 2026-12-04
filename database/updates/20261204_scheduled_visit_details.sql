-- Additive migration. Run inside a transaction; scripts/setup_visits.py does this.
-- Status is manually maintained in pgAdmin, independently of recordings.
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
ALTER TABLE scheduled_visits ADD COLUMN IF NOT EXISTS visit_time TIME WITHOUT TIME ZONE;
ALTER TABLE scheduled_visits ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'pending';
ALTER TABLE scheduled_visits ADD COLUMN IF NOT EXISTS session_mode VARCHAR(20);
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'scheduled_visits'::regclass
                   AND conname = 'scheduled_visits_status_valid') THEN
        ALTER TABLE scheduled_visits ADD CONSTRAINT scheduled_visits_status_valid
            CHECK (status IN ('pending', 'completed'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'scheduled_visits'::regclass
                   AND conname = 'scheduled_visits_mode_valid') THEN
        ALTER TABLE scheduled_visits ADD CONSTRAINT scheduled_visits_mode_valid
            CHECK (session_mode IN ('live', 'recording'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'scheduled_visits'::regclass
                   AND conname = 'scheduled_visits_completed_has_mode') THEN
        ALTER TABLE scheduled_visits ADD CONSTRAINT scheduled_visits_completed_has_mode
            CHECK (status <> 'completed' OR session_mode IS NOT NULL);
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_scheduled_visits_organization_id ON scheduled_visits(organization_id);
CREATE INDEX IF NOT EXISTS ix_scheduled_visits_visit_date ON scheduled_visits(visit_date);
ALTER TABLE scheduled_visits ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE scheduled_visits FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON TABLE scheduled_visits FROM authenticated;
    END IF;
END $$;

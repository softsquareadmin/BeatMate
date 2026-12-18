-- Initial setup only. Safe to rerun; never alters or drops existing tables.

-- Existing installations must review schema additions explicitly.

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;


CREATE TABLE IF NOT EXISTS organizations (
	profile JSONB NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id)
)

;

ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE organizations FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS configurations (
	organization_id UUID NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	definition JSONB NOT NULL, 
	revision INTEGER NOT NULL, 
	published_version INTEGER NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id)
)

;

CREATE INDEX IF NOT EXISTS ix_configurations_organization_id ON configurations (organization_id);

ALTER TABLE configurations ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE configurations FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS platform_settings (
	organization_id UUID NOT NULL, 
	settings JSONB NOT NULL, 
	PRIMARY KEY (organization_id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id)
)

;

ALTER TABLE platform_settings ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE platform_settings FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS products (
	organization_id UUID NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	data JSONB NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id)
)

;

CREATE INDEX IF NOT EXISTS ix_products_organization_id ON products (organization_id);

ALTER TABLE products ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE products FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS schemes (
	organization_id UUID NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	data JSONB NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id)
)

;

CREATE INDEX IF NOT EXISTS ix_schemes_organization_id ON schemes (organization_id);

ALTER TABLE schemes ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE schemes FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS sessions (
	organization_id UUID NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	request_fingerprint VARCHAR(64) NOT NULL, 
	name VARCHAR(300) NOT NULL, 
	salesperson VARCHAR(200) NOT NULL, 
	store VARCHAR(200) NOT NULL, 
	outlet_type VARCHAR(20) DEFAULT 'retailer' NOT NULL,
	address VARCHAR(1000) DEFAULT '' NOT NULL,
	language VARCHAR(100) NOT NULL, 
	conversation_type VARCHAR(200) NOT NULL, 
	territory VARCHAR(200) NOT NULL, 
	recording_date TIMESTAMP WITH TIME ZONE NOT NULL, 
	consent BOOLEAN NOT NULL, 
	is_test BOOLEAN NOT NULL, 
	is_demo BOOLEAN DEFAULT false NOT NULL,
	status VARCHAR(40) NOT NULL, 
	consent_recorded_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (organization_id, idempotency_key), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id)
)

;

CREATE INDEX IF NOT EXISTS ix_sessions_created_at ON sessions (created_at);

CREATE INDEX IF NOT EXISTS ix_sessions_demo_scope ON sessions (organization_id, is_demo, created_at);

CREATE INDEX IF NOT EXISTS ix_sessions_organization_id ON sessions (organization_id);

CREATE INDEX IF NOT EXISTS ix_sessions_status ON sessions (status);

ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE sessions FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS audio_files (
	session_id UUID NOT NULL, 
	bucket VARCHAR(200) NOT NULL, 
	object_path TEXT NOT NULL, 
	mime_type VARCHAR(100) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	duration_seconds FLOAT NOT NULL, 
	checksum VARCHAR(64) NOT NULL, 
	original_filename VARCHAR(300) NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_audio_metadata CHECK (size_bytes > 0 AND duration_seconds > 0), 
	UNIQUE (session_id), 
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE
)

;

ALTER TABLE audio_files ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE audio_files FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS configuration_versions (
	configuration_id UUID NOT NULL, 
	version INTEGER NOT NULL, 
	definition JSONB NOT NULL, 
	published_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (configuration_id, version), 
	FOREIGN KEY(configuration_id) REFERENCES configurations (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_configuration_versions_configuration_id ON configuration_versions (configuration_id);

ALTER TABLE configuration_versions ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE configuration_versions FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS conversation_evidence (
	session_id UUID NOT NULL, 
	package JSONB NOT NULL, 
	input_snapshot JSONB NOT NULL, 
	model_alias VARCHAR(200) NOT NULL, 
	provider_model VARCHAR(300), 
	prompt_version VARCHAR(80) NOT NULL, 
	schema_version VARCHAR(20) DEFAULT '2.0' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (session_id), 
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE
)

;

ALTER TABLE conversation_evidence ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE conversation_evidence FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS speakers (
	session_id UUID NOT NULL, 
	speaker_id VARCHAR(100) NOT NULL, 
	data JSONB NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (session_id, speaker_id), 
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_speakers_session_id ON speakers (session_id);

ALTER TABLE speakers ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE speakers FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS transcript_segments (
	session_id UUID NOT NULL, 
	segment_id VARCHAR(100) NOT NULL, 
	speaker_id VARCHAR(100) NOT NULL, 
	start_seconds FLOAT,
	end_seconds FLOAT,
	data JSONB NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (session_id, segment_id), 
	CONSTRAINT valid_segment_timestamps CHECK ((start_seconds IS NULL AND end_seconds IS NULL) OR (start_seconds IS NOT NULL AND end_seconds IS NOT NULL AND start_seconds >= 0 AND end_seconds > start_seconds)),
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_transcript_segments_session_id ON transcript_segments (session_id);

ALTER TABLE transcript_segments ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE transcript_segments FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS analysis_runs (
	session_id UUID NOT NULL, 
	configuration_id UUID NOT NULL, 
	configuration_version INTEGER, 
	config_snapshot JSONB NOT NULL, 
	knowledge_snapshot JSONB NOT NULL, 
	settings_snapshot JSONB NOT NULL, 
	supplementary_data JSONB NOT NULL, 
	prompt_snapshot JSONB NOT NULL, 
	evidence_id UUID, 
	model_alias VARCHAR(200) NOT NULL, 
	provider_model VARCHAR(300), 
	prompt_version VARCHAR(80) NOT NULL, 
	status VARCHAR(40) NOT NULL, 
	overall_score FLOAT, 
	analysis_schema_version VARCHAR(20),
	analysis_policy_version INTEGER,
	analysis_policy_snapshot JSONB,
	presentation_policy_version INTEGER,
	visit_outcome VARCHAR(50),
	products_discussed_count INTEGER,
	products_accepted_count INTEGER,
	error TEXT, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	completed_at TIMESTAMP WITH TIME ZONE, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE, 
	FOREIGN KEY(configuration_id) REFERENCES configurations (id), 
	FOREIGN KEY(evidence_id) REFERENCES conversation_evidence (id) ON DELETE SET NULL
)

;

CREATE INDEX IF NOT EXISTS ix_analysis_runs_configuration_id ON analysis_runs (configuration_id);

CREATE INDEX IF NOT EXISTS ix_analysis_runs_session_id ON analysis_runs (session_id);

CREATE INDEX IF NOT EXISTS ix_analysis_runs_status ON analysis_runs (status);

CREATE INDEX IF NOT EXISTS ix_analysis_runs_visit_outcome ON analysis_runs (visit_outcome) WHERE status = 'completed';

ALTER TABLE analysis_runs ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE analysis_runs FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS ai_usage (
	session_id UUID NOT NULL, 
	run_id UUID NOT NULL, 
	stage VARCHAR(80) NOT NULL, 
	model_alias VARCHAR(200) NOT NULL, 
	provider_model VARCHAR(300), 
	input_tokens INTEGER, 
	output_tokens INTEGER, 
	cost FLOAT, 
	duration_seconds FLOAT NOT NULL, 
	retry_count INTEGER NOT NULL, 
	status VARCHAR(40) NOT NULL, 
	error TEXT, 
	details JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE, 
	FOREIGN KEY(run_id) REFERENCES analysis_runs (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_ai_usage_run_id ON ai_usage (run_id);

CREATE INDEX IF NOT EXISTS ix_ai_usage_session_id ON ai_usage (session_id);

ALTER TABLE ai_usage ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE ai_usage FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS analysis_results (
	run_id UUID NOT NULL, 
	response JSONB NOT NULL, 
	PRIMARY KEY (run_id), 
	FOREIGN KEY(run_id) REFERENCES analysis_runs (id) ON DELETE CASCADE
)

;

ALTER TABLE analysis_results ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE analysis_results FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS evaluation_results (
	run_id UUID NOT NULL, 
	criterion_id VARCHAR(100) NOT NULL, 
	applicability VARCHAR(40) NOT NULL, 
	score FLOAT, 
	weight FLOAT NOT NULL, 
	data JSONB NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(run_id) REFERENCES analysis_runs (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_evaluation_results_run_id ON evaluation_results (run_id);

ALTER TABLE evaluation_results ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE evaluation_results FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS evidence_references (
	run_id UUID NOT NULL, 
	session_id UUID NOT NULL, 
	finding_id VARCHAR(100) NOT NULL, 
	segment_id VARCHAR(100) NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(run_id) REFERENCES analysis_runs (id) ON DELETE CASCADE, 
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_evidence_references_run_id ON evidence_references (run_id);

CREATE INDEX IF NOT EXISTS ix_evidence_references_session_id ON evidence_references (session_id);

ALTER TABLE evidence_references ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE evidence_references FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS gateway_files (
	run_id UUID NOT NULL, 
	file_id TEXT NOT NULL, 
	status VARCHAR(40) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(run_id) REFERENCES analysis_runs (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_gateway_files_run_id ON gateway_files (run_id);

CREATE INDEX IF NOT EXISTS ix_gateway_files_status ON gateway_files (status);

ALTER TABLE gateway_files ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE gateway_files FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS processing_jobs (
	run_id UUID NOT NULL, 
	session_id UUID NOT NULL, 
	status VARCHAR(40) NOT NULL, 
	stage VARCHAR(80) NOT NULL, 
	attempt INTEGER NOT NULL, 
	max_attempts INTEGER NOT NULL, 
	lease_token UUID, 
	lease_until TIMESTAMP WITH TIME ZONE, 
	available_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	error TEXT, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_job_attempts CHECK (attempt >= 0 AND max_attempts >= 1), 
	UNIQUE (run_id), 
	FOREIGN KEY(run_id) REFERENCES analysis_runs (id) ON DELETE CASCADE, 
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_jobs_claim ON processing_jobs (status, available_at, lease_until);

CREATE INDEX IF NOT EXISTS ix_processing_jobs_session_id ON processing_jobs (session_id);

CREATE INDEX IF NOT EXISTS ix_processing_jobs_status ON processing_jobs (status);

ALTER TABLE processing_jobs ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE processing_jobs FROM anon, authenticated;


CREATE TABLE IF NOT EXISTS report_exports (
	run_id UUID NOT NULL, 
	bucket VARCHAR(200) NOT NULL, 
	object_path TEXT NOT NULL, 
	mime_type VARCHAR(100) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(run_id) REFERENCES analysis_runs (id) ON DELETE CASCADE
)

;

CREATE INDEX IF NOT EXISTS ix_report_exports_run_id ON report_exports (run_id);

ALTER TABLE report_exports ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE report_exports FROM anon, authenticated;

CREATE OR REPLACE FUNCTION beatmate_immutable_version() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
  RAISE EXCEPTION 'Published configuration versions are immutable; edit the draft instead';
END $$;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'immutable_configuration_version' AND tgrelid = 'configuration_versions'::regclass) THEN
    CREATE TRIGGER immutable_configuration_version BEFORE UPDATE ON configuration_versions
      FOR EACH ROW EXECUTE FUNCTION beatmate_immutable_version();
  END IF;
END $$;


CREATE TABLE IF NOT EXISTS scheduled_visits (
	organization_id UUID NOT NULL,
	visit_date DATE NOT NULL,
	store VARCHAR(200) NOT NULL,
	address VARCHAR(1000) DEFAULT '' NOT NULL,
	salesperson VARCHAR(200) DEFAULT '' NOT NULL,
	configuration_id UUID,
	visit_time TIME WITHOUT TIME ZONE,
	status VARCHAR(20) DEFAULT 'pending' NOT NULL,
	session_mode VARCHAR(20),
	is_demo BOOLEAN DEFAULT false NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	id UUID DEFAULT gen_random_uuid() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT scheduled_visits_status_valid CHECK (status IN ('pending', 'completed')),
	CONSTRAINT scheduled_visits_mode_valid CHECK (session_mode IN ('live', 'recording')),
	CONSTRAINT scheduled_visits_completed_has_mode CHECK (status <> 'completed' OR session_mode IS NOT NULL),
	FOREIGN KEY(organization_id) REFERENCES organizations (id),
	FOREIGN KEY(configuration_id) REFERENCES configurations (id)
)

;
CREATE INDEX IF NOT EXISTS ix_scheduled_visits_organization_id ON scheduled_visits (organization_id);
CREATE INDEX IF NOT EXISTS ix_scheduled_visits_demo_scope ON scheduled_visits (organization_id, is_demo, visit_date);
CREATE INDEX IF NOT EXISTS ix_scheduled_visits_visit_date ON scheduled_visits (visit_date);
ALTER TABLE scheduled_visits ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE scheduled_visits FROM anon, authenticated;

COMMIT;

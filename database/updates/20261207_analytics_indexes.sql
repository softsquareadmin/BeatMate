-- Optional additive indexes for analytics. Review/apply explicitly in SQL Editor.
-- No tables, business records or AI analysis results are modified.
CREATE INDEX IF NOT EXISTS ix_analysis_latest_completed
ON analysis_runs(session_id, completed_at DESC, created_at DESC, id DESC)
WHERE status = 'completed';
CREATE INDEX IF NOT EXISTS ix_sessions_analytics_scope
ON sessions(organization_id, recording_date) WHERE NOT is_test;

-- Run in the Supabase SQL Editor after schema.sql and seed.sql.
-- Bucket limit is 200 MiB, additionally capped by the project's global storage limit.
-- Existing administrator limits are never overwritten.
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES ('recordings', 'recordings', false, 209715200,
        ARRAY['audio/mpeg','audio/wav','audio/mp4','video/mp4','audio/ogg'])
ON CONFLICT (id) DO NOTHING;

INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES ('report-exports', 'report-exports', false, 209715200,
        ARRAY['application/pdf','application/json'])
ON CONFLICT (id) DO NOTHING;

DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM storage.buckets WHERE id IN ('recordings', 'report-exports') AND public) THEN
    RAISE EXCEPTION 'BeatMate buckets must be private. Review existing bucket configuration.';
  END IF;
END $$;
-- No public access policies. Only backend/worker use service-role credentials.


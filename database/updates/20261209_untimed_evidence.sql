-- Preserve historical timestamps while allowing timestamp-free first-pass output.
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE public.transcript_segments ALTER COLUMN start_seconds DROP NOT NULL;
ALTER TABLE public.transcript_segments ALTER COLUMN end_seconds DROP NOT NULL;
ALTER TABLE public.transcript_segments DROP CONSTRAINT IF EXISTS valid_segment_timestamps;
ALTER TABLE public.transcript_segments ADD CONSTRAINT valid_segment_timestamps CHECK (
    (start_seconds IS NULL AND end_seconds IS NULL) OR
    (start_seconds IS NOT NULL AND end_seconds IS NOT NULL
     AND start_seconds >= 0 AND end_seconds > start_seconds)
);
ALTER TABLE public.conversation_evidence ALTER COLUMN schema_version SET DEFAULT '2.0';
COMMIT;

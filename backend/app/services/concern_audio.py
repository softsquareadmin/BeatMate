"""Resolve stored concern evidence and replay original audio without model calls."""

import math

from sqlalchemy import select

from backend.app.core.errors import AppError
from backend.app.integrations.supabase.storage import Storage
from backend.app.models.entities import AudioFile
from backend.app.services.media import extract_audio_ranges


def concern_ranges(objections, package, duration):
    if not objections or not package or not duration or not math.isfinite(duration) or duration <= 0:
        return []
    segments = package.get("segments", [])
    by_id = {s["segment_id"]: s for s in segments}
    if len(by_id) != len(segments):
        return []
    ranges = []
    for objection in objections:
        ids = objection.get("concern_segment_ids", [])
        if not ids:
            return []
        for segment_id in ids:
            segment = by_id.get(segment_id, {})
            start, end = segment.get("start_seconds"), segment.get("end_seconds")
            if (not isinstance(start, (int, float)) or not isinstance(end, (int, float))
                    or not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end <= duration):
                return []
            ranges.append((float(start), float(end)))
    merged = []
    for start, end in sorted(set(ranges)):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def attach_concern_audio(presentation, package, duration):
    for row in presentation.get("competitors", {}).get("market_rows", []):
        ranges = concern_ranges(row["competitive_objections"], package, duration)
        row["audio_available"] = bool(ranges)
        row["audio_ranges"] = ranges
        row["audio_unavailable_reason"] = (
            "No competitor concern recorded." if not row["competitive_objections"]
            else "Stored timestamps or concern links are unavailable. Reprocess the recording to enable playback."
        ) if not ranges else ""


def concern_audio(db, session_id, run_id, row_id, storage_factory=None):
    from backend.app.services.reports import report_data

    # Authorize the session and selected run, and derive times exclusively from
    # their saved evidence. The caller cannot supply arbitrary timestamps/paths.
    report = report_data(db, session_id, run_id)
    rows = report["presentation"].get("competitors", {}).get("market_rows", [])
    row = next((row for row in rows if row["row_id"] == row_id), None)
    if row is None:
        raise AppError("Competitor concern row not found", 404)
    if not row.get("audio_available"):
        raise AppError(row.get("audio_unavailable_reason") or "Concern audio unavailable", 409)
    audio = db.scalar(select(AudioFile).where(AudioFile.session_id == session_id))
    if audio is None:
        raise AppError("Recording unavailable", 404)
    with (storage_factory or Storage)() as storage:
        data = storage.download(audio.bucket, audio.object_path)
    return extract_audio_ranges(data, audio.original_filename, row["audio_ranges"])

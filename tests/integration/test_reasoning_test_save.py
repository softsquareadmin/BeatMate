from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import func, select, text

from backend.app.ai.orchestration.corrections import combined_metrics
from backend.app.ai.orchestration.pipeline import Pipeline
from backend.app.models.entities import (
    AIUsage,
    AnalysisRun,
    AudioFile,
    Conversation,
    EvidenceRow,
    ProcessingJob,
    TranscriptRow,
)
from backend.app.repositories.jobs import claim
from backend.app.services import reasoning_tests, sessions
from backend.app.services.reports import report_data
from tests.integration.test_persistence_pipeline import TestModeLLM, TestModeStorage, prepare

pytestmark = pytest.mark.integration


def generated_test(db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch, corrected=False):
    TestModeStorage.objects.clear()
    session, _, _ = prepare(db, config, wav_bytes, monkeypatch)
    client = TestModeLLM(evidence, business_analysis)
    Pipeline(pg_engine, *claim(db, 120), llm_client=client, storage_factory=TestModeStorage).process()
    context = reasoning_tests.load_input(db, session["id"])

    class ReplayClient(TestModeLLM):
        def options(self, alias):
            return {}

        def complete(self, *args):
            output, metrics = super().complete(*args)
            return output, metrics

    replay_client = ReplayClient(evidence, business_analysis)
    result = reasoning_tests.run_test(context, "test/reasoning", replay_client)
    assert result["status"] == "passed"
    assert replay_client.calls == ["pass2"]
    if corrected:
        # Preserve support for saving previews generated before automatic
        # correction requests were removed, without making another model call.
        failed = deepcopy(result["attempts"][0])
        failed.update(status="validation_failed", error="Historical validation error")
        failed["output"]["evaluations"] = []
        result["attempts"].insert(0, failed)
        result["metrics"] = combined_metrics(result["attempts"])
    return result


@pytest.mark.parametrize("corrected", [False, True])
def test_save_creates_independent_session_once_and_preserves_frozen_configuration(
    db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch, corrected
):
    result = generated_test(db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch, corrected)
    source_id = UUID(result["session_id"])
    source_run_id = UUID(result["source_run_id"])
    original_report = deepcopy(report_data(db, source_id, source_run_id))
    jobs_before = db.scalar(select(func.count()).select_from(ProcessingJob))
    assert db.scalar(select(func.count()).select_from(Conversation)) == 1
    saved = reasoning_tests.save_result(db, result, TestModeStorage)
    assert saved["session_id"] != result["session_id"]
    assert reasoning_tests.save_result(db, result, TestModeStorage) == saved
    assert db.scalar(select(func.count()).select_from(Conversation)) == 2
    assert db.scalar(select(func.count()).select_from(ProcessingJob)) == jobs_before
    assert report_data(db, source_id, source_run_id) == original_report
    run = db.get(AnalysisRun, UUID(saved["run_id"]))
    assert run.config_snapshot == result["context"]["config"]
    assert run.knowledge_snapshot == result["context"]["knowledge"]
    assert run.settings_snapshot["reasoning_model"] == "test/reasoning"
    assert run.configuration_version == result["context"]["configuration_version"]
    persisted = report_data(db, UUID(saved["session_id"]), run.id)
    assert persisted["presentation"] == result["report"]["presentation"]
    assert persisted["session"]["status"] == "completed"
    assert persisted["session"]["is_test"] is False
    audio = db.scalar(select(AudioFile).where(AudioFile.session_id == UUID(saved["session_id"])))
    source_audio = db.scalar(select(AudioFile).where(AudioFile.session_id == source_id))
    assert audio.object_path != source_audio.object_path
    assert TestModeStorage.objects[(audio.bucket, audio.object_path)] == wav_bytes
    assert db.scalar(select(func.count()).select_from(EvidenceRow)) == 2
    assert all(row.start_seconds is None and row.end_seconds is None
               for row in db.scalars(select(TranscriptRow).where(TranscriptRow.session_id == UUID(saved["session_id"]))))
    usage = list(db.scalars(select(AIUsage).where(AIUsage.run_id == run.id).order_by(AIUsage.retry_count)))
    assert [u.stage for u in usage] == ["pass2"] * (2 if corrected else 1)
    assert [u.status for u in usage] == (["failed", "completed"] if corrected else ["completed"])
    assert [u.retry_count for u in usage] == list(range(len(usage)))
    sessions.delete_session(db, source_id)
    assert TestModeStorage.objects[(audio.bucket, audio.object_path)] == wav_bytes
    assert report_data(db, UUID(saved["session_id"]), run.id)["analysis"] == result["report"]["analysis"]


def test_failed_save_rolls_back_new_rows_and_cleans_only_new_audio(
    db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch
):
    result = generated_test(db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch)
    before = deepcopy(TestModeStorage.objects)
    db.commit()  # Source fixture is durable before the simulated save failure.
    with monkeypatch.context() as patch:
        patch.setattr(db, "commit", lambda: (_ for _ in ()).throw(RuntimeError("TEST commit failure")))
        with pytest.raises(RuntimeError, match="TEST commit failure"):
            reasoning_tests.save_result(db, result, TestModeStorage)
    assert db.scalar(select(func.count()).select_from(Conversation)) == 1
    assert TestModeStorage.objects == before


def test_untimed_migration_preserves_legacy_times_and_allows_new_rows(
    db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch
):
    result = generated_test(db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch)
    schema = db.scalar(text("SELECT current_schema()"))
    assert schema.startswith("beatmate_test_")
    # Simulate the pre-update NOT NULL columns using synthetic test rows only.
    db.execute(text("UPDATE transcript_segments SET start_seconds=0, end_seconds=1"))
    db.execute(text("ALTER TABLE transcript_segments ALTER COLUMN start_seconds SET NOT NULL"))
    db.execute(text("ALTER TABLE transcript_segments ALTER COLUMN end_seconds SET NOT NULL"))
    db.commit()
    migration = Path("database/updates/20261209_untimed_evidence.sql").read_text(encoding="utf-8")
    migration = migration.replace("public.", f'"{schema}".').replace("BEGIN;", "").replace("COMMIT;", "")
    for _ in range(2):
        with pg_engine.begin() as connection:
            connection.exec_driver_sql(migration)
    db.expire_all()
    assert all(row.start_seconds == 0 and row.end_seconds == 1 for row in db.scalars(select(TranscriptRow)))
    saved = reasoning_tests.save_result(db, result, TestModeStorage)
    assert all(row.start_seconds is None and row.end_seconds is None
               for row in db.scalars(select(TranscriptRow).where(TranscriptRow.session_id == UUID(saved["session_id"]))))

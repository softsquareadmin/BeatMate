from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from backend.app.ai.orchestration.pipeline import Pipeline
from backend.app.core.database import get_db
from backend.app.main import app
from backend.app.models.entities import AnalysisResult, AnalysisRun, Conversation, EvidenceRow
from backend.app.repositories.jobs import claim
from backend.app.services import sessions
from backend.app.services.reports import report_data
from tests.integration.test_persistence_pipeline import TestModeLLM, TestModeStorage, prepare

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]


def test_saved_reports_conversation_and_repeatable_additive_update(
    db, pg_engine, config, evidence, business_analysis, wav_bytes, monkeypatch
):
    session, _, _ = prepare(db, config, wav_bytes, monkeypatch)
    llm = TestModeLLM(evidence, business_analysis)
    Pipeline(pg_engine, *claim(db, 120), llm_client=llm, storage_factory=TestModeStorage).process()
    db.expire_all()
    run = db.scalar(select(AnalysisRun))
    stored = deepcopy(db.get(AnalysisResult, run.id).response)
    original_policy = deepcopy(run.analysis_policy_snapshot)
    sql = (ROOT / "database/updates/20261203_business_analysis_v2.sql").read_text(encoding="utf-8")
    db.commit()
    with pg_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql(sql)
        connection.exec_driver_sql(sql)
    db.expire_all()
    assert db.get(AnalysisResult, run.id).response == stored
    assert db.get(EvidenceRow, run.evidence_id).package == evidence.model_dump()
    assert run.analysis_policy_snapshot == original_policy
    assert run.visit_outcome == "partial_commitment"
    assert (
        sessions.session_payload(db, db.get(Conversation, session["id"]))["latest_successful_run"]["id"]
        == run.id
    )

    # Future policy edits cannot reinterpret a completed run.
    import backend.app.core.analysis_policy as policy_module

    monkeypatch.setattr(
        policy_module, "analysis_policy", lambda: {"version": 999, "modules": [], "categories": []}
    )
    first = report_data(db, session["id"], run.id)
    assert len(first["presentation"]["tabs"]) == 6
    assert all(tab["id"] != "actions" for tab in first["presentation"]["tabs"])
    assert "next_steps" not in first["presentation"]

    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            report = client.get(f"/api/sessions/{session['id']}/runs/{run.id}/report")
            assert report.status_code == 200
            assert "package" not in report.json()
            transcript = client.get(f"/api/sessions/{session['id']}/conversation")
            assert transcript.status_code == 200
            assert transcript.json()["package"] == evidence.model_dump()
            assert client.get(
                f"/api/sessions/{session['id']}/runs/{run.id}/export?format=pdf"
            ).content.startswith(b"%PDF")
    finally:
        app.dependency_overrides.clear()
    assert llm.calls == ["pass1", "pass2"]


def test_list_summary_never_selects_full_json(db, pg_engine, config, wav_bytes, monkeypatch):
    session, _, _ = prepare(db, config, wav_bytes, monkeypatch)
    statements = []

    def track(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(pg_engine, "before_cursor_execute", track)
    try:
        sessions.session_payload(db, db.get(Conversation, session["id"]))
    finally:
        event.remove(pg_engine, "before_cursor_execute", track)
    sql = "\n".join(statements)
    for column in (
        "knowledge_snapshot",
        "prompt_snapshot",
        "analysis_policy_snapshot",
        "package",
        "response",
    ):
        assert column not in sql


def test_cross_record_validation_failure_is_tracked(
    db, pg_engine, config, evidence, business_analysis, wav_bytes, monkeypatch
):
    from backend.app.core.errors import AppError
    from backend.app.models.entities import AIUsage

    prepare(db, config, wav_bytes, monkeypatch)
    business_analysis.schemes[0].product_ids = ["invented"]
    llm = TestModeLLM(evidence, business_analysis)
    pipeline = Pipeline(pg_engine, *claim(db, 120), llm_client=llm, storage_factory=TestModeStorage)
    with pytest.raises(AppError, match="unknown product") as error:
        pipeline.process()
    pipeline.fail(error.value)
    usage = db.scalar(select(AIUsage).where(AIUsage.stage == "pass2"))
    assert usage.status == "failed" and usage.details["validation_failure"]
    assert db.scalar(select(AnalysisResult)) is None

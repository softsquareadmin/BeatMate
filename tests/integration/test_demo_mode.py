import io
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from starlette.datastructures import UploadFile

from backend.app.ai.orchestration.pipeline import Pipeline
from backend.app.core.database import get_db
from backend.app.core.errors import AppError
from backend.app.main import app
from backend.app.models.entities import AnalysisRun, Conversation, ScheduledVisit
from backend.app.repositories import analytics as repo
from backend.app.repositories.common import organization_id
from backend.app.repositories.jobs import claim
from backend.app.schemas.analytics import AnalyticsFilters
from backend.app.services import sessions
from backend.app.services.analytics_operations import operations
from backend.app.services.reports import report_data
from frontend.services import api
from scripts.setup_visits import apply_setup
from tests.integration.test_persistence_pipeline import TestModeLLM, TestModeStorage, prepare
from tests.integration.test_reasoning_test_save import generated_test

pytestmark = pytest.mark.integration


@pytest.fixture
def mode(db):
    def switch(enabled):
        sessions.save_data_settings(db, {"demo_mode": enabled, "analytics_data_source": "Demo data"})

    switch(False)
    return switch


@pytest.fixture
def clients(db, monkeypatch):
    @contextmanager
    def database():
        yield db

    monkeypatch.setattr(api, "_db", database)
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_demo_activity_is_separate_and_normal_data_returns(
    db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch, mode, clients,
):
    normal, metadata, key = prepare(db, config, wav_bytes, monkeypatch)
    normal_id = normal["id"]
    assert normal["is_demo"] is False
    Pipeline(pg_engine, *claim(db, 120), llm_client=TestModeLLM(evidence, business_analysis),
             storage_factory=TestModeStorage).process()
    db.expire_all()
    run_id = db.scalar(select(AnalysisRun.id).where(AnalysisRun.session_id == normal_id))
    original_report = report_data(db, normal_id, run_id)
    day = metadata["recording_date"].astimezone(ZoneInfo("Asia/Kolkata")).date()
    filters = AnalyticsFilters(start=day, end=day)
    normal_version = repo.version(db)
    assert clients.get("/api/sessions").json()[0]["is_demo"] is False

    mode(True)
    assert api.get("/sessions", params={"include_tests": True}) == []
    assert clients.get("/api/sessions").json() == []
    assert api.get("/usage")["total_sessions"] == 0
    assert repo.sessions(db, filters)["total"] == 0
    assert repo.options(db, filters)["salesperson"] == []
    assert operations(db, filters)["volume"]["conversations"] == 0
    assert repo.version(db) != normal_version
    for suffix in ("", "/audio", "/conversation", "/usage", "/runs", f"/runs/{run_id}/report",
                   f"/runs/{run_id}/export"):
        with pytest.raises(AppError) as error:
            api.get(f"/sessions/{normal_id}{suffix}")
        assert error.value.status_code == 404
    for suffix in ("/audio", "/conversation", f"/runs/{run_id}/report", f"/runs/{run_id}/export"):
        assert clients.get(f"/api/sessions/{normal_id}{suffix}").status_code == 404
    for action in (
        lambda: sessions.delete_session(db, normal_id),
        lambda: sessions.retry(db, normal_id, run_id),
        lambda: sessions.reanalyze(db, normal_id, metadata["configuration_id"], "demo-reanalysis"),
    ):
        with pytest.raises(AppError) as error:
            action()
        assert error.value.status_code == 404

    # A browser retry must never return an existing session from the other mode.
    with pytest.raises(AppError) as error:
        sessions.create_upload(db, UploadFile(filename="test.wav", file=io.BytesIO(wav_bytes)), metadata, key)
    assert error.value.status_code == 409
    db.rollback()

    demo, _, _ = prepare(db, config, wav_bytes, monkeypatch)
    assert demo["is_demo"] is True
    Pipeline(pg_engine, *claim(db, 120), llm_client=TestModeLLM(evidence, business_analysis),
             storage_factory=TestModeStorage).process()
    db.expire_all()
    assert [row["id"] for row in api.get("/sessions")] == [str(demo["id"])]
    assert [row["id"] for row in clients.get("/api/sessions").json()] == [str(demo["id"])]
    assert api.get("/usage")["total_sessions"] == 1
    assert repo.sessions(db, filters)["rows"][0]["session_id"] == str(demo["id"])
    assert operations(db, filters)["volume"]["conversations"] == 1
    demo_version = repo.version(db)

    mode(False)
    assert [row["id"] for row in api.get("/sessions")] == [str(normal_id)]
    assert api.get("/usage")["total_sessions"] == 1
    assert report_data(db, normal_id, run_id) == original_report
    assert repo.sessions(db, filters)["rows"][0]["session_id"] == str(normal_id)
    assert repo.version(db) == normal_version
    mode(True)
    assert repo.version(db) == demo_version
    assert db.scalar(select(func.count()).select_from(Conversation)) == 2


def test_scheduled_visits_are_separate_and_seeding_preserves_each_mode(db, pg_engine, mode, clients):
    day = date(2026, 12, 11)
    db.commit()
    with pg_engine.begin() as connection:
        assert len(apply_setup(connection, organization_id(), day)) == 6
    normal = api.get("/visits", params={"visit_date": day})
    assert len(normal) == 6
    filters = AnalyticsFilters(start=day, end=day)
    mode(True)
    assert api.get("/visits", params={"visit_date": day}) == []
    assert repo.schedule(db, filters)["scheduled"] == 0
    db.commit()
    with pg_engine.begin() as connection:
        assert len(apply_setup(connection, organization_id(), day)) == 6
        assert apply_setup(connection, organization_id(), day) == []
    demo = api.get("/visits", params={"visit_date": day})
    assert len(demo) == 6
    assert {r["id"] for r in normal}.isdisjoint(r["id"] for r in demo)
    assert all(r["is_demo"] for r in demo)
    assert repo.schedule(db, filters)["scheduled"] == 6
    mode(False)
    assert api.get("/visits", params={"visit_date": day}) == normal


@pytest.mark.parametrize("demo", [False, True])
def test_saved_model_tests_inherit_the_active_source_mode(
    db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch, mode, demo,
):
    from backend.app.services.reasoning_tests import save_result

    mode(demo)
    result = generated_test(db, pg_engine, config, wav_bytes, evidence, business_analysis, monkeypatch)
    saved = save_result(db, result, TestModeStorage)
    assert db.get(Conversation, UUID(saved["session_id"])).is_demo is demo
    mode(not demo)
    with pytest.raises(AppError) as error:
        save_result(db, result, TestModeStorage)
    assert error.value.status_code == 404


def test_migration_preserves_existing_records_and_is_repeatable(db, pg_engine, mode):
    from uuid import uuid4

    session = Conversation(
        organization_id=organization_id(), idempotency_key=str(uuid4()), request_fingerprint="legacy",
        name="Existing recording", salesperson="Rep", store="Shop", language="English",
        conversation_type="Visit", territory="", recording_date=sessions.utcnow(), consent=True, is_test=False,
    )
    visit = ScheduledVisit(organization_id=organization_id(), visit_date=date(2026, 12, 11), store="Shop")
    db.add_all([session, visit])
    db.commit()
    session_id, visit_id = session.id, visit.id
    db.expunge_all()
    # Only the disposable test schema: recreate the pre-migration layout.
    with pg_engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE sessions DROP COLUMN is_demo")
        connection.exec_driver_sql("ALTER TABLE scheduled_visits DROP COLUMN is_demo")
    migration = Path("database/updates/20261211_demo_mode.sql").read_text(encoding="utf-8")
    migration = migration.replace("BEGIN;", "").replace("COMMIT;", "")
    for _ in range(2):
        with pg_engine.begin() as connection:
            connection.exec_driver_sql(migration)
    assert db.get(Conversation, session_id).is_demo is False
    assert db.get(Conversation, session_id).name == "Existing recording"
    assert db.get(ScheduledVisit, visit_id).is_demo is False
    assert db.scalar(select(func.count()).select_from(Conversation)) == 1
    db.execute(text("UPDATE sessions SET is_demo=true WHERE id=:id"), {"id": session_id})
    db.commit()
    with pg_engine.begin() as connection:
        connection.exec_driver_sql(migration)
    db.expire_all()
    assert db.get(Conversation, session_id).is_demo is True


@pytest.mark.parametrize("is_test", [False, True])
def test_upload_mode_is_server_controlled_and_independent_of_configuration_tests(
    db, config, wav_bytes, monkeypatch, mode, clients, is_test,
):
    from uuid import uuid4

    _, metadata, _ = prepare(db, config, wav_bytes, monkeypatch)
    metadata.update(is_demo=False, is_test=is_test)
    mode(True)
    uploaded = sessions.create_upload(
        db, UploadFile(filename="test.wav", file=io.BytesIO(wav_bytes)), metadata, str(uuid4()),
    )
    assert uploaded["is_demo"] is True
    assert uploaded["is_test"] is is_test
    assert len(api.get("/sessions", params={"include_tests": True})) == 1
    assert len(api.get("/sessions")) == (0 if is_test else 1)


def test_database_preferences_apply_across_connections_without_model_credentials(
    db, pg_engine, monkeypatch, clients,
):
    from sqlalchemy.orm import Session

    from backend.app.models.entities import PlatformRow
    from backend.app.repositories.common import get_demo_mode

    # No persisted preferences yet: defaults match the Administration controls.
    db.delete(db.get(PlatformRow, organization_id()))
    db.commit()
    monkeypatch.setenv("DEMO_MODE", "false")
    assert get_demo_mode(db) is True
    assert sessions.platform_settings(db).demo_mode is True
    assert sessions.platform_settings(db).analytics_data_source == "Demo data"

    def forbidden(*args, **kwargs):
        pytest.fail("Changing data preferences must not check credentials or call a model")

    with monkeypatch.context() as patch:
        patch.setattr(api.llm, "require_model", forbidden)
        response = clients.put("/api/platform/data-settings", json={
            "demo_mode": False, "analytics_data_source": "Live data",
        })
    assert response.status_code == 200
    with Session(pg_engine) as fresh:
        assert get_demo_mode(fresh) is False
        assert sessions.platform_settings(fresh).analytics_data_source == "Live data"
    assert clients.get("/api/platform/settings").json()["demo_mode"] is False
    assert clients.put("/api/platform/data-settings", json={"analytics_data_source": "invalid"}).status_code == 422

    # Saving model defaults with the original client contract preserves both preferences.
    monkeypatch.setattr(api.llm, "require_model", lambda *args: {})
    monkeypatch.setattr(api.llm, "options", lambda *args: {})
    saved = api.put("/platform/settings", json={
        "audio_model": "test/audio", "reasoning_model": "test/reasoning", "max_retries": 1,
    })
    assert saved["demo_mode"] is False
    assert saved["analytics_data_source"] == "Live data"
    # Updating data preferences preserves independently configured processing defaults.
    api.put("/platform/data-settings", json={"demo_mode": True, "analytics_data_source": "Demo data"})
    with Session(pg_engine) as fresh:
        assert get_demo_mode(fresh) is True
        settings = sessions.platform_settings(fresh)
        assert settings.audio_model == "test/audio"
        assert settings.reasoning_model == "test/reasoning"
        assert settings.max_retries == 1

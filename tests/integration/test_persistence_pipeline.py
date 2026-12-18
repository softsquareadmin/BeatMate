import io
from copy import deepcopy
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from starlette.datastructures import UploadFile

from backend.app.ai.orchestration.pipeline import Pipeline
from backend.app.core.database import get_db
from backend.app.core.errors import AppError, LeaseLost
from backend.app.integrations.litellm.client import LLMError
from backend.app.main import app
from backend.app.models.entities import (
    AIUsage,
    AnalysisResult,
    AnalysisRun,
    ConfigVersion,
    Conversation,
    EvidenceReference,
    EvidenceRow,
    ProcessingJob,
    utcnow,
)
from backend.app.repositories.jobs import claim, fenced, heartbeat
from backend.app.schemas.configuration import ConfigWrite
from backend.app.schemas.evidence import EvidencePackage
from backend.app.services import configurations, sessions
from backend.app.services.reports import export_json, export_pdf, report_data

pytestmark = pytest.mark.integration


class TestModeStorage:
    """Explicit TEST MODE storage fixture. Never imported by the real application."""

    __test__ = False
    objects = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def upload(self, bucket, path, stream, size, mime):
        stream.seek(0)
        self.objects[(bucket, path)] = stream.read()

    def download(self, bucket, path):
        return self.objects[(bucket, path)]

    def delete(self, bucket, paths):
        for path in paths:
            self.objects.pop((bucket, path), None)


class TestModeLLM:
    __test__ = False

    def __init__(self, evidence, analysis, fail_pass2=False):
        self.evidence, self.analysis, self.fail_pass2 = evidence, analysis, fail_pass2
        self.calls = []

    def require_model(self, alias, stage):
        return {
            "alias": alias,
            "audio_formats": ["wav", "mp3"],
            "max_output_tokens": 65536,
            "capabilities": {"max_input_tokens": 1048576},
        }

    def audio_part(self, data, fmt):
        return {"type": "input_audio", "input_audio": {"data": "TEST MODE", "format": fmt}}

    def complete(self, alias, messages, schema, max_tokens):
        stage = "pass1" if schema == EvidencePackage else "pass2"
        self.calls.append(stage)
        if stage == "pass2":
            assert "input_audio" not in str(messages)
            if self.fail_pass2:
                self.fail_pass2 = False
                raise LLMError("TEST MODE transient failure", transient=True)
        return deepcopy(self.evidence if stage == "pass1" else self.analysis), {
            "provider_model": "TEST MODE provider",
            "input_tokens": None,
            "output_tokens": None,
            "cost": None,
            "details": {"test_mode": True},
        }


def prepare(db, config, wav_bytes, monkeypatch, outlet_type="retailer"):
    monkeypatch.setattr(sessions, "Storage", TestModeStorage)
    row = configurations.create(db, config)
    configurations.publish(db, UUID(row["id"]) if isinstance(row["id"], str) else row["id"], 0)
    metadata = {
        "configuration_id": row["id"],
        "name": "TEST MODE visit",
        "salesperson": "Test Rep",
        "store": "Test Shop",
        "outlet_type": outlet_type,
        "language": "Tamil + English",
        "conversation_type": "In-store",
        "recording_date": utcnow(),
        "consent": True,
        "is_test": False,
        "territory": "",
    }
    key = str(uuid4())
    result = sessions.create_upload(
        db, UploadFile(filename="test.wav", file=io.BytesIO(wav_bytes)), metadata, key
    )
    return result, metadata, key


def test_configuration_versions_and_optimistic_locking(db, config):
    row = configurations.create(db, config)
    version = configurations.publish(db, row["id"], 0)
    original = deepcopy(version["definition"])
    config.name = "Renamed draft"
    changed = configurations.update(db, row["id"], ConfigWrite(definition=config, expected_revision=0))
    assert changed["revision"] == 1
    assert db.get(ConfigVersion, version["id"]).definition == original
    with pytest.raises(AppError, match="another window"):
        configurations.update(db, row["id"], ConfigWrite(definition=config, expected_revision=0))
    db.rollback()
    published = configurations.publish(db, row["id"], 1)
    assert published["version"] == 2
    assert configurations.publish(db, row["id"], 1)["version"] == 2


def test_idempotent_upload_and_consent(db, config, wav_bytes, monkeypatch):
    session, metadata, key = prepare(db, config, wav_bytes, monkeypatch)
    repeated = sessions.create_upload(
        db, UploadFile(filename="test.wav", file=io.BytesIO(wav_bytes)), metadata, key
    )
    assert repeated["id"] == session["id"]
    assert db.scalar(select(func.count()).select_from(Conversation)) == 1
    metadata["consent"] = False
    unconfirmed = sessions.create_upload(
        db, UploadFile(filename="test.wav", file=io.BytesIO(wav_bytes)), metadata, str(uuid4())
    )
    assert db.get(Conversation, unconfirmed["id"]).consent is False


def test_two_pass_manual_retry_reuses_evidence_and_preserves_previous_reports(
    db, pg_engine, config, evidence, business_analysis, wav_bytes, monkeypatch
):
    session, metadata, _ = prepare(db, config, wav_bytes, monkeypatch)
    llm = TestModeLLM(evidence, business_analysis, fail_pass2=True)
    job_id, token = claim(db, 120)
    pipeline = Pipeline(pg_engine, job_id, token, llm_client=llm, storage_factory=TestModeStorage)
    with pytest.raises(LLMError) as error:
        pipeline.process()
    pipeline.fail(error.value)
    db.expire_all()
    assert db.scalar(select(EvidenceRow).where(EvidenceRow.session_id == session["id"])) is not None
    job = db.get(ProcessingJob, job_id)
    assert job.status == "failed"
    assert claim(db, 120) is None
    assert llm.calls == ["pass1", "pass2"]
    sessions.retry(db, session["id"], job.run_id)
    reservation = claim(db, 120)
    Pipeline(pg_engine, *reservation, llm_client=llm, storage_factory=TestModeStorage).process()
    db.expire_all()
    assert llm.calls == ["pass1", "pass2", "pass2"]
    assert db.scalar(select(func.count()).select_from(EvidenceReference)) == 0
    run_id = job.run_id
    assert db.get(AnalysisRun, run_id).status == "completed"
    assert db.scalar(select(func.count()).select_from(AIUsage)) == 3
    assert db.get(AnalysisRun, run_id).overall_score == 70
    assert db.get(AnalysisRun, run_id).products_accepted_count == 1
    assert db.get(AnalysisRun, run_id).analysis_schema_version == "2.0"
    assert db.get(AnalysisRun, run_id).analysis_policy_snapshot["version"] == 2
    previous_report = deepcopy(db.get(AnalysisResult, run_id).response)
    reanalysis = sessions.reanalyze(db, session["id"], metadata["configuration_id"], str(uuid4()))
    reservation = claim(db, 120)
    Pipeline(pg_engine, *reservation, llm_client=llm, storage_factory=TestModeStorage).process()
    db.expire_all()
    assert llm.calls[-1] == "pass2" and llm.calls.count("pass1") == 1
    assert db.get(AnalysisResult, run_id).response == previous_report
    assert reanalysis["id"] != run_id
    report = report_data(db, session["id"], run_id)
    assert "evidence" not in report
    assert "report" not in report["run"]["config_snapshot"]
    assert len(report["presentation"]["tabs"]) == 7
    assert report["presentation"]["metrics"]["products_discussed"] == 4
    assert "segment_ids" not in str(report["analysis"])
    assert export_pdf(report).startswith(b"%PDF")
    assert b"TEST MODE" in export_json(report)
    sessions.delete_session(db, session["id"])
    assert db.scalar(select(func.count()).select_from(AnalysisRun)) == 0


def test_expired_leases_require_manual_retry(db, pg_engine, config, wav_bytes, monkeypatch):
    prepare(db, config, wav_bytes, monkeypatch)
    job_id, first_token = claim(db, 120)
    assert heartbeat(pg_engine, job_id, first_token, 120)
    job = db.get(ProcessingJob, job_id)
    job.max_attempts = 6  # An older saved budget must not replay a billed request.
    job.lease_until = utcnow() - timedelta(seconds=1)
    db.commit()
    assert claim(db, 120) is None
    db.refresh(job)
    assert job.status == "failed"
    sessions.retry(db, job.session_id, job.run_id)
    assert job.max_attempts == 1
    second_id, second_token = claim(db, 120)
    assert second_id == job_id and second_token != first_token
    with pytest.raises(LeaseLost):
        fenced(db, job_id, first_token)
    db.rollback()
    assert not heartbeat(pg_engine, job_id, first_token, 120)
    assert claim(db, 120) is None


def test_rest_crud_csv_and_history(db, config):
    def override():
        yield db

    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as client:
            created = client.post("/api/configurations", json={"name": "API test"})
            assert created.status_code == 201
            config_id = created.json()["id"]
            assert (
                client.post(
                    f"/api/configurations/{config_id}/publish", json={"expected_revision": 0}
                ).status_code
                == 200
            )
            assert len(client.get(f"/api/configurations/{config_id}/versions").json()) == 1
            product = client.post("/api/knowledge/products", json={"name": "Test rava", "brand": "Test"})
            assert product.status_code == 201
            exported = client.get("/api/knowledge/products/csv/export")
            assert b"Test rava" in exported.content
            imported = client.post(
                "/api/knowledge/products/csv/import",
                files={"file": ("test.csv", b"name,brand\nNew product,Test\n", "text/csv")},
            )
            assert imported.json()["imported"] == 1
            assert client.delete(f"/api/knowledge/products/{product.json()['id']}").status_code == 200
            assert client.get("/api/sessions").json() == []
    finally:
        app.dependency_overrides.clear()

import io
import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from starlette.datastructures import UploadFile

from backend.app.ai.orchestration.pipeline import Pipeline
from backend.app.core.errors import AppError
from backend.app.models.entities import AnalysisRun, Conversation, EvidenceRow, SchemeRow
from backend.app.repositories.common import organization_id
from backend.app.repositories.jobs import claim
from backend.app.schemas.evidence import EvidencePackage
from backend.app.schemas.knowledge import Scheme
from backend.app.services import sessions
from backend.app.services.reports import report_data
from tests.integration.test_persistence_pipeline import TestModeLLM, TestModeStorage, prepare

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("selected", "expected"), [
    ("retailer", {"cascade", "slab"}), ("wholesaler", {"prorated", "slab"}),
])
def test_selected_outlet_survives_upload_analysis_and_reanalysis(
    db, pg_engine, config, evidence, business_analysis, wav_bytes, monkeypatch, selected, expected,
):
    for name, kind in (("prorated", "Prorated (whole slabs)"), ("cascade", "Cascade slab"), ("slab", "Slab")):
        data = Scheme(name=name, scheme_type=kind, terms="Approved test terms").model_dump(mode="json")
        db.add(SchemeRow(organization_id=organization_id(), name=name, data=data))
    db.commit()
    result, metadata, key = prepare(db, config, wav_bytes, monkeypatch, outlet_type=selected)
    session = db.get(Conversation, result["id"])
    assert session.outlet_type == selected
    run = db.scalar(select(AnalysisRun).where(AnalysisRun.session_id == session.id))
    assert {row["name"] for row in run.knowledge_snapshot["schemes"]} == expected

    class CapturingLLM(TestModeLLM):
        inputs = None

        def complete(self, alias, messages, schema, max_tokens):
            if schema is not EvidencePackage:
                self.inputs = json.loads(messages[-1]["content"].split("\n", 1)[1])
            return super().complete(alias, messages, schema, max_tokens)

    llm = CapturingLLM(evidence, business_analysis)
    job_id, token = claim(db, 120)
    Pipeline(pg_engine, job_id, token, llm_client=llm, storage_factory=TestModeStorage).process()
    assert llm.inputs["session"]["outlet_type"] == selected
    assert {row["name"] for row in llm.inputs["business_knowledge"]["schemes"]} == expected
    db.expire_all()
    stored = db.scalar(select(EvidenceRow).where(EvidenceRow.session_id == session.id))
    assert stored.input_snapshot["metadata"]["outlet_type"] == selected
    report = report_data(db, session.id, run.id)
    assert report["session"]["outlet_type"] == selected
    assert report["presentation"]["metadata"]["outlet_type"] == selected
    rerun = sessions.reanalyze(db, session.id, run.configuration_id, str(uuid4()))
    second = db.get(AnalysisRun, rerun["id"])
    assert second.knowledge_snapshot["outlet_type"] == selected
    assert {row["name"] for row in second.knowledge_snapshot["schemes"]} == expected
    with pytest.raises(AppError, match="different request"):
        sessions.create_upload(
            db, UploadFile(filename="test.wav", file=io.BytesIO(wav_bytes)),
            {**metadata, "outlet_type": "retailer" if selected == "wholesaler" else "wholesaler"}, key,
        )


def test_outlet_type_migration_preserves_legacy_visits_and_is_repeatable(pg_engine):
    migration = (Path(__file__).resolve().parents[2] / "database/updates/20261217_outlet_type.sql").read_text()
    with pg_engine.begin() as connection:
        connection.exec_driver_sql("CREATE TEMP TABLE sessions (id INT PRIMARY KEY) ON COMMIT DROP")
        connection.exec_driver_sql("INSERT INTO sessions (id) VALUES (1)")
        connection.exec_driver_sql(migration)
        connection.exec_driver_sql(migration)
        assert connection.exec_driver_sql("SELECT outlet_type FROM sessions WHERE id=1").scalar_one() == "retailer"
        connection.exec_driver_sql("INSERT INTO sessions (id, outlet_type) VALUES (2, 'wholesaler')")
        assert connection.exec_driver_sql("SELECT outlet_type FROM sessions WHERE id=2").scalar_one() == "wholesaler"

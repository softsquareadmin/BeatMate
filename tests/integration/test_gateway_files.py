import pytest
from sqlalchemy import select

from backend.app.ai.orchestration.pipeline import Pipeline
from backend.app.models.entities import GatewayFile
from backend.app.repositories.jobs import claim
from tests.integration.test_persistence_pipeline import TestModeLLM, TestModeStorage, prepare

pytestmark = pytest.mark.integration


class ProviderFileTestLLM(TestModeLLM):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.uploads = []
        self.deletions = []

    def require_model(self, alias, stage):
        model = super().require_model(alias, stage)
        model.update(transport="managed_files")
        return model

    def upload_file(self, alias, data, fmt):
        self.uploads.append((alias, len(data), fmt))
        return "TEST-MODE-managed-file"

    def delete_file(self, file_id):
        self.deletions.append(file_id)

    def wait_for_file(self, file_id):
        pass

    def file_part(self, reference):
        return {"type": "file", "file": {"file_id": reference}}


def test_managed_audio_file_is_tracked_and_cleaned(
    db, pg_engine, config, evidence, business_analysis, wav_bytes, monkeypatch
):
    prepare(db, config, wav_bytes, monkeypatch)
    llm = ProviderFileTestLLM(evidence, business_analysis)
    reservation = claim(db, 120)
    Pipeline(pg_engine, *reservation, llm_client=llm, storage_factory=TestModeStorage).process()
    assert len(llm.uploads) == 1
    assert llm.deletions == ["TEST-MODE-managed-file"]
    assert db.scalar(select(GatewayFile)).status == "deleted"

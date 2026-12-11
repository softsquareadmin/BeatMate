from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.ai.orchestration import pipeline as module
from backend.app.core.errors import AppError
from backend.app.integrations.litellm.client import LLMError
from backend.app.models.entities import AnalysisRun, Conversation
from backend.app.schemas.configuration import PlatformSettings


@pytest.mark.parametrize("failure", ["conflict", "invalid_reference", "truncated", "transient", None])
@pytest.mark.parametrize("effort", [None, "low"])
def test_analysis_makes_one_request_and_records_usage(monkeypatch, config, business_analysis, failure, effort):
    output = deepcopy(business_analysis)
    if failure == "conflict":
        duplicate = output.products[0].model_copy(deep=True)
        duplicate.product_id, duplicate.order_details = "P5", "Conflicting quantity"
        output.products.append(duplicate)
    elif failure == "invalid_reference":
        output.schemes[0].product_ids = ["missing-product"]
    requests, usage = [], []

    class LLM:
        def complete(self, alias, messages, schema, max_tokens, reasoning_effort=None):
            assert reasoning_effort == effort
            requests.append(deepcopy(messages))
            if failure in {"truncated", "transient"}:
                error = LLMError("Output limit reached" if failure == "truncated" else "Provider unavailable",
                                 transient=failure == "transient")
                error.metrics = {"cost": 0.01}
                raise error
            return deepcopy(output), {"cost": 0.01}

    class Database:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def add(self, row):
            usage.append(row)

        def commit(self):
            pass

    monkeypatch.setattr(module, "Session", lambda *args: Database())
    monkeypatch.setattr(module, "fenced", lambda *args: None)
    pipeline = module.Pipeline(None, uuid4(), uuid4(), llm_client=LLM())
    messages = [{"role": "user", "content": "Original conversation and knowledge"}]

    def analyze():
        return pipeline.analyze_business(
            "reasoning", messages, {"max_output_tokens": 1000, "reasoning_effort": effort},
            SimpleNamespace(id=uuid4(), knowledge_snapshot={}), SimpleNamespace(id=uuid4()), 1, config,
        )

    if failure:
        with pytest.raises(AppError):
            analyze()
    else:
        result, _ = analyze()
        assert result == business_analysis
    assert requests == [messages]
    assert len(usage) == 1
    assert usage[0].cost == 0.01
    assert usage[0].retry_count == 0
    assert usage[0].status == ("failed" if failure else "completed")


@pytest.mark.parametrize("error", [
    LLMError("AI response was truncated, blocked or unfinished."),
    LLMError("Provider unavailable", transient=True),
    AppError("Invalid business output"),
])
def test_worker_marks_failure_terminal_even_with_legacy_retry_budget(monkeypatch, error):
    job = SimpleNamespace(run_id=uuid4(), session_id=uuid4(), attempt=1, max_attempts=6,
                          status="running", lease_token=uuid4(), lease_until=module.utcnow())
    run, session = SimpleNamespace(status="pass2"), SimpleNamespace(status="pass2")

    class Database:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, model, row_id):
            assert model in {AnalysisRun, Conversation}
            return run if model == AnalysisRun else session

        def commit(self):
            pass

    monkeypatch.setattr(module, "Session", lambda *args: Database())
    monkeypatch.setattr(module, "fenced", lambda *args: job)
    module.Pipeline(None, uuid4(), uuid4()).fail(error)
    assert job.status == run.status == session.status == "failed"
    assert job.error == run.error == error.message
    assert job.lease_token is None and job.lease_until is None


@pytest.mark.parametrize("legacy_retries", [0, 2, 5])
def test_saved_retry_settings_cannot_enable_automatic_retries(legacy_retries):
    saved = {"audio_model": "test/audio", "reasoning_model": "test/reasoning", "max_retries": legacy_retries}
    assert PlatformSettings.model_validate(saved).max_retries == 0
    assert saved["max_retries"] == legacy_retries

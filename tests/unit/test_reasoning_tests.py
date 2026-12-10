from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.core.analysis_policy import analysis_policy
from backend.app.core.errors import AppError
from backend.app.integrations.litellm.client import LLMError
from backend.app.services import reasoning_tests
from frontend.services import api


@pytest.fixture
def replay(config, evidence):
    return {
        "session_id": str(uuid4()), "source_run_id": str(uuid4()), "evidence_id": str(uuid4()),
        "config": config.model_dump(mode="json"), "policy": analysis_policy(),
        "session_name": "Saved visit", "configuration_id": str(uuid4()), "configuration_version": 1,
        "settings": {"audio_model": "saved-audio", "reasoning_model": "saved-reasoning"},
        "knowledge": {"company": {}, "products": [], "schemes": []}, "metadata": {},
        "package": evidence.model_dump(mode="json"),
    }


class ReasoningOnlyClient:
    # No upload_file, audio_part, storage access, or first-pass implementation.
    def __init__(self, output):
        self.output = output
        self.calls = []

    def require_model(self, alias, stage):
        assert stage == "pass2"
        return {"max_output_tokens": 16384, "capabilities": {"max_input_tokens": 200000}}

    def options(self, alias):
        return {"api_key": "TEST-KEY"}

    def complete(self, alias, messages, schema, max_tokens):
        self.calls.append((alias, messages))
        return self.output, {"input_tokens": 123, "output_tokens": 45, "cost": 0.01}


def test_replay_calls_only_second_model_and_preserves_context(replay, business_analysis):
    import copy

    before = copy.deepcopy(replay)
    client = ReasoningOnlyClient(business_analysis)
    result = reasoning_tests.run_test(replay, "anthropic/test", client)
    assert result["status"] == "passed"
    assert result["metrics"]["input_tokens"] == 123
    assert len(client.calls) == 1
    assert client.calls[0][0] == "anthropic/test"
    assert '"conversation_evidence"' in client.calls[0][1][1]["content"]
    assert all(isinstance(message["content"], str) for message in client.calls[0][1])
    assert replay == before


def test_validation_failure_retains_output_and_stops_at_retry_limit(replay, business_analysis):
    business_analysis.evaluations = []
    client = ReasoningOnlyClient(business_analysis)
    result = reasoning_tests.run_test(replay, "openai/test", client)
    assert result["status"] == "validation_failed"
    assert "every configured criterion" in result["error"]
    assert result["output"]["evaluations"] == []
    assert result["metrics"]["output_tokens"] == 45 * 3
    assert result["metrics"]["input_tokens"] == 123 * 3
    assert result["metrics"]["cost"] == 0.03
    assert len(client.calls) == len(result["attempts"]) == 3
    assert all(a["status"] == "validation_failed" for a in result["attempts"])
    assert all(a["output"]["evaluations"] == [] for a in result["attempts"])


def test_validation_error_is_corrected_before_returning_report(replay, business_analysis):
    import copy

    invalid = copy.deepcopy(business_analysis)
    invalid.evaluations = []

    class Client(ReasoningOnlyClient):
        def complete(self, *args):
            self.output = invalid if not self.calls else business_analysis
            return super().complete(*args)

    result = reasoning_tests.run_test(replay, "openai/test", Client(None))
    assert result["status"] == "passed" and result["error"] is None
    assert result["report"]
    assert [a["status"] for a in result["attempts"]] == ["validation_failed", "passed"]
    request = result["request"]["messages"]
    assert request[-2]["role"] == "assistant" and '"evaluations": []' in request[-2]["content"]
    assert "every configured criterion" in request[-1]["content"]
    assert result["metrics"]["output_tokens"] == 90
    assert result["metrics"]["cost"] == 0.02


def test_failed_correction_preserves_prior_usage_and_does_not_retry_provider_error(replay, business_analysis):
    business_analysis.evaluations = []

    class Client(ReasoningOnlyClient):
        def complete(self, *args):
            if self.calls:
                self.calls.append(args)
                raise LLMError("Output limit reached")
            return super().complete(*args)

    result = reasoning_tests.run_test(replay, "openai/test", Client(business_analysis))
    assert result["status"] == "failed"
    assert result["error"] == "Output limit reached"
    assert len(result["attempts"]) == 2
    assert result["attempts"][0]["metrics"]["cost"] == 0.01
    assert result["metrics"]["cost"] is None  # Missing usage is never reported as zero.


def test_provider_failure_is_reported_without_a_retry(replay):
    class Failed(ReasoningOnlyClient):
        def complete(self, *args):
            self.calls.append(args)
            raise LLMError("Provider request failed")

    client = Failed(None)
    result = reasoning_tests.run_test(replay, "anthropic/test", client)
    assert result["status"] == "failed"
    assert result["output"] is None
    assert result["error"] == "Provider request failed"
    assert len(client.calls) == 1


def test_model_test_forwards_effort_without_inheriting_source_effort(replay, business_analysis):
    class Client(ReasoningOnlyClient):
        def validate_reasoning_effort(self, alias, effort):
            assert effort == "low"

        def complete(self, alias, messages, schema, max_tokens, reasoning_effort=None):
            assert reasoning_effort == "low"
            return super().complete(alias, messages, schema, max_tokens)

    replay["settings"]["reasoning_effort"] = "high"
    result = reasoning_tests.run_test(replay, "anthropic/test", Client(business_analysis), reasoning_effort="low")
    assert result["status"] == "passed"
    assert result["reasoning_effort"] == "low"
    assert result["request"]["reasoning_effort"] == "low"
    assert result["context"]["settings"]["reasoning_effort"] == "high"


def test_missing_evidence_never_falls_back_to_audio(monkeypatch):
    session_id = uuid4()
    monkeypatch.setattr(reasoning_tests, "owned", lambda *args: SimpleNamespace(id=session_id))
    db = SimpleNamespace(scalar=lambda query: None)
    with pytest.raises(AppError, match="no saved first-pass evidence"):
        reasoning_tests.load_input(db, session_id)


def test_loader_uses_saved_context_without_database_writes(monkeypatch, replay):
    session = SimpleNamespace(id=uuid4(), name="Saved conversation")
    evidence = SimpleNamespace(id=uuid4(), package=replay["package"], input_snapshot={"metadata": {"store": "Test"}})
    run = SimpleNamespace(id=uuid4(), config_snapshot=replay["config"],
                          analysis_policy_snapshot=replay["policy"], knowledge_snapshot=replay["knowledge"],
                          configuration_id=uuid4(), configuration_version=1, settings_snapshot={})
    rows = iter([evidence, run])
    db = SimpleNamespace(scalar=lambda query: next(rows))
    monkeypatch.setattr(reasoning_tests, "owned", lambda *args: session)
    loaded = reasoning_tests.load_input(db, session.id, run.id)
    assert loaded["evidence_id"] == str(evidence.id)
    assert loaded["source_run_id"] == str(run.id)
    assert loaded["metadata"] == {"store": "Test"}
    assert loaded["package"] == replay["package"]


def test_api_closes_database_before_inference_and_rejects_changed_evidence(monkeypatch, replay):
    state = {"open": False, "calls": 0}

    @contextmanager
    def connection():
        state["open"] = True
        yield object()
        state["open"] = False

    def run(context, alias, reasoning_effort=None):
        assert not state["open"]
        assert alias == "anthropic/test"
        state["calls"] += 1
        return {"status": "passed"}

    monkeypatch.setattr(api, "_db", connection)
    monkeypatch.setattr(reasoning_tests, "load_input", lambda *args: replay)
    monkeypatch.setattr(reasoning_tests, "run_test", run)
    body = {**replay, "model_alias": "anthropic/test"}
    assert api.post("/platform/reasoning-test", json=body)["status"] == "passed"
    with pytest.raises(AppError, match="evidence changed"):
        api.post("/platform/reasoning-test", json={**body, "evidence_id": str(uuid4())})
    assert state["calls"] == 1


def test_invalid_session_id_is_rejected():
    with pytest.raises(AppError, match="valid session ID"):
        reasoning_tests.load_input(None, "not-a-uuid")


@pytest.mark.parametrize("status", ["failed", "validation_failed"])
def test_invalid_test_cannot_be_saved(status):
    with pytest.raises(AppError, match="passed validation"):
        reasoning_tests.save_result(None, {"status": status})

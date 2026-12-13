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


def test_validation_failure_retains_output_without_an_automatic_retry(replay, business_analysis):
    business_analysis.evaluations = []
    client = ReasoningOnlyClient(business_analysis)
    result = reasoning_tests.run_test(replay, "openai/test", client)
    assert result["status"] == "validation_failed"
    assert "every configured criterion" in result["error"]
    assert result["output"]["evaluations"] == []
    assert result["metrics"]["output_tokens"] == 45
    assert result["metrics"]["input_tokens"] == 123
    assert result["metrics"]["cost"] == 0.01
    assert len(client.calls) == len(result["attempts"]) == 1
    assert all(a["status"] == "validation_failed" for a in result["attempts"])
    assert all(a["output"]["evaluations"] == [] for a in result["attempts"])


def test_validation_error_does_not_request_a_corrected_report(replay, business_analysis):
    import copy

    invalid = copy.deepcopy(business_analysis)
    invalid.evaluations = []

    class Client(ReasoningOnlyClient):
        def complete(self, *args):
            self.output = invalid if not self.calls else business_analysis
            return super().complete(*args)

    client = Client(None)
    result = reasoning_tests.run_test(replay, "openai/test", client)
    assert result["status"] == "validation_failed"
    assert "report" not in result
    assert len(client.calls) == 1
    assert [a["status"] for a in result["attempts"]] == ["validation_failed"]
    assert result["metrics"]["output_tokens"] == 45
    assert result["metrics"]["cost"] == 0.01


def test_validation_failure_preserves_usage_without_another_provider_call(replay, business_analysis):
    business_analysis.evaluations = []

    class Client(ReasoningOnlyClient):
        def complete(self, *args):
            if self.calls:
                self.calls.append(args)
                raise LLMError("Output limit reached")
            return super().complete(*args)

    result = reasoning_tests.run_test(replay, "openai/test", Client(business_analysis))
    assert result["status"] == "validation_failed"
    assert "every configured criterion" in result["error"]
    assert len(result["attempts"]) == 1
    assert result["attempts"][0]["metrics"]["cost"] == 0.01
    assert result["metrics"]["cost"] == 0.01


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


def test_new_test_repairs_truncated_reference_with_one_call(replay, business_analysis):
    from tests.unit.test_scheme_reference_repair import CATALOGUE_ID, TRUNCATED_ID

    scheme = business_analysis.schemes[0]
    scheme.catalogue_scheme_id = TRUNCATED_ID
    scheme.approved_terms = "Approved offer terms"
    replay["knowledge"]["schemes"] = [{
        "id": CATALOGUE_ID, "name": scheme.scheme_name, "terms": scheme.approved_terms,
    }]
    client = ReasoningOnlyClient(business_analysis)
    result = reasoning_tests.run_test(replay, "test/reasoning", client)
    assert result["status"] == "passed"
    assert result["output"]["schemes"][0]["catalogue_scheme_id"] == TRUNCATED_ID
    assert result["report"]["analysis"]["schemes"][0]["catalogue_scheme_id"] == CATALOGUE_ID
    assert result["reference_repairs"] == [{
        "scheme_id": scheme.scheme_id, "supplied_id": TRUNCATED_ID, "catalogue_scheme_id": CATALOGUE_ID,
    }]
    assert len(client.calls) == len(result["attempts"]) == 1


def test_revalidation_recovers_old_response_without_provider_access_or_changed_usage(
    monkeypatch, replay, business_analysis,
):
    import copy

    from tests.unit.test_scheme_reference_repair import CATALOGUE_ID, TRUNCATED_ID

    scheme = business_analysis.schemes[0]
    scheme.catalogue_scheme_id = TRUNCATED_ID
    scheme.approved_terms = "Approved offer terms"
    replay["knowledge"]["schemes"] = [{
        "id": CATALOGUE_ID, "name": scheme.scheme_name, "terms": scheme.approved_terms,
    }]
    result = {
        **{key: replay[key] for key in ("session_id", "source_run_id", "evidence_id")},
        "context": copy.deepcopy(replay), "status": "validation_failed", "error": "Unknown catalogue scheme",
        "output": business_analysis.model_dump(mode="json"), "test_id": str(uuid4()),
        "metrics": {"cost": 0.248256, "input_tokens": 17674, "output_tokens": 29566,
                    "details": {"validation_failure": True}}, "elapsed_seconds": 117.83,
        "attempts": [{"status": "validation_failed", "error": "Unknown catalogue scheme"}],
    }
    original = copy.deepcopy(result)

    class NoProviderAccess:
        def __getattr__(self, key):
            raise AssertionError("Revalidation must not access the model client")

    monkeypatch.setattr(reasoning_tests, "llm", NoProviderAccess())
    recovered = reasoning_tests.revalidate_result(result, replay)
    assert recovered["status"] == "passed" and recovered["error"] is None
    assert recovered["report"]["analysis"]["schemes"][0]["catalogue_scheme_id"] == CATALOGUE_ID
    assert recovered["revalidation"] == {"status": "passed", "error": None, "additional_ai_calls": 0}
    assert recovered["reference_repairs"][0]["catalogue_scheme_id"] == CATALOGUE_ID
    for key in ("output", "metrics", "attempts", "elapsed_seconds", "test_id"):
        assert recovered[key] == original[key]
    assert result == original


def test_revalidation_route_reloads_original_snapshot_and_still_rejects_invalid_output(
    monkeypatch, replay, business_analysis,
):
    business_analysis.evaluations = []
    result = {
        **{key: replay[key] for key in ("session_id", "source_run_id", "evidence_id")},
        "status": "validation_failed", "output": business_analysis.model_dump(mode="json"),
        "metrics": {"cost": 0.01}, "context": {"knowledge": "Untrusted modified snapshot"},
    }

    @contextmanager
    def connection():
        yield object()

    monkeypatch.setattr(api, "_db", connection)
    loaded = []

    def load(db, session_id, source_run_id):
        loaded.append((session_id, source_run_id))
        return replay

    monkeypatch.setattr(reasoning_tests, "load_input", load)
    recovered = api.post("/platform/reasoning-test/revalidate", json=result)
    assert loaded == [(replay["session_id"], replay["source_run_id"])]
    assert recovered["context"] == replay
    assert recovered["status"] == "validation_failed"
    assert "every configured criterion" in recovered["error"]
    assert "report" not in recovered
    assert recovered["metrics"] == result["metrics"]
    with pytest.raises(AppError, match="evidence changed"):
        api.post("/platform/reasoning-test/revalidate", json={**result, "evidence_id": str(uuid4())})


@pytest.mark.parametrize("status,output", [("passed", {}), ("failed", {}), ("validation_failed", None)])
def test_revalidation_requires_a_failed_retained_response(status, output):
    with pytest.raises(AppError, match="failed validation"):
        reasoning_tests.revalidate_result({"status": status, "output": output}, {})


def test_explicit_save_persists_repaired_reference_and_original_paid_usage(monkeypatch, replay, business_analysis):
    from backend.app.models.entities import AIUsage, AnalysisResult, AnalysisRun, utcnow
    from tests.unit.test_scheme_reference_repair import CATALOGUE_ID, TRUNCATED_ID

    scheme = business_analysis.schemes[0]
    scheme.catalogue_scheme_id, scheme.approved_terms = TRUNCATED_ID, "Approved offer terms"
    replay["knowledge"]["schemes"] = [{
        "id": CATALOGUE_ID, "name": scheme.scheme_name, "terms": scheme.approved_terms,
    }]
    generated = reasoning_tests.run_test(replay, "test/reasoning", ReasoningOnlyClient(business_analysis))
    # Simulate the retained paid attempt produced by the old validator.
    generated.update(status="validation_failed", error="Unknown catalogue scheme")
    generated["attempts"][0].update(status="validation_failed", error=generated["error"])
    result = reasoning_tests.revalidate_result(generated, replay)
    source = SimpleNamespace(
        id=uuid4(), organization_id=uuid4(), is_demo=False, salesperson="Rep", store="Shop", address="",
        language="English", conversation_type="Retail", territory="", recording_date=utcnow(),
        consent=True, consent_recorded_at=None,
    )
    source_run = SimpleNamespace(id=uuid4(), configuration_id=uuid4())
    evidence = SimpleNamespace(id=uuid4(), input_snapshot={}, model_alias="saved-audio",
                               provider_model="saved-audio", prompt_version="original")
    audio = SimpleNamespace(original_filename="test.wav", bucket="test", object_path="original.wav",
                            size_bytes=4, mime_type="audio/wav", duration_seconds=1, checksum="test")
    scalar_rows = iter([None, evidence, source_run, audio])
    added, committed = [], []
    db = SimpleNamespace(
        scalar=lambda query: next(scalar_rows), execute=lambda *args: None, add=added.append,
        flush=lambda: None, commit=lambda: committed.append(True),
    )
    monkeypatch.setattr(reasoning_tests, "owned", lambda *args, **kwargs: source)

    class Storage:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def download(self, *args):
            return b"test"

        def upload(self, *args):
            pass

    reasoning_tests.save_result(db, result, Storage)
    assert committed == [True]
    saved = next(row for row in added if isinstance(row, AnalysisResult))
    assert saved.response["schemes"][0]["catalogue_scheme_id"] == CATALOGUE_ID
    assert result["output"]["schemes"][0]["catalogue_scheme_id"] == TRUNCATED_ID
    usage = [row for row in added if isinstance(row, AIUsage)]
    assert len(usage) == 1
    assert usage[0].cost == generated["metrics"]["cost"]
    assert usage[0].retry_count == 0 and usage[0].status == "failed"
    run = next(row for row in added if isinstance(row, AnalysisRun))
    assert run.supplementary_data["model_test"]["reference_repairs"] == result["reference_repairs"]
    assert run.supplementary_data["model_test"]["revalidation"]["additional_ai_calls"] == 0


def test_model_test_snapshot_matches_openai_strict_outgoing_schema(replay, business_analysis):
    class Client(ReasoningOnlyClient):
        def require_model(self, alias, stage):
            return {**super().require_model(alias, stage), "model": "openai/gpt-6.1-sol"}

    result = reasoning_tests.run_test(replay, "beatmate-reasoning", Client(business_analysis))
    assert result["status"] == "passed"
    schema = result["request"]["schema"]["$defs"]["CompetitiveObjection"]
    assert "objection_label" in schema["required"]
    assert "default" not in schema["properties"]["objection_label"]

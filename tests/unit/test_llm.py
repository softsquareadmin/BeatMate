import json
from types import SimpleNamespace

import pytest
import yaml

from backend.app.core.settings import Settings
from backend.app.integrations.litellm.client import LLMClient, LLMError
from backend.app.schemas.evidence import EvidencePackage


class FakeSDK:
    """Explicit TEST MODE SDK; never calls an AI provider."""

    def __init__(self):
        self.calls = []
        self.metadata = {
            "gemini/audio": {
                "supports_audio_input": True,
                "supports_response_schema": True,
                "mode": "chat",
                "max_input_tokens": 100000,
            },
            "openai/text": {
                "supports_audio_input": False,
                "supports_response_schema": True,
                "mode": "chat",
                "max_input_tokens": 100000,
            },
        }
        self.response = {}
        self.error = None
        self.cost = 0.01

    def get_model_info(self, model):
        self.calls.append(("metadata", model))
        return self.metadata.get(model, {})

    def completion(self, **kwargs):
        self.calls.append(("completion", kwargs))
        if self.error:
            raise self.error
        return self.response

    def completion_cost(self, **kwargs):
        return self.cost

    def create_file(self, **kwargs):
        self.calls.append(("create_file", kwargs))
        return SimpleNamespace(id="https://generativelanguage.googleapis.com/v1beta/files/TEST")

    def file_delete(self, **kwargs):
        self.calls.append(("file_delete", kwargs))

    def file_retrieve(self, **kwargs):
        self.calls.append(("file_retrieve", kwargs))
        return {"status": "processed"}


@pytest.fixture
def sdk_client(tmp_path):
    registry = tmp_path / "models.yaml"
    registry.write_text(
        yaml.safe_dump(
            {
                "audio": {"model": "gemini/audio", "api_key_env": "GEMINI_API_KEY"},
                "text": {"model": "openai/text", "api_key_env": "OPENAI_API_KEY"},
                "unknown": {"model": "gemini/unknown", "api_key_env": "GEMINI_API_KEY"},
            }
        ),
        encoding="utf-8",
    )
    sdk = FakeSDK()
    return LLMClient(
        Settings(_env_file=None, gemini_api_key="TEST-PROVIDER-KEY", model_config_file=str(registry)), sdk
    )


def response(evidence, finish="stop"):
    return {
        "model": "actual-provider-id",
        "choices": [{"finish_reason": finish, "message": {"content": evidence.model_dump_json()}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
    }


def test_model_registry_filtered_by_sdk_metadata_and_cached(sdk_client):
    result = sdk_client.discover()
    assert [m["alias"] for m in result["models"] if m["audio_eligible"]] == ["audio"]
    assert [m["alias"] for m in result["models"] if m["reasoning_eligible"]] == ["audio", "text"]
    assert result["access_verified"] is False
    sdk_client.discover()
    assert len(sdk_client.sdk.calls) == 3
    sdk_client.discover(refresh=True)
    assert len(sdk_client.sdk.calls) == 6


def test_uncertain_audio_metadata_fails_closed(sdk_client):
    sdk_client.sdk.metadata["gemini/audio"]["supports_audio_input"] = None
    assert not sdk_client.discover()["models"][0]["audio_eligible"]


def test_direct_sdk_preserves_audio_schema_and_disables_retries(sdk_client, evidence):
    sdk_client.sdk.response = response(evidence)
    part = sdk_client.audio_part(b"TEST AUDIO", "wav")
    package, metrics = sdk_client.complete(
        "audio", [{"role": "user", "content": [part]}], EvidencePackage, 1000
    )
    assert package == evidence
    options = next(call[1] for call in sdk_client.sdk.calls if call[0] == "completion")
    assert options["model"] == "gemini/audio"
    assert options["api_key"] == "TEST-PROVIDER-KEY"
    assert options["num_retries"] == 0 and options["drop_params"] is False
    assert options["response_format"]["json_schema"]["strict"]
    assert options["messages"][0]["content"][0]["type"] == "input_audio"
    assert metrics["provider_model"] == "actual-provider-id"
    assert metrics["cost"] == 0.01 and metrics["details"]["cost_type"] == "estimated"
    assert "reasoning_effort" not in options


def test_luna_high_effort_is_sent_to_sdk_and_recorded_in_usage(sdk_client, evidence):
    from pathlib import Path

    registry = Path(sdk_client.settings.model_config_file)
    entries = yaml.safe_load(registry.read_text(encoding="utf-8"))
    entries["openai/gpt-6-luna"] = {
        "model": "openai/gpt-6-luna", "api_key_env": "OPENAI_API_KEY", "reasoning_effort": "high",
    }
    registry.write_text(yaml.safe_dump(entries), encoding="utf-8")
    sdk_client.settings.openai_api_key = "TEST-OPENAI"
    sdk_client.sdk.response = response(evidence)
    _, metrics = sdk_client.complete("openai/gpt-6-luna", [], EvidencePackage, 1000)
    options = next(call[1] for call in sdk_client.sdk.calls if call[0] == "completion")
    assert options["reasoning_effort"] == "high"
    assert options["model"] == "openai/gpt-6-luna"
    assert metrics["details"]["reasoning_effort"] == "high"
    assert "reasoning_effort" not in sdk_client.options("openai/gpt-6-luna")


@pytest.mark.parametrize("status, transient", [(400, False), (401, False), (429, True), (503, True)])
def test_sdk_errors_never_fabricate_success(sdk_client, status, transient):
    error = RuntimeError("TEST MODE error")
    error.status_code = status
    sdk_client.sdk.error = error
    with pytest.raises(LLMError) as failure:
        sdk_client.complete("audio", [], EvidencePackage, 1000)
    assert failure.value.transient == transient
    assert "TEST MODE error" not in str(failure.value)


def test_truncated_output_rejected(sdk_client, evidence):
    sdk_client.sdk.response = response(evidence, "length")
    with pytest.raises(LLMError, match="truncated"):
        sdk_client.complete("audio", [], EvidencePackage, 1000)


def test_explicit_effort_overrides_registry_and_is_recorded(sdk_client, evidence, monkeypatch):
    entry = sdk_client.entry
    monkeypatch.setattr(sdk_client, "entry", lambda alias: {**entry(alias), "reasoning_effort": "high"})
    sdk_client.sdk.metadata["gemini/audio"]["supports_reasoning"] = True
    sdk_client.sdk.response = response(evidence)
    _, metrics = sdk_client.complete("audio", [], EvidencePackage, 1000, reasoning_effort="low")
    options = next(call[1] for call in sdk_client.sdk.calls if call[0] == "completion")
    assert options["reasoning_effort"] == "low"
    assert metrics["details"]["reasoning_effort"] == "low"


def test_unsupported_effort_is_rejected_before_inference(sdk_client):
    from backend.app.core.errors import AppError

    with pytest.raises(AppError, match="does not support reasoning effort"):
        sdk_client.complete("audio", [], EvidencePackage, 1000, reasoning_effort="high")
    assert not any(call[0] == "completion" for call in sdk_client.sdk.calls)


def test_effort_choices_respect_model_capabilities(sdk_client):
    metadata = sdk_client.sdk.metadata["gemini/audio"]
    metadata.update(supports_reasoning=True, supports_medium_reasoning_effort=False,
                    supports_xhigh_reasoning_effort=True)
    model = sdk_client.describe_model("audio", sdk_client.entry("audio"))
    assert model["reasoning_efforts"] == ["low", "high"]
    assert sdk_client.describe_model("unknown", sdk_client.entry("unknown"))["reasoning_efforts"] == []


def test_sdk_files_use_provider_key_and_native_reference(sdk_client):
    reference = sdk_client.upload_file("audio", b"TEST AUDIO", "wav")
    assert sdk_client.file_part(reference)["file"]["file_id"].endswith("/files/TEST")
    assert sdk_client.file_part(reference)["file"]["format"] == "audio/wav"
    sdk_client.wait_for_file(reference)
    sdk_client.delete_file(reference)
    creation = next(call[1] for call in sdk_client.sdk.calls if call[0] == "create_file")
    deletion = next(call[1] for call in sdk_client.sdk.calls if call[0] == "file_delete")
    assert creation["custom_llm_provider"] == deletion["custom_llm_provider"] == "gemini"
    assert deletion["api_key"] == "TEST-PROVIDER-KEY"


@pytest.mark.parametrize(
    "status, transient, guidance",
    [
        (402, False, "https://ai.studio/projects"),
        (401, False, "API key"),
        (403, False, "permissions"),
        (413, False, "smaller recording"),
        (429, True, "rate limit or quota"),
        (503, True, "temporarily unavailable"),
        (400, False, "file-input support"),
    ],
)
def test_file_upload_errors_explain_provider_failure_without_exposing_secrets(
    sdk_client, monkeypatch, status, transient, guidance
):
    error = RuntimeError("Sensitive provider response: TEST-PROVIDER-KEY")
    error.status_code = status

    def fail_upload(**kwargs):
        raise error

    monkeypatch.setattr(sdk_client.sdk, "create_file", fail_upload)
    with pytest.raises(LLMError) as failure:
        sdk_client.upload_file("audio", b"TEST AUDIO", "wav")
    assert failure.value.http_status == status
    assert failure.value.transient is transient
    assert guidance in str(failure.value)
    assert "gemini/audio" in str(failure.value)
    assert f"HTTP {status}" in str(failure.value)
    assert "TEST-PROVIDER-KEY" not in str(failure.value)
    assert failure.value.__cause__ is error


def test_invalid_output_retains_usage(sdk_client, evidence):
    sdk_client.sdk.response = response(evidence)
    sdk_client.sdk.response["choices"][0]["message"]["content"] = "not JSON"
    with pytest.raises(LLMError) as failure:
        sdk_client.complete("audio", [], EvidencePackage, 1000)
    assert failure.value.metrics["input_tokens"] == 10


def test_missing_credentials_fail_before_inference(sdk_client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    sdk_client.settings.gemini_api_key = ""
    assert sdk_client.discover()["models"][0]["credential_configured"] is False
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        sdk_client.complete("audio", [], EvidencePackage, 1000)
    assert not any(call[0] == "completion" for call in sdk_client.sdk.calls)


def test_unavailable_cost_stays_null(sdk_client, evidence):
    sdk_client.sdk.response = response(evidence)
    sdk_client.sdk.cost = None
    _, metrics = sdk_client.complete("audio", [], EvidencePackage, 1000)
    assert metrics["cost"] is None and metrics["details"]["cost_type"] == "unavailable"


def test_invalid_registry_reports_configuration_error(sdk_client):
    sdk_client.settings.model_config_file = "nonexistent-model-registry.yaml"
    with pytest.raises(LLMError, match="registry"):
        sdk_client.discover()


def test_failed_request_retains_effort_without_credentials(sdk_client):
    sdk_client.sdk.metadata["gemini/audio"]["supports_reasoning"] = True
    error = RuntimeError("SECRET API KEY AND RAW REQUEST")
    error.status_code = 400
    sdk_client.sdk.error = error
    with pytest.raises(LLMError) as failed:
        sdk_client.complete("audio", [], EvidencePackage, 1000, reasoning_effort="high")
    assert failed.value.metrics["details"]["reasoning_effort"] == "high"
    assert failed.value.metrics["details"]["http_status"] == 400
    assert "SECRET" not in str(failed.value) + json.dumps(failed.value.metrics)


def test_rate_limit_error_preserves_quota_and_delay_without_raw_provider_data(sdk_client):
    error = RuntimeError("SECRET provider key and conversation text")
    error.status_code = 429
    error.message = "SECRET provider key and conversation text"
    error.body = {"error": {
        "status": "RESOURCE_EXHAUSTED", "message": error.message,
        "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{
                "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaValue": "20",
                "description": "SECRET", "quotaDimensions": {"customer": "SECRET"},
            }]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "45.1s"},
        ],
    }}
    error.response = SimpleNamespace(headers={"Retry-After": "10", "Authorization": "SECRET"})
    sdk_client.sdk.error = error
    with pytest.raises(LLMError) as failed:
        sdk_client.complete("audio", [], EvidencePackage, 1000)
    failure = failed.value
    assert failure.http_status == 429
    assert "rate limit or quota" in failure.message
    assert "gemini/audio" in failure.message
    assert "46 seconds" in failure.message
    assert "audio/schema compatibility" not in failure.message
    assert "https://aistudio.google.com/rate-limit" in failure.message
    assert failure.metrics["details"] == {
        "request_model": "gemini/audio", "http_status": 429, "failure_kind": "rate_limit_or_quota",
        "retry_after_seconds": 46, "provider_status": "RESOURCE_EXHAUSTED", "quota_violations": [{
            "quota_metric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
            "quota_id": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quota_limit": 20,
        }],
    }
    assert "SECRET" not in failure.message + json.dumps(failure.metrics)
    assert "cost" not in failure.metrics and "input_tokens" not in failure.metrics
    calls = [call for call in sdk_client.sdk.calls if call[0] == "completion"]
    assert len(calls) == 1 and calls[0][1]["num_retries"] == 0


@pytest.mark.parametrize("source", ["body", "response", "message"])
def test_rate_limit_diagnostics_use_available_sdk_error_shape(sdk_client, source):
    error = RuntimeError("SECRET")
    error.status_code = 429
    payload = {"error": {"status": "RESOURCE_EXHAUSTED", "message": "SECRET", "details": [{
        "@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s",
    }]}}
    if source == "body":
        error.body = json.dumps(payload)
    elif source == "response":
        error.response = SimpleNamespace(headers={}, json=lambda: payload)
    else:
        error.message = "GeminiException: " + json.dumps(payload)
    sdk_client.sdk.error = error
    with pytest.raises(LLMError) as failed:
        sdk_client.complete("audio", [], EvidencePackage, 1000)
    assert failed.value.metrics["details"]["retry_after_seconds"] == 12
    assert "SECRET" not in failed.value.message + json.dumps(failed.value.metrics)


def test_insufficient_quota_is_not_presented_as_waiting_a_few_seconds(sdk_client):
    sdk_client.settings.openai_api_key = "TEST-KEY"
    error = RuntimeError("SECRET")
    error.status_code = 429
    error.body = {"error": {"code": "insufficient_quota", "message": "SECRET"}}
    error.headers = {"retry-after": "1"}
    sdk_client.sdk.error = error
    with pytest.raises(LLMError) as failed:
        sdk_client.complete("text", [], EvidencePackage, 1000)
    assert failed.value.metrics["details"]["failure_kind"] == "insufficient_quota"
    assert "billing and usage limits" in failed.value.message
    assert "waiting" not in failed.value.message
    assert "aistudio" not in failed.value.message


@pytest.mark.parametrize("delay,expected", [("3.2", 4), ("0", 0), ("-1", None), ("NaN", None), ("SECRET", None)])
def test_retry_after_headers_are_numeric_and_do_not_leak(sdk_client, delay, expected):
    error = RuntimeError("SECRET")
    error.status_code = 429
    error.headers = {"Retry-After": delay}
    sdk_client.sdk.error = error
    with pytest.raises(LLMError) as failed:
        sdk_client.complete("audio", [], EvidencePackage, 1000)
    assert failed.value.metrics["details"].get("retry_after_seconds") == expected
    assert "SECRET" not in failed.value.message + json.dumps(failed.value.metrics)


def test_malformed_rate_limit_metadata_keeps_original_failure(sdk_client):
    error = RuntimeError("SECRET")
    error.status_code = 429
    error.body = {"error": {"details": [None, "SECRET", {"@type": "unknown", "message": "SECRET"}]}}
    error.message = "not json SECRET {bad data}"
    sdk_client.sdk.error = error
    with pytest.raises(LLMError) as failed:
        sdk_client.complete("audio", [], EvidencePackage, 1000)
    assert failed.value.http_status == 429
    assert failed.value.metrics["details"]["failure_kind"] == "rate_limit_or_quota"
    assert "SECRET" not in failed.value.message + json.dumps(failed.value.metrics)


def test_gemini_monthly_project_spend_cap_has_specific_guidance(sdk_client):
    error = RuntimeError("SECRET")
    error.status_code = 429
    error.body = {"error": {
        "code": 429, "status": "RESOURCE_EXHAUSTED",
        "message": "Your project has exceeded its monthly spending cap. SECRET",
    }}
    sdk_client.sdk.error = error
    with pytest.raises(LLMError) as failed:
        sdk_client.complete("audio", [], EvidencePackage, 1000)
    assert failed.value.metrics["details"]["failure_kind"] == "project_spend_cap"
    assert "monthly spending cap" in failed.value.message
    assert "https://aistudio.google.com/spend" in failed.value.message
    assert "even if the billing account has credits" in failed.value.message
    assert "Retry after the limit resets" not in failed.value.message
    assert "SECRET" not in failed.value.message + json.dumps(failed.value.metrics)

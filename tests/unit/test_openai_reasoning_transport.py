import json

import httpx
import pytest

from backend.app.core.settings import Settings
from backend.app.integrations.litellm.client import LLMClient
from backend.app.schemas.evidence import EvidencePackage


@pytest.mark.parametrize("effort", ["high", "max"])
def test_luna_effort_routes_to_correct_endpoint_with_strict_schema(evidence, monkeypatch, effort):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm

    calls = []

    def send(client, request, *args, **kwargs):
        body = json.loads(request.content)
        calls.append(request.url.path)
        assert body["model"] == "gpt-6-luna"
        if effort == "max":
            assert request.url.path == "/v1/responses"
            assert body["reasoning"]["effort"] == "max"
            assert body["text"]["format"]["type"] == "json_schema"
            assert body["text"]["format"]["strict"] is True
            assert body["text"]["format"]["schema"] == EvidencePackage.model_json_schema()
            assert "input" in body and body["max_output_tokens"] == 1000
            payload = {
                "id": "resp_TEST", "object": "response", "created_at": 1,
                "model": "gpt-6-luna", "status": "completed",
                "output": [{"type": "message", "id": "msg_TEST", "role": "assistant",
                            "status": "completed", "content": [{"type": "output_text",
                            "text": evidence.model_dump_json(), "annotations": []}]}],
                "usage": {"input_tokens": 10, "output_tokens": 20, "total_tokens": 30,
                          "input_tokens_details": {"cached_tokens": 0},
                          "output_tokens_details": {"reasoning_tokens": 5}},
            }
        else:
            assert request.url.path == "/v1/chat/completions"
            assert body["reasoning_effort"] == "high"
            assert body["response_format"]["json_schema"]["strict"] is True
            payload = {
                "id": "chatcmpl_TEST", "object": "chat.completion", "created": 1,
                "model": "gpt-6-luna",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "role": "assistant", "content": evidence.model_dump_json()}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            }
        return httpx.Response(200, json=payload, request=request)

    # Intercept every synchronous HTTP request: this test cannot call a live provider.
    monkeypatch.setattr(httpx.Client, "send", send)
    client = LLMClient(Settings(_env_file=None, openai_api_key="TEST-KEY"), litellm)
    result, metrics = client.complete(
        "openai/gpt-6-luna", [{"role": "user", "content": "TEST recording evidence"}],
        EvidencePackage, 1000, reasoning_effort=effort,
    )
    assert result == evidence
    assert len(calls) == 1
    assert metrics["input_tokens"] == 10 and metrics["output_tokens"] == 20
    assert metrics["details"]["reasoning_effort"] == effort

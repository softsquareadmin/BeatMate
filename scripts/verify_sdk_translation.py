"""Offline TEST MODE contract check, run with the application virtual environment.

Intercepts provider HTTP locally. Proves request translation, not account access or AI quality.
"""

import base64
import importlib.metadata
import json
import os
import sys
from pathlib import Path

os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
import litellm
from litellm.llms.custom_httpx.http_handler import HTTPHandler

from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.evidence import EvidencePackage


def main():
    requests = []

    def provider(request):
        body = json.loads(request.content)
        requests.append(body)
        encoded = json.dumps(body)
        if "inline" in encoded.lower():
            assert "audio/" in encoded
            assert "segment_id" in encoded
        else:
            assert "product_id" in encoded and "criterion_id" in encoded
            assert "segment_ids" not in encoded and "related_finding_ids" not in encoded
        assert "schema" in encoded.lower()
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": '{"test_mode":true}'}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
                "modelVersion": "gemini-4-hydrogen",
            },
        )

    handler = HTTPHandler(client=httpx.Client(transport=httpx.MockTransport(provider)))
    for audio_format in ("wav", "mp3"):
        schema = EvidencePackage.model_json_schema()
        response = litellm.completion(
            model="gemini/gemini-4-hydrogen",
            api_key="TEST-MODE-NOT-A-KEY",
            client=handler,
            messages=[
                {"role": "system", "content": "TEST MODE request translation check"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Extract evidence"},
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "format": audio_format,
                                "data": base64.b64encode(b"TEST").decode(),
                            },
                        },
                    ],
                },
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "EvidencePackage", "strict": True, "schema": schema},
            },
            max_tokens=1000,
            num_retries=0,
        )
        assert json.loads(response.choices[0].message.content)["test_mode"]
    response = litellm.completion(
        model="gemini/gemini-4-hydrogen",
        api_key="TEST-MODE-NOT-A-KEY",
        client=handler,
        messages=[{"role": "user", "content": "TEST MODE: analyze stored evidence"}],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "BusinessAnalysisResponse",
                "strict": True,
                "schema": BusinessAnalysisResponse.model_json_schema(),
            },
        },
        max_tokens=1000,
        num_retries=0,
    )
    assert json.loads(response.choices[0].message.content)["test_mode"]
    print(
        "TEST MODE PASS: LiteLLM",
        importlib.metadata.version("litellm"),
        "preserves native WAV/MP3 and both response schemas.",
    )
    print(
        "Provider HTTP requests intercepted locally:",
        len(requests),
        "· no live inference or credentials used.",
    )


if __name__ == "__main__":
    main()

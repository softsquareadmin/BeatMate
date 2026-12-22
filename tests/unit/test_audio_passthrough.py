import io
import json

import httpx
import pytest

from backend.app.core.errors import AppError
from backend.app.services.media import inspect_audio, prepare_audio


@pytest.mark.parametrize("size", [17 * 1024 * 1024, 50 * 1024 * 1024])
def test_large_audio_bytes_are_unchanged_even_with_legacy_limits(size):
    original = b"x" * size
    model = {"audio_formats": ["mp3", "wav"], "max_audio_bytes": 12 * 1024 * 1024}
    prepared, fmt = prepare_audio(original, ".mp3", model)
    assert prepared is original and fmt == "mp3"


@pytest.mark.parametrize("fmt", ["mp3", "wav", "m4a", "mp4", "ogg"])
def test_native_formats_do_not_invoke_conversion(fmt, monkeypatch):
    monkeypatch.setattr("backend.app.services.media.probe_media", lambda path: (1.0, True))
    monkeypatch.setattr(
        "backend.app.services.media.subprocess.run", lambda *a, **k: pytest.fail("No conversion")
    )
    data = b"TEST ORIGINAL"
    assert prepare_audio(data, "." + fmt, {"audio_formats": [fmt]}) == (data, fmt)


@pytest.mark.parametrize("has_video,expected", [(False, "m4a"), (True, "mp4")])
def test_mp4_provider_format_matches_streams_without_changing_bytes(monkeypatch, has_video, expected):
    original = b"ORIGINAL MP4 BYTES"

    def probe(path):
        assert path.read_bytes() == original
        return 139.52, has_video

    monkeypatch.setattr("backend.app.services.media.probe_media", probe)
    prepared, fmt = prepare_audio(original, ".mp4", {"audio_formats": ["mp4", "m4a"]})
    assert prepared is original
    assert fmt == expected


@pytest.mark.parametrize("has_video,expected", [(False, "audio/mp4"), (True, "video/mp4")])
def test_mp4_upload_mime_matches_streams(monkeypatch, has_video, expected):
    monkeypatch.setattr("backend.app.services.media.probe_media", lambda path: (139.52, has_video))
    monkeypatch.setattr("backend.app.services.media.mutagen.File", lambda stream: None)
    original = b"\x00\x00\x00\x18ftypmp42" + bytes(32)
    result = inspect_audio(io.BytesIO(original), "recording.mp4", 100000)
    assert result["mime_type"] == expected
    assert result["duration_seconds"] == 139.52


def test_upload_boundary_is_still_enforced(wav_bytes):
    assert inspect_audio(io.BytesIO(wav_bytes), "audio.wav", len(wav_bytes))["size_bytes"] == len(wav_bytes)
    with pytest.raises(AppError, match="upload limit"):
        inspect_audio(io.BytesIO(wav_bytes), "audio.wav", len(wav_bytes) - 1)


def test_gemini_file_upload_reference_and_delete_preserve_original_bytes(evidence, wav_bytes, monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm
    from litellm.llms.custom_httpx.http_handler import HTTPHandler

    from backend.app.core.settings import Settings
    from backend.app.integrations.litellm.client import LLMClient
    from backend.app.schemas.evidence import EvidencePackage

    calls = []
    metadata = {
        "uri": "https://generativelanguage.googleapis.com/v1beta/files/TEST",
        "name": "files/TEST",
        "sizeBytes": str(len(wav_bytes)),
        "displayName": "recording.wav",
        "mimeType": "audio/wav",
        "createTime": "2026-12-08T10:00:00Z",
        "state": "ACTIVE",
    }

    def provider(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/upload/v1beta/files":
            assert request.headers["x-goog-upload-header-content-type"] == "audio/wav"
            return httpx.Response(
                200, headers={"x-goog-upload-url": "https://generativelanguage.googleapis.com/upload/TEST"}
            )
        if request.url.path == "/upload/TEST":
            assert request.content == wav_bytes
            return httpx.Response(200, json={"file": metadata})
        if request.method == "GET":
            return httpx.Response(200, json=metadata)
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        body = json.loads(request.content)
        parts = body["contents"][0]["parts"]
        serialized = json.dumps(parts)
        assert "inlineData" not in serialized and "inline_data" not in serialized
        assert metadata["uri"] in serialized and "audio/wav" in serialized
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": evidence.model_dump_json()}]},
                        "finishReason": "STOP",
                    }
                ],
                "modelVersion": "gemini-4-hydrogen",
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 10, "totalTokenCount": 20},
            },
        )

    handler = HTTPHandler(client=httpx.Client(transport=httpx.MockTransport(provider)))

    class SDK:
        def __getattr__(self, name):
            return lambda **kwargs: getattr(litellm, name)(client=handler, **kwargs)

    client = LLMClient(Settings(_env_file=None, gemini_api_key="TEST-KEY"), SDK())
    reference = client.upload_file("beatmate-audio", wav_bytes, "wav")
    try:
        client.wait_for_file(reference)
        result, _ = client.complete(
            "beatmate-audio",
            [{"role": "user", "content": [client.file_part(reference)]}],
            EvidencePackage,
            1000,
        )
        assert result == evidence
    finally:
        client.delete_file(reference)
    assert [method for method, path in calls] == ["POST", "POST", "GET", "POST", "DELETE"]

import io

import httpx
import pytest

from backend.app.core.errors import AppError
from backend.app.core.settings import Settings
from backend.app.integrations.supabase.storage import CHUNK, Storage
from backend.app.schemas.knowledge import Product, Scheme
from backend.app.services.knowledge import csv_safe, parse_csv
from backend.app.services.media import inspect_audio


def storage(handler):
    settings = Settings(
        _env_file=None, supabase_url="https://test.supabase.co", supabase_service_role_key="TEST-SERVICE-KEY"
    )
    return Storage(settings, httpx.Client(transport=httpx.MockTransport(handler)))


def test_valid_audio_metadata(wav_bytes):
    info = inspect_audio(io.BytesIO(wav_bytes), "recording.wav", 100000)
    assert info["duration_seconds"] == 1
    assert len(info["checksum"]) == 64


def test_forged_extension_rejected():
    with pytest.raises(AppError, match="contents"):
        inspect_audio(io.BytesIO(b"not a wav file"), "fake.wav", 100000)


def test_size_checked_server_side(wav_bytes):
    with pytest.raises(AppError, match="limit"):
        inspect_audio(io.BytesIO(wav_bytes), "recording.wav", 100)


def test_private_bucket_required():
    with storage(lambda _: httpx.Response(200, json={"public": True})) as client:
        with pytest.raises(AppError, match="private"):
            client.effective_limit("recordings")


def test_bucket_limit_is_respected():
    with storage(lambda _: httpx.Response(200, json={"public": False, "file_size_limit": 500})) as client:
        with pytest.raises(AppError, match="bucket limit"):
            client.upload("recordings", "safe/path.wav", io.BytesIO(b"a" * 600), 600, "audio/wav")


def test_large_upload_uses_tus_with_chunk_offsets():
    offsets = []

    def handler(request):
        if "/bucket/" in request.url.path:
            return httpx.Response(200, json={"public": False, "file_size_limit": 20000000})
        if request.method == "POST":
            assert "Upload-Metadata" in request.headers
            return httpx.Response(
                201, headers={"location": "https://test.supabase.co/storage/v1/upload/resumable/test"}
            )
        offset = int(request.headers["upload-offset"])
        offsets.append(offset)
        return httpx.Response(204, headers={"upload-offset": str(offset + len(request.content))})

    with storage(handler) as client:
        size = CHUNK + 200
        client.upload(
            "recordings", "org/session/original/recording.mp3", io.BytesIO(b"a" * size), size, "audio/mpeg"
        )
    assert offsets == [0, CHUNK]


def test_signed_url_has_short_expiry():
    def handler(request):
        assert b'"expiresIn":300' in request.content
        return httpx.Response(200, json={"signedURL": "/object/sign/recordings/path?token=TEST"})

    with storage(handler) as client:
        assert client.signed_url("recordings", "path").startswith(
            "https://test.supabase.co/storage/v1/object/sign/"
        )


def test_csv_atomic_validation():
    with pytest.raises(AppError, match="row 3"):
        parse_csv(b"name,brand\nRava,Naga\n,Naga\n", Product)
    result = parse_csv(b"name,aliases,packs\nRava,Ravai | Sooji,500g | 1kg\n", Product)
    assert result[0].aliases == ["Ravai", "Sooji"]
    assert csv_safe("=SUM(A1)").startswith("'")


def test_scheme_date_validation():
    with pytest.raises(AppError, match="end date"):
        parse_csv(b"name,start_date,end_date\nOffer,2026-12-05,2026-12-01\n", Scheme)

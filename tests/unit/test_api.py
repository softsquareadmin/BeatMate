from fastapi.testclient import TestClient

from backend.app.core.database import get_db
from backend.app.main import app
from backend.app.services import sessions


def test_app_opens_without_authentication():
    with TestClient(app) as client:
        assert client.get("/health").json()["status"] == "ok"
        paths = client.get("/openapi.json").json()["paths"]
        assert "/api/sessions" in paths
        assert "/api/sessions/{session_id}/evidence" not in paths
        assert not any(
            parameter["name"] == "segment_id"
            for parameter in paths["/api/sessions/{session_id}/audio"]["get"].get("parameters", [])
        )
        assert not any("login" in path or "auth" in path or "users" in path for path in paths)


def test_body_limit_precedes_parsing():
    with TestClient(app) as client:
        response = client.post(
            "/api/sessions", headers={"Content-Length": str(201 * 1024 * 1024 + 1)}, content=b"x"
        )
        assert response.status_code == 413


def test_configuration_validation_has_no_database_dependency(config):
    with TestClient(app) as client:
        assert client.post("/api/configurations/validate", json=config.model_dump()).json()["valid"]
        payload = config.model_dump()
        payload["roles"][0]["name"] = ""
        assert client.post("/api/configurations/validate", json=payload).status_code == 422


def test_audio_only_draft_upload_assigns_test_participants(monkeypatch, wav_bytes):
    captured = []
    monkeypatch.setattr(sessions, "create_upload", lambda db, file, metadata, key: captured.append(metadata) or {"id": "test-session"})
    app.dependency_overrides[get_db] = lambda: None
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/sessions",
                data={
                    "configuration_id": "20000000-0000-0000-0000-000000000001",
                    "recording_date": "2026-12-02T12:00:00+05:30",
                    "salesperson": "Ignored test name",
                    "store": "Ignored test store",
                    "is_test": "true",
                },
                files={"file": ("test.wav", wav_bytes, "audio/wav")},
                headers={"Idempotency-Key": "30000000-0000-0000-0000-000000000001"},
            )
        assert response.status_code == 201
        assert captured[0]["salesperson"] == "Test Rep"
        assert captured[0]["store"] == "Test Shop"
        assert captured[0]["is_test"] is True
    finally:
        app.dependency_overrides.pop(get_db, None)

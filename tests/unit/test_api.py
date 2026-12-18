from contextlib import nullcontext
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.database import get_db
from backend.app.core.errors import AppError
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


def test_bulk_scheme_delete_routes_validate_and_share_the_service(monkeypatch):
    from backend.app.services import knowledge
    from frontend.services import api

    ids = [uuid4(), uuid4()]
    calls = []

    def delete_schemes(db, selection):
        calls.append(selection.ids)
        return {"deleted": len(selection.ids)}

    monkeypatch.setattr(knowledge, "delete_schemes", delete_schemes)
    monkeypatch.setattr(api, "delete_schemes", delete_schemes)
    monkeypatch.setattr(api, "_db", lambda: nullcontext(None))
    payload = {"ids": [str(record_id) for record_id in ids]}
    assert api.post("/knowledge/schemes/bulk-delete", json=payload) == {"deleted": 2}
    app.dependency_overrides[get_db] = lambda: None
    try:
        with TestClient(app) as client:
            result = client.post("/api/knowledge/schemes/bulk-delete", json=payload)
            assert result.status_code == 200 and result.json() == {"deleted": 2}
            assert client.post("/api/knowledge/schemes/bulk-delete", json={"ids": []}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)
    with pytest.raises(AppError):
        api.post("/knowledge/schemes/bulk-delete", json={"ids": ["invalid-id"]})
    assert calls == [ids, ids]


@pytest.mark.parametrize("file_format", ["csv", "excel"])
def test_catalogue_import_routes_validate_all_rows_before_saving(monkeypatch, file_format):
    from frontend.services import api
    from tests.unit.test_storage_media_csv import excel_bytes

    db = Mock()
    monkeypatch.setattr(api, "_db", lambda: nullcontext(db))
    headers = ["name", "product", "scheme_type", "terms", "start_date", "end_date", "outlet_type"]
    values = ["December offer", "Rava", "Discount", "5% off", "2026-12-01", "2026-12-31", "Grocery stores"]

    def upload(rows):
        if file_format == "excel":
            return ("offers.xlsx", excel_bytes([headers, *rows]),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        return ("offers.csv", (",".join(headers) + "\n" + "\n".join(",".join(row) for row in rows)).encode(), "text/csv")

    file = upload([values])
    path = f"/knowledge/schemes/{file_format}/import"
    assert api.post(path, files={"file": file})["imported"] == 1
    assert db.add.call_args.args[0].data["outlet_type"] == "Grocery stores"
    db.commit.assert_called_once_with()
    db.reset_mock()
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            response = client.post("/api" + path, files={"file": file})
            assert response.status_code == 200 and response.json()["imported"] == 1
            assert db.add.call_args.args[0].data["start_date"] == "2026-12-01"
            db.commit.assert_called_once_with()
            db.reset_mock()
            invalid = upload([values, ["", *values[1:]]])
            response = client.post("/api" + path, files={"file": invalid})
            assert response.status_code == 422 and "row 3" in response.json()["detail"]
            with pytest.raises(AppError, match="row 3"):
                api.post(path, files={"file": invalid})
            db.add.assert_not_called()
            db.commit.assert_not_called()
    finally:
        app.dependency_overrides.pop(get_db, None)

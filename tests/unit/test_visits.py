from datetime import date, datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.database import get_db
from backend.app.main import app
from backend.app.models.entities import ScheduledVisit
from backend.app.repositories.common import organization_id
from backend.app.services import sessions


@pytest.mark.parametrize("address", [None, "", "12 Market Road, Chennai"])
def test_upload_address_is_optional_and_preserved(monkeypatch, wav_bytes, address):
    captured = []
    monkeypatch.setattr(sessions, "create_upload", lambda db, file, metadata, key: captured.append(metadata) or {"id": "session"})
    app.dependency_overrides[get_db] = lambda: None
    data = {"configuration_id": "20000000-0000-0000-0000-000000000001",
            "recording_date": "2026-12-03T12:00:00+05:30", "salesperson": "Visit Rep", "store": "ABC Enterprise"}
    if address is not None:
        data["address"] = address
    try:
        with TestClient(app) as client:
            response = client.post("/api/sessions", data=data, files={"file": ("visit.wav", wav_bytes, "audio/wav")},
                                   headers={"Idempotency-Key": str(uuid4())})
        assert response.status_code == 201
        assert captured[0]["address"] == (address or "")
        assert captured[0]["salesperson"] == "Visit Rep"
        assert captured[0]["store"] == "ABC Enterprise"
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_daily_visits_are_scoped_to_organization_and_date():
    queries = []
    row = ScheduledVisit(id=uuid4(), organization_id=organization_id(), visit_date=date(2026, 12, 3),
                         store="ABC Enterprise", address="Market Road", salesperson="Rep",
                         configuration_id=None, created_at=datetime.now(timezone.utc))

    class Database:
        def scalars(self, statement):
            queries.append(statement)
            return [row]

    app.dependency_overrides[get_db] = lambda: Database()
    try:
        with TestClient(app) as client:
            response = client.get("/api/visits", params={"visit_date": "2026-12-03"})
            assert response.status_code == 200
            assert response.json()[0]["store"] == "ABC Enterprise"
            assert response.json()[0]["address"] == "Market Road"
            assert client.get("/api/visits", params={"visit_date": "invalid"}).status_code == 422
        params = queries[0].compile().params
        assert organization_id() in params.values()
        assert date(2026, 12, 3) in params.values()
        assert "scheduled_visits.organization_id" in str(queries[0])
        assert "scheduled_visits.visit_date" in str(queries[0])
    finally:
        app.dependency_overrides.pop(get_db, None)

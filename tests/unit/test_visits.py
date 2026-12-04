from contextlib import contextmanager
from datetime import date, datetime, time, timezone
from io import BytesIO
from uuid import uuid4

import pytest

from backend.app.models.entities import ScheduledVisit
from backend.app.repositories.common import organization_id
from backend.app.services import sessions
from frontend.services import api


@pytest.mark.parametrize("address", [None, "", "12 Market Road, Chennai"])
def test_upload_address_is_optional_and_preserved(monkeypatch, wav_bytes, address):
    captured = []
    monkeypatch.setattr(sessions, "create_upload", lambda db, file, metadata, key: captured.append(metadata) or {"id": "session"})
    @contextmanager
    def database():
        yield None

    monkeypatch.setattr(api, "_db", database)
    data = {"configuration_id": "20000000-0000-0000-0000-000000000001",
            "recording_date": "2026-12-03T12:00:00+05:30", "salesperson": "Visit Rep", "store": "ABC Enterprise"}
    if address is not None:
        data["address"] = address
    response = api.post("/sessions", data=data, files={"file": ("visit.wav", BytesIO(wav_bytes), "audio/wav")},
                        headers={"Idempotency-Key": str(uuid4())})
    assert response["id"] == "session"
    assert captured[0]["address"] == (address or "")
    assert captured[0]["salesperson"] == "Visit Rep"
    assert captured[0]["store"] == "ABC Enterprise"


@pytest.mark.parametrize("selected_date", ["2026-12-03", date(2026, 12, 3)])
def test_daily_visits_are_scoped_to_organization_and_date(monkeypatch, selected_date):
    queries = []
    row = ScheduledVisit(id=uuid4(), organization_id=organization_id(), visit_date=date(2026, 12, 3),
                         store="ABC Enterprise", address="Market Road", salesperson="Rep",
                         configuration_id=None, visit_time=time(9), status="completed", session_mode="live",
                         created_at=datetime.now(timezone.utc))

    class Database:
        def scalars(self, statement):
            queries.append(statement)
            return [row]

    @contextmanager
    def database():
        yield Database()

    monkeypatch.setattr(api, "_db", database)
    response = api.get("/visits", params={"visit_date": selected_date})
    assert response[0]["store"] == "ABC Enterprise"
    assert response[0]["address"] == "Market Road"
    assert response[0]["visit_time"] == "09:00:00"
    assert response[0]["visit_date"] == "2026-12-03"
    assert response[0]["status"] == "completed"
    assert response[0]["session_mode"] == "live"
    params = queries[0].compile().params
    assert organization_id() in params.values()
    assert date(2026, 12, 3) in params.values()
    assert "scheduled_visits.organization_id" in str(queries[0])
    assert "scheduled_visits.visit_date" in str(queries[0])
    assert str(queries[0]).endswith(
        "ORDER BY scheduled_visits.visit_time ASC NULLS LAST, scheduled_visits.created_at, scheduled_visits.id"
    )


@pytest.mark.parametrize("value", [None, "invalid", "2026-02-30", 123, ["2026-12-03"]])
def test_invalid_visit_dates_are_rejected_before_database_access(monkeypatch, value):
    def unexpected_database():
        raise AssertionError("Invalid dates must not access the database")

    monkeypatch.setattr(api, "_db", unexpected_database)
    with pytest.raises(api.APIError) as error:
        api.get("/visits", params={"visit_date": value})
    assert error.value.status_code == 422

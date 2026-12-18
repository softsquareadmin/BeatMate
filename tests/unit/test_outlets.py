import io
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from backend.app.core.database import get_db
from backend.app.core.errors import AppError
from backend.app.main import app
from backend.app.schemas.knowledge import Scheme
from backend.app.services import knowledge, sessions
from backend.app.services.outlets import outlet_type, scheme_outlets
from frontend.services import api


@pytest.mark.parametrize(("value", "expected"), [
    (None, "retailer"), ("", "retailer"), ("Retailer", "retailer"), (" WHOLESALER ", "wholesaler"),
])
def test_outlet_type_defaults_and_normalizes(value, expected):
    assert outlet_type(value) == expected


def test_invalid_outlet_type_stops_before_upload_or_storage_access(monkeypatch):
    monkeypatch.setattr(sessions, "get_settings", lambda: pytest.fail("Invalid outlet must be rejected first"))
    with pytest.raises(AppError, match="Retailer or Wholesaler"):
        sessions.create_upload(None, None, {"outlet_type": "distributor"}, "unused")


@pytest.mark.parametrize(("kind", "expected"), [
    ("Prorated (whole slabs)", ("wholesaler",)),
    (" PRORATED (WHOLE SLABS) ", ("wholesaler",)),
    ("Cascade slab", ("retailer",)),
    ("cascade-slab", ("retailer",)),
    ("Slab", ("retailer", "wholesaler")),
])
def test_scheme_type_controls_outlet_applicability(kind, expected):
    assert scheme_outlets(Scheme(name="Offer", scheme_type=kind)) == expected
    # The configured scheme-type rules also apply to conflicting old outlet labels.
    assert scheme_outlets(Scheme(name="Offer", scheme_type=kind, outlet_type="wholesaler")) == expected


@pytest.mark.parametrize(("value", "expected"), [
    ("", ("retailer", "wholesaler")), ("Both", ("retailer", "wholesaler")),
    ("Retailers", ("retailer",)), ("Wholesaler", ("wholesaler",)),
    ("Grocery stores", ("retailer", "wholesaler")),
])
def test_other_schemes_keep_explicit_outlet_restrictions_and_existing_defaults(value, expected):
    assert scheme_outlets(Scheme(name="Offer", scheme_type="Discount", outlet_type=value)) == expected


@pytest.mark.parametrize(("selected", "expected"), [
    ("retailer", {"cascade", "slab", "discount"}),
    ("wholesaler", {"prorated", "slab", "discount"}),
])
def test_snapshot_filters_outlet_dates_and_territory_together(selected, expected):
    schemes = [
        SimpleNamespace(id=key, data=Scheme(name=key, scheme_type=kind, **extra).model_dump(mode="json"))
        for key, kind, extra in (
            ("prorated", "Prorated (whole slabs)", {}),
            ("cascade", "Cascade slab", {}),
            ("slab", "Slab", {}),
            ("discount", "Discount", {}),
            ("expired", "Slab", {"end_date": "2026-11-30"}),
            ("future", "Slab", {"start_date": "2027-01-01"}),
            ("other_territory", "Slab", {"territory": "Madurai"}),
        )
    ]
    db = Mock()
    db.get.return_value = SimpleNamespace(id=uuid4(), profile={"name": "Test company"})
    db.scalars.side_effect = [[], schemes]
    result = knowledge.snapshot(db, date(2026, 12, 17), "Chennai", selected)
    assert {row["id"] for row in result["schemes"]} == expected
    assert result["outlet_type"] == selected
    assert all(selected in row["applicable_outlet_types"] for row in result["schemes"])
    assert "Prorated (whole slabs) applies to wholesalers" in result["scheme_scope_note"]


@pytest.mark.parametrize(("selected", "expected"), [(None, "retailer"), ("Wholesaler", "wholesaler")])
def test_upload_routes_preserve_selected_outlet_type(monkeypatch, wav_bytes, selected, expected):
    captured = []
    monkeypatch.setattr(sessions, "create_upload", lambda db, file, metadata, key: captured.append(metadata) or {"id": "visit"})
    monkeypatch.setattr(api, "_db", lambda: nullcontext(None))
    data = {
        "configuration_id": str(uuid4()), "store": "Test Shop", "salesperson": "Test Rep",
        "recording_date": "2026-12-17T12:00:00+05:30",
    }
    if selected is not None:
        data["outlet_type"] = selected
    api.post("/sessions", data=data, files={"file": ("test.wav", io.BytesIO(wav_bytes), "audio/wav")})
    app.dependency_overrides[get_db] = lambda: None
    try:
        with TestClient(app) as client:
            response = client.post("/api/sessions", data=data, files={"file": ("test.wav", wav_bytes, "audio/wav")})
            assert response.status_code == 201
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert [row["outlet_type"] for row in captured] == [expected, expected]


def test_upload_dropdown_defaults_to_retailer_and_clear_resets_it():
    test_app = AppTest.from_string(
        "from frontend.views.upload import upload_controls\n"
        "upload_controls([{'id':'config','name':'Test configuration'}])", default_timeout=30,
    ).run()
    assert not test_app.exception
    choice = next(widget for widget in test_app.selectbox if widget.label == "Outlet type")
    assert choice.options == ["Retailer", "Wholesaler"] and choice.value == "retailer"
    choice.select("wholesaler").run()
    assert next(widget for widget in test_app.selectbox if widget.label == "Outlet type").value == "wholesaler"
    next(button for button in test_app.button if button.label == "Clear").click().run()
    assert next(widget for widget in test_app.selectbox if widget.label == "Outlet type").value == "retailer"

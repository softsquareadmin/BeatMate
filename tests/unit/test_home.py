from datetime import datetime, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from frontend.services import api
from frontend.views.upload import IST
from tests.unit.test_ui import ui_api as base_ui_api


@pytest.fixture(name="ui_api")
def home_api(monkeypatch, config):
    return base_ui_api.__wrapped__(monkeypatch, config)


@pytest.mark.parametrize("destination", ["Live Session", "Upload Recording"])
def test_home_default_date_profile_and_visit_prefill(ui_api, monkeypatch, destination):
    monkeypatch.setenv("DISPLAY_NAME", "Display Rep")
    original_get = api.get
    today = datetime.now(IST).date()
    config_id = "20000000-0000-0000-0000-000000000001"
    visits = [{"id": "one", "store": "ABC Enterprise", "address": "12 Market Road, Chennai",
               "salesperson": "Visit Rep", "visit_date": today.isoformat(), "configuration_id": config_id}]
    dates = []

    def get(path, **kwargs):
        if path == "/visits":
            dates.append(kwargs["params"]["visit_date"])
            return visits if dates[-1] == today.isoformat() else []
        return original_get(path, **kwargs)

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_file("frontend/app.py").run()
    assert not app.exception
    assert app.radio(key="navigation").value == "Home"
    assert app.date_input(key="home:date").value == today
    assert any("Display Rep" in item.value and "bm-profile" in item.value for item in app.markdown)
    action = "home_live:one" if destination == "Live Session" else "home_upload:one"
    app.button(key=action).click().run()
    assert not app.exception
    assert app.radio(key="navigation").value == destination
    assert next(w for w in app.text_input if w.label == "Store name").value == "ABC Enterprise"
    assert next(w for w in app.text_input if w.label == "Salesperson name").value == "Visit Rep"
    assert next(w for w in app.text_input if w.label == "Address (optional)").value == "12 Market Road, Chennai"
    assert app.date_input[0].value == today
    if destination == "Upload Recording":
        assert next(w for w in app.selectbox if w.label == "Analysis configuration").value == config_id
    app.radio(key="navigation").set_value("Home").run()
    app.date_input(key="home:date").set_value(today + timedelta(days=1)).run()
    assert not app.exception
    assert dates[-1] == (today + timedelta(days=1)).isoformat()
    assert not any(b.label in {"Live", "Upload"} for b in app.button)

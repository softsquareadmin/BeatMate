from datetime import datetime, timedelta
from uuid import UUID

import pytest
from streamlit.testing.v1 import AppTest

from frontend.services import api
from frontend.views.upload import IST
from scripts.setup_visits import sample_visits
from tests.unit.test_ui import ui_api as base_ui_api


@pytest.fixture(name="ui_api")
def home_api(monkeypatch, config):
    return base_ui_api.__wrapped__(monkeypatch, config)


@pytest.mark.parametrize("destination", ["Live Session", "Upload Recording"])
def test_home_default_date_profile_and_visit_prefill(ui_api, monkeypatch, destination):
    monkeypatch.setenv("DISPLAY_NAME", "Display Rep")
    today = datetime.now(IST).date()
    config_id = "20000000-0000-0000-0000-000000000001"
    original_get = api.get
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
    assert next(w for w in app.text_input if w.label == "Salesperson name").value == "Display Rep"
    assert next(w for w in app.text_input if w.label == "Address (optional)").value == "12 Market Road, Chennai"
    assert app.date_input[0].value == today
    if destination == "Upload Recording":
        assert next(w for w in app.selectbox if w.label == "Analysis configuration").value == config_id
    app.radio(key="navigation").set_value("Home").run()
    app.date_input(key="home:date").set_value(today + timedelta(days=1)).run()
    assert not app.exception
    assert dates[-1] == (today + timedelta(days=1)).isoformat()
    assert any("No visits scheduled for this date." in item.value for item in app.markdown)
    assert not any(b.label in {"Start Live Session", "Upload Recording"} for b in app.button)


def test_home_reads_persisted_visits_and_counts_follow_selected_date(ui_api, monkeypatch):
    today = datetime.now(IST).date()
    visits = sample_visits(UUID("10000000-0000-0000-0000-000000000001"), today)
    visits = [{**v, "id": str(v["id"]), "visit_date": today.isoformat(),
               "visit_time": v["visit_time"].isoformat()} for v in visits]

    def get(path, **kwargs):
        assert path == "/visits"
        return visits if kwargs["params"]["visit_date"] == today.isoformat() else []

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_file("frontend/app.py").run()
    assert not app.exception
    summary = next(item.value for item in app.markdown if 'class="bm-home-summary"' in item.value)
    for label, count in [("Total Visits Today", 6), ("Visits Completed", 2),
                         ("Completed – Live Sessions", 1), ("Completed – Recordings", 1)]:
        assert f'<span>{label}</span><strong>{count}</strong>' in summary
    statuses = [item.value for item in app.markdown if 'class="bm-home-status ' in item.value]
    assert sum("Completed –" in value for value in statuses) == 2
    assert sum(">Pending</span>" in value for value in statuses) == 4
    times = [item.value for item in app.markdown if 'class="bm-home-time"' in item.value]
    assert ">9:00 AM</span>" in times[0]
    assert ">5:00 PM</span>" in times[-1]
    # A manual database change appears on the next render without a recording event.
    visits[2]["status"] = "completed"
    app.run()
    summary = next(item.value for item in app.markdown if 'class="bm-home-summary"' in item.value)
    assert '<span>Visits Completed</span><strong>3</strong>' in summary
    app.date_input(key="home:date").set_value(today + timedelta(days=1)).run()
    assert not app.exception
    summary = next(item.value for item in app.markdown if 'class="bm-home-summary"' in item.value)
    assert "Total Visits Today" not in summary
    assert summary.count('<strong>0</strong>') == 4

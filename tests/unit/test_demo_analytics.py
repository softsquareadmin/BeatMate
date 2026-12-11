import pytest
from streamlit.testing.v1 import AppTest

from backend.app.ai.validation.business import validate_business
from backend.app.schemas.analytics import AnalyticsFilters, AnalyticsResponse
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.configuration import Configuration
from backend.app.schemas.evidence import EvidencePackage
from backend.app.services import analytics as analytics
from backend.app.services import demo_analytics as demo
from backend.app.services.demo_data import dataset
from frontend.components.analytics import cached
from frontend.services import api

PERIOD = {"start": "2026-11-11", "end": "2026-12-10"}


def test_demo_catalogue_and_every_generated_record_are_consistent():
    data = dataset()
    assert len(data["visits"]) == 300 and len(data["stores"]) == 25
    assert len(data["products"]) == 16 and len(data["schemes"]) == 9
    assert len(data["representatives"]) == 8
    config = Configuration.model_validate(data["configuration"])
    representatives = {r["name"]: r["territory"] for r in data["representatives"]}
    catalogue = {p["name"]: p["id"] for p in data["products"]}
    assert catalogue["Upma Semiya"] != catalogue["Vermicelli"]
    assert catalogue["Rava"] != catalogue["Roasted Rava"]
    for v in data["visits"]:
        assert v["territory"] == representatives[v["salesperson"]]
        assert v["source"] == "synthetic_demo" and v["duration_seconds"] == 0
        active = [s for s in data["schemes"] if s["start_date"] <= v["day"] <= s["end_date"]]
        result = validate_business(BusinessAnalysisResponse.model_validate(v["analysis"]), config,
                                   {"products": data["products"], "schemes": active})
        EvidencePackage.model_validate(v["evidence"])
        assert bool(result.products) and len(result.products) == len(v["analysis"]["products"])
        assert all(p.order_status in {"verbal_commitment", "not_committed", "unknown"} for p in result.products)
        if v["day"] < "2026-11-01":
            assert not result.schemes and not result.missed_schemes
        for s in result.schemes:
            if s.scheme_name.startswith("Pasta"):
                assert s.accuracy == "not_assessable"
                assert "200g/quarter-kilo" in s.communicated_terms


@pytest.mark.parametrize("section", list(analytics.SECTION_TOPICS))
def test_every_demo_dashboard_uses_real_metrics_and_comparisons(section):
    payload = demo.request("/analytics/" + section, PERIOD)
    response = AnalyticsResponse.model_validate(payload)
    assert response.coverage["conversations"] > 80
    if "products" in analytics.SECTION_TOPICS[section]:
        assert response.metrics["acceptance"].denominator > 400
        assert response.metrics["acceptance"].previous is not None
        assert response.metrics["commitment"].value > response.metrics["acceptance"].value
    else:
        assert response.metrics["scheme_accuracy"].denominator > 0


def test_designed_stories_have_measurable_effects():
    values = {t: demo.request("/analytics/overview", {**PERIOD, "territory": t})["metrics"]
              for t in ["Chennai", "Madurai", "Trichy", "Salem"]}
    assert values["Trichy"]["score"]["delta"] > 5
    assert values["Trichy"]["acceptance"]["delta"] > 8
    assert values["Salem"]["acceptance"]["delta"] < -10
    assert values["Chennai"]["acceptance"]["value"] > values["Madurai"]["acceptance"]["value"] + 15
    all_visits = demo.conversations(dataset()["visits"])
    f = AnalyticsFilters(start="2026-09-12", end="2026-12-10")
    products = demo.topic(dataset()["visits"], "products", f)
    rava = [r for r in products if r["item"]["product_name"] == "Rava"]
    ragi = [r for r in products if r["item"]["product_name"] == "Ragi Flour"]
    assert analytics.totals(all_visits, {"products": rava})["acceptance"].value > 65
    assert analytics.totals(all_visits, {"products": ragi})["acceptance"].value < 25


def test_demo_filtering_pagination_and_report_are_real_and_isolated():
    f = {**PERIOD, "territory": "Salem", "competitor": "elite"}
    rows = demo.request("/analytics/details/competitors", f)
    assert rows and all(r["territory"] == "Salem" and r["item"]["competitor_name"] == "Elite" for r in rows)
    sessions = demo.request("/analytics/sessions", f)
    assert sessions["total"] >= len(sessions["rows"])
    row = sessions["rows"][0]
    report, evidence = demo.visit_report(row["session_id"], row["run_id"])
    assert report["demo"] and report["presentation"]["metadata"]["store"] == row["store"]
    assert report["analysis"]["limitations"] and evidence["segments"]
    first_report, _ = demo.visit_report(rows[0]["session_id"], rows[0]["run_id"])
    product = next(p for p in first_report["analysis"]["products"] if p["product_id"] == rows[0]["item"]["own_product_id"])
    # Check item-level filtering, not merely that a visit mentioned both entities.
    filtered = demo.request("/analytics/details/products", {**f, "product": demo.product_key(product)})
    assert all(demo.product_key(r["item"]) == demo.product_key(product) for r in filtered)
    assert demo.request("/analytics/sessions", {**PERIOD, "territory_missing": True})["total"] == 0


def test_demo_loads_exact_saved_snapshot_without_running_scenarios(monkeypatch):
    import json

    from backend.app.services import demo_data
    from scripts import demo_scenarios

    monkeypatch.setattr(demo_scenarios, "dataset", lambda *a, **k: pytest.fail("Must load saved data"))
    demo_data.dataset.cache_clear()
    saved = json.loads(demo_data.DATASET_PATH.read_text(encoding="utf-8"))
    assert demo_data.dataset() == saved
    assert demo_data.dataset() is demo_data.dataset()
    assert len(saved["visits"]) == 300


def test_demo_ui_never_opens_live_database_or_inference(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Demo mode must not fetch live data")

    monkeypatch.setattr(api, "get", lambda path, **kwargs: {} if path == "/platform/settings" else forbidden())
    cached.clear()
    app = AppTest.from_string(
        "import streamlit as st\nst.session_state.setdefault('analytics:data_source','Demo data')\n"
        "from frontend.views.analytics_dashboard import render\nrender()", default_timeout=30,
    ).run()
    assert not app.exception
    assert app.session_state["analytics:data_source"] == "Demo data"
    assert not any(r.label == "Data source" for r in app.radio)
    assert not any("scripted visits" in i.value for i in app.info)
    assert not any(e.label == "About this demo" for e in app.expander)
    assert len(app.tabs) == 7
    for tab in ["Salesperson", "Products", "Schemes", "Retailers", "Competitors", "Territories"]:
        app = AppTest.from_string(
            "import streamlit as st\nst.session_state.setdefault('analytics:data_source','Demo data')\n"
            "from frontend.views.analytics_dashboard import render\nrender()", default_timeout=30,
        )
        app.session_state["analytics:section"] = tab
        app.run()
        assert not app.exception, tab
    cached.clear()


def test_switching_data_source_keeps_demo_and_live_filters_separate(monkeypatch):
    calls = []
    settings = {"demo_mode": True, "analytics_data_source": "Demo data"}

    def live(path, params=None):
        if path == "/platform/settings":
            return dict(settings)
        calls.append(path)
        if path.endswith("/version"):
            return {"version": "TEST LIVE EMPTY"}
        if path.endswith("/filters"):
            return {"salesperson": [], "territory": [], "product": []}
        f = AnalyticsFilters.model_validate(params)
        section = path.split("/")[-1]
        return analytics.build(section, f, [], {n: [] for n in analytics.SECTION_TOPICS[section]}).model_dump(mode="json")

    monkeypatch.setattr(api, "get", live)
    cached.clear()
    app = AppTest.from_string(
        "import streamlit as st\nst.session_state.setdefault('analytics:data_source','Demo data')\n"
        "from frontend.views.analytics_dashboard import render\nrender()", default_timeout=30,
    ).run()
    assert not app.exception and not calls
    app.selectbox(key="analytics:territory").set_value("Salem").run()
    settings["analytics_data_source"] = "Live data"
    app.run()
    assert not app.exception
    assert app.selectbox(key="analytics:territory").value == ""
    assert "/analytics/version" in calls
    count = len(calls)
    settings["analytics_data_source"] = "Demo data"
    app.run()
    assert not app.exception and len(calls) == count
    assert app.session_state["analytics:data_source"] == "Demo data"
    assert not any(r.label == "Data source" for r in app.radio)
    assert not any("scripted visits" in i.value for i in app.info)
    assert not any(e.label == "About this demo" for e in app.expander)
    assert len(app.tabs) == 7
    cached.clear()


def test_product_outcome_heatmaps_use_demo_records_and_respect_filters():
    filters = AnalyticsFilters.model_validate(PERIOD)
    records = demo.topic(demo.select(filters), "products", filters)
    maps = demo.request("/analytics/product-outcomes", PERIOD)
    assert set(maps) == {"accepted", "rejected"}
    for outcome, cells in maps.items():
        assert len({cell["key"] for cell in cells}) == 6
        assert len({cell["territory"] for cell in cells}) > 1
        for cell in cells:
            observed = [row for row in records if row["product_key"] == cell["key"]
                        and row["territory"] == cell["territory"]]
            assert cell["discussed"] == len(observed)
            assert cell["count"] == sum(row["item"]["outcome"] == outcome for row in observed)
            assert cell["rate"] == analytics.ratio(cell["count"], len(observed))
    scoped = demo.request("/analytics/product-outcomes", {**PERIOD, "territory": "Salem"})
    assert all(cell["territory"] == "Salem" for cells in scoped.values() for cell in cells)
    empty = demo.request("/analytics/product-outcomes", {"start": "2099-01-01", "end": "2099-01-31"})
    assert empty == {"accepted": [], "rejected": []}


def test_overview_heatmaps_use_demo_records_even_when_surrounding_overview_is_empty(monkeypatch):
    import json

    def forbidden(*args, **kwargs):
        pytest.fail("The product heatmaps must use demo records without reading live sessions")

    monkeypatch.setattr(api, "get", forbidden)
    cached.clear()
    app = AppTest.from_string(
        "from frontend.components.overview import render\n"
        "from backend.app.services.analytics import build, SECTION_TOPICS\n"
        "from backend.app.schemas.analytics import AnalyticsFilters\n"
        "f = AnalyticsFilters(start='2026-11-11', end='2026-12-10')\n"
        "data = build('overview', f, [], {key: [] for key in SECTION_TOPICS['overview']})\n"
        "render(data.model_dump(mode='json'))", default_timeout=30,
    ).run()
    assert not app.exception
    charts = [json.loads(chart.proto.spec) for chart in app.get("plotly_chart")]
    assert len(charts) == 2
    assert all(chart["data"][0]["type"] == "heatmap" for chart in charts)
    assert all(len(chart["data"][0]["z"]) == 6 for chart in charts)
    assert all(any("Naga" in name for name in chart["layout"]["yaxis"]["ticktext"]) for chart in charts)
    cached.clear()

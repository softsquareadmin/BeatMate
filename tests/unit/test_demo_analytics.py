import json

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


def test_demo_product_opportunities_cover_the_requested_mix_in_both_dashboards():
    from collections import Counter

    from frontend.components.overview import product_opportunity_rows

    expected = {"Strong performer": 4, "Expand reach": 6, "Needs attention": 5,
                "Address purchase barriers": 23}
    for section, key in [("overview", "product_matrix"), ("products", "product_opportunities")]:
        rows = product_opportunity_rows(demo.request("/analytics/" + section, PERIOD)["datasets"][key])
        assert Counter(row["opportunity"] for row in rows) == expected
        assert len(rows) == len({row["key"] for row in rows}) == 38
        assert all(row["discussed"] - row["unknown"] >= 5 for row in rows)
        filters = AnalyticsFilters.model_validate(PERIOD)
        records = demo.topic(demo.select(filters), "products", filters)
        for row in rows:
            actual = [r for r in records if r["product_key"] == row["key"]]
            assert row["conversations"] == len({r["session_id"] for r in actual})
            assert row["discussed"] == len(actual)
            assert row["accepted"] == sum(r["item"]["outcome"] == "accepted" for r in actual)


def test_demo_opportunity_authoring_is_idempotent():
    from copy import deepcopy

    from scripts.demo_product_opportunities import balance

    saved = dataset()
    assert balance(deepcopy(saved)) == saved


def test_demo_scheme_influence_uses_positive_recorded_outcomes_in_the_requested_range():
    result = demo.request("/analytics/schemes", PERIOD)
    performance = result["datasets"]["scheme_performance"]
    rates = [row["influence"] for row in performance]
    assert len(rates) == 9 and all(3 <= value <= 23 for value in rates)
    assert 3 <= min(rates) <= 4 and 19 <= max(rates) <= 23
    trend = result["datasets"]["scheme_trend"]
    assessable = [row for row in trend if row["rate"] is not None]
    assert len(assessable) >= 2
    assert all(3 <= row["rate"] <= 23 for row in assessable)
    assert 19 <= max(row["rate"] for row in assessable) <= 23
    metric = result["metrics"]["scheme_influence"]
    assert metric["value"] == analytics.ratio(metric["numerator"], metric["denominator"])
    influenced = result["metrics"]["influenced"]
    assert influenced["value"] == 25 and influenced["previous"] == 20 and influenced["delta"] == 5
    assert 100 * influenced["delta"] / influenced["previous"] == 25
    assert metric["previous"] == 22.22
    filters = AnalyticsFilters.model_validate(PERIOD)
    records = demo.topic(demo.select(filters), "schemes", filters)
    for row in performance:
        members = [r["item"] for r in records if r["item"]["catalogue_scheme_id"] == row["key"]]
        known = [s for s in members if s["purchase_influence"] not in {None, "unknown"}]
        influenced = sum(s["purchase_influence"] in {"scheme_driven_conversion", "scheme_driven_upsell"}
                         for s in known)
        assert row["influence"] == analytics.ratio(influenced, len(known))
    for row in assessable:
        members = [r["item"] for r in records if str(r["day"]) == row["date"]]
        influenced = sum(s["purchase_influence"] in {"scheme_driven_conversion", "scheme_driven_upsell"}
                         for s in members)
        assert row["influenced"] == influenced > 0
        assert row["rate"] == analytics.ratio(influenced, row["assessed"])


@pytest.mark.parametrize("extra", [{}, {"territory": "Salem"}, {"salesperson": "Praveen Raj"}])
def test_salesperson_scheme_performance_counts_match_filtered_records(extra):
    params = {**PERIOD, **extra}
    result = demo.request("/analytics/schemes", params)
    filters = AnalyticsFilters.model_validate(params)
    records = demo.topic(demo.select(filters), "schemes", filters)
    people = result["datasets"]["scheme_people"]
    assert sum(row["discussions"] for row in people) == result["metrics"]["schemes_discussed"]["value"]
    assert sum(row["influenced"] for row in people) == result["metrics"]["influenced"]["value"]
    for row in people:
        members = [r for r in records if r["salesperson"] == row["name"]]
        expected = analytics.totals([], {"schemes": members})
        assert row["discussions"] == len(members)
        assert row["influenced"] == expected["scheme_influence"].numerator
        assert row["influence"] == expected["scheme_influence"].value
        assert row["accuracy"] == expected["scheme_accuracy"].value
    if extra.get("salesperson"):
        assert [row["name"] for row in people] == [extra["salesperson"]]


def test_demo_salespeople_have_supported_communication_accuracy_assessments():
    result = demo.request("/analytics/schemes", PERIOD)
    people = result["datasets"]["scheme_people"]
    assert len(people) == 8
    assert all(row["accuracy_sample"] == 10 and 60 <= row["accuracy"] <= 90 for row in people)
    visits = demo.select(AnalyticsFilters.model_validate(PERIOD))
    for visit in visits:
        speeches = " ".join(s["translated_text"] for s in visit["evidence"]["segments"])
        for scheme in visit["analysis"]["schemes"]:
            if scheme["eligibility_status"] != "eligible" or scheme["accuracy"] not in {"matched", "mismatch"}:
                continue
            assert f"For the {scheme['scheme_name']} proposal, we meet these qualifying conditions:" in speeches
            assert scheme["communicated_terms"] in speeches
            if scheme["accuracy"] == "matched":
                assert scheme["communicated_terms"] == scheme["approved_terms"]
            else:
                assert scheme["communicated_terms"] != scheme["approved_terms"]
    assert result["metrics"]["influenced"]["value"] == 25
    assert result["metrics"]["influenced"]["previous"] == 20


def test_demo_scheme_authoring_is_idempotent_and_follow_ups_have_supporting_dialogue():
    from copy import deepcopy

    from scripts.demo_scheme_stories import author

    saved = dataset()
    assert author(deepcopy(saved)) == saved
    follow_ups = 0
    for visit in saved["visits"]:
        dialogue = {s["translated_text"] for s in visit["evidence"]["segments"]}
        products = {p["product_id"]: p for p in visit["analysis"]["products"]}
        for scheme in visit["analysis"]["schemes"]:
            if scheme["purchase_influence"] != "scheme_driven_upsell":
                continue
            follow_ups += 1
            assert scheme["retailer_response"] in dialogue
            assert any(products[pid]["outcome"] == "accepted" for pid in scheme["product_ids"])
            assert "confirm my eligibility" in scheme["retailer_response"]
    assert follow_ups > 0


@pytest.mark.parametrize("territory", [None, "Chennai", "Salem"])
def test_retailer_replacements_use_matching_records_and_distinct_conversation_counts(territory):
    params = {**PERIOD, **({"territory": territory} if territory else {})}
    filters = AnalyticsFilters.model_validate(params)
    visits = demo.select(filters)
    labels = {"promotional_influence": "Offers & Promotions", "brand_preference": "Brand Preference"}
    overview = demo.request("/analytics/overview", params)["datasets"]["retailer_concerns"]
    priorities = demo.request("/analytics/retailers", params)["datasets"]["retailer_priorities"]
    for category, name in labels.items():
        matching = [v for v in visits if any(i["category"] == category for i in v["analysis"]["retailer_insights"])]
        for rows in (overview, priorities):
            if not matching:
                assert not any(r["key"] == category for r in rows)
                continue
            row = next(r for r in rows if r["key"] == category)
            assert row["name"] == name
            assert row["conversations"] == len({v["session_id"] for v in matching})
        scoped = demo.request("/analytics/sessions", {**params, "concern": category})
        assert scoped["total"] == len(matching)
    assert not {"supply", "switching_condition"}.intersection(r["key"] for r in overview)
    if territory is None:
        assert {r["key"] for r in overview[:5]} == {
            "inventory", "profitability", "customer_demand", *labels,
        }


def test_replacement_demo_stories_match_dialogue_and_purchase_barriers():
    for visit in dataset()["visits"]:
        dialogue = " ".join(s["translated_text"] for s in visit["evidence"]["segments"])
        products = {p["product_id"]: p for p in visit["analysis"]["products"]}
        for insight in visit["analysis"]["retailer_insights"]:
            assert insight["category"] not in {"supply", "switching_condition"}
            if insight["category"] == "promotional_influence":
                assert "discounts, free stock or bundle offers" in insight["description"]
                assert "What discounts, free stock or bundle offers are available" in dialogue
                assert "no promotional purchase influence is established" in insight["description"]
            if "recognize and trust" in insight["description"]:
                assert insight["category"] == "brand_preference"
                assert insight["description"] in dialogue
                for pid in insight["related_product_ids"]:
                    product = products[pid]
                    if product["outcome"] in {"rejected", "deferred"}:
                        assert insight["description"] in product["purchase_barriers"]
                    else:
                        name = " ".join([product["brand"], product["product_name"], product["pack_size"]])
                        assert product["outcome"] == "accepted"
                        assert f"After reviewing customer demand, I agree to 6 packs of {name}" in dialogue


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
    charts = [json.loads(chart.proto.spec) for chart in app.get("plotly_chart")]
    retailer_chart = next(chart for chart in charts if "Offers & Promotions" in chart["data"][0].get("y", []))
    assert set(retailer_chart["data"][0]["y"]) == {
        "Inventory", "Profitability", "Customer demand", "Offers & Promotions", "Brand Preference",
    }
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


def test_clear_filters_resets_dashboard_filters_and_keeps_current_tab_and_source(monkeypatch):
    from frontend.components import analytics as ui

    monkeypatch.setattr(ui, "cached", lambda path, params, *args: demo.request(path, params))
    app = AppTest.from_string(
        "import streamlit as st\n"
        "from frontend.views.analytics_dashboard import filter_bar\n"
        "st.session_state.setdefault('analytics:data_source', 'Demo data')\n"
        "st.session_state.setdefault('analytics:section', 'Products')\n"
        "filter_bar('demo:test')\n", default_timeout=30,
    ).run()
    assert not app.exception
    app.selectbox(key="analytics:period").set_value("Last 7 days").run()
    options = demo.request("/analytics/filters", {"start": "2026-12-04", "end": "2026-12-10"})
    for name in ("salesperson", "territory", "store", "configuration", "product", "outcome", "rubric"):
        value = options[name][0][0] if name == "product" else options[name][0]
        app.selectbox(key="analytics:" + name).set_value(value).run()
    app.session_state["analytics:drill"] = {"concern": "inventory"}
    app.session_state["overview_opportunity_type"] = "Expand reach"
    app.session_state["products_opportunity_type"] = "Strong performer"
    app.button(key="analytics_clear_filters").click().run()
    assert not app.exception
    assert app.selectbox(key="analytics:period").value == "Last 30 days"
    for name in ("salesperson", "territory", "store", "configuration", "product", "outcome", "rubric"):
        assert app.selectbox(key="analytics:" + name).value == ""
    assert app.session_state["analytics:section"] == "Products"
    assert app.session_state["analytics:data_source"] == "Demo data"
    assert "analytics:drill" not in app.session_state
    assert "overview_opportunity_type" not in app.session_state
    assert "products_opportunity_type" not in app.session_state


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
            assert sum(cell["outcomes"].values()) == cell["discussed"]
            for name, count in cell["outcomes"].items():
                assert count == sum(row["item"]["outcome"] == name for row in observed)
            assert cell["overall_count"] == sum(row["item"]["outcome"] == outcome for row in records
                                                if row["product_key"] == cell["key"])
    scoped = demo.request("/analytics/product-outcomes", {**PERIOD, "territory": "Salem"})
    assert all(cell["territory"] == "Salem" for cells in scoped.values() for cell in cells)
    empty = demo.request("/analytics/product-outcomes", {"start": "2099-01-01", "end": "2099-01-31"})
    assert empty == {"accepted": [], "rejected": []}


def test_overall_top_products_can_have_only_deferred_outcomes_in_salem():
    maps = demo.request("/analytics/product-outcomes", PERIOD)
    for name in ("Naga Chickpea Flour 500g", "Naga Pasta 250g"):
        cell = next(r for r in maps["accepted"] if r["name"] == name and r["territory"] == "Salem")
        assert cell["overall_count"] > 0
        assert 1 <= cell["overall_rank"] <= 6
        assert cell["rate"] == cell["count"] == cell["outcomes"]["rejected"] == 0
        assert cell["outcomes"]["deferred"] == cell["discussed"] > 0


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
    headings = " ".join(item.value for item in app.markdown)
    assert "Most Accepted Products Overall" in headings
    assert "Most Rejected Products Overall" in headings
    assert "across selected territories" in headings
    assert not any("Darker" in item.value or "Each chart ranks products independently" in item.value
                   for item in app.caption)
    for chart in charts:
        trace = chart["data"][0]
        assert "Overall rank" in trace["hovertemplate"]
        assert "Deferred:" in trace["hovertemplate"] and "Unknown:" in trace["hovertemplate"]
        assert all(cell.endswith("%") and "<br>" not in cell and "/" not in cell
                   for row in trace["text"] for cell in row if cell)
    cached.clear()

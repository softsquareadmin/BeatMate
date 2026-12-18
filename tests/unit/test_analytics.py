from copy import deepcopy
from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.schemas.analytics import AnalyticsFilters, AnalyticsResponse
from backend.app.services import analytics as a
from frontend.components.analytics import csv_bytes
from frontend.views.analytics_dashboard import period


def conversation(**updates):
    return {
        "day": date(2026, 12, 7),
        "salesperson": "Rep",
        "territory": "Unknown",
        "store": "Shop",
        "store_key": "Shop | Address",
        "configuration": "config",
        "rubric": "one",
        "v2": True,
        "n": 1,
        "scored": 1,
        "score_sum": 80,
        "committed": 1,
        "known": 1,
        "outcome": "partial_commitment",
        "seconds": 60,
        "earlier_success": 0,
        "retailer_assessable": 1,
        "product_assessable": 1,
        **updates,
    }


def topics(result):
    context = {
        "session_id": "session",
        "run_id": "run",
        "day": date(2026, 12, 7),
        "salesperson": "Rep",
        "territory": "Unknown",
        "store": "Shop",
        "store_key": "Shop | Address",
        "rubric": "one",
    }
    output = {}
    for name in a.repo.TOPICS:
        items = (
            result.get(name, [])
            if name not in {"coaching", "strengths"}
            else result["coaching"]["improvements" if name == "coaching" else "strengths"]
        )
        output[name] = [
            {**context, "item": item, "product_key": item.get("product_name", "")} for item in items
        ]
    return output


def test_denominators_and_missing_values(config, business_analysis):
    rows = topics(business_analysis.model_dump(mode="json"))
    m = a.totals([conversation()], rows)
    assert m["score"].value == 80
    assert m["commitment"].value == 100
    assert m["acceptance"].value == 25
    assert m["scheme_accuracy"].value is None
    assert a.ratio(0, 0) is None
    assert a.totals([], {})["acceptance"].value is None
    schemes = rows["schemes"]
    schemes[0]["item"].update(eligibility_status="eligible", accuracy="matched")
    schemes[1]["item"].update(eligibility_status="eligible", accuracy="mismatch")
    assert a.totals([], {"schemes": schemes})["scheme_accuracy"].value == 50
    assert a.totals([], {"schemes": schemes})["scheme_influence"].value == 50
    assert a.totals([conversation(), conversation(rubric="other")], rows)["score"].value is None


def test_distinct_competitors_and_concern_prevalence(business_analysis):
    rows = topics(business_analysis.model_dump(mode="json"))
    records = rows["competitors"] * 3
    assert a.competitor_table(records, [conversation()])[0]["conversations"] == 1
    concerns = a.retailer_categories(rows["retailer_insights"] * 2, [conversation(), conversation(n=1)])
    assert concerns[0]["conversations"] == 1
    assert concerns[0]["prevalence"] == 50
    uncertain = deepcopy(records)
    for row in uncertain:
        row["item"]["identification_status"] = "uncertain"
    assert a.competitor_table(uncertain, [conversation()]) == []


@pytest.mark.parametrize("section", list(a.SECTION_TOPICS))
def test_all_sections_validate_and_do_not_call_ai(section, business_analysis, monkeypatch):
    from backend.app.integrations.litellm.client import llm

    monkeypatch.setattr(llm, "complete", lambda *args, **kwargs: pytest.fail("Analytics must not call AI"))
    filters = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    rows = topics(business_analysis.model_dump(mode="json"))
    response = a.build(section, filters, [conversation()], {k: rows[k] for k in a.SECTION_TOPICS[section]})
    assert AnalyticsResponse.model_validate(response.model_dump()).coverage["structured_v2"] == 1
    assert (
        a.build(section, filters, [], {k: [] for k in a.SECTION_TOPICS[section]}).metrics["score"].value
        is None
    )


def test_alert_thresholds_and_legacy(business_analysis):
    filters = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    rows = topics(business_analysis.model_dump(mode="json"))
    for row in rows["products"]:
        row["item"]["outcome"] = "rejected"
    assert not a.build("overview", filters, [conversation()], rows).signals
    sufficient = {k: v * 5 for k, v in rows.items()}
    assert any(
        s.rule == "low_acceptance"
        for s in a.build("overview", filters, [conversation(n=5)], sufficient).signals
    )
    legacy = a.build("overview", filters, [conversation(v2=False)], {})
    assert legacy.coverage["legacy"] == 1
    assert legacy.metrics["acceptance"].value is None


def test_dates_normalization_and_exports():
    assert period("Previous month", date(2026, 1, 5)) == (date(2025, 12, 1), date(2025, 12, 31))
    assert period("This quarter", date(2026, 12, 7))[0] == date(2026, 10, 1)
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    assert f.previous().end == date(2026, 11, 30)
    assert a.competitor_key("  Test   Brand ") == "test brand"
    assert a.reason_category("unrecognized description") == "unclassified"
    assert "'=formula" in csv_bytes([{"label": "=formula", "value": None}]).decode("utf-8-sig")
    with pytest.raises(ValueError):
        AnalyticsFilters(start="2026-12-07", end="2026-12-01")


def test_api_filter_validation():
    with TestClient(app) as client:
        response = client.get("/api/analytics/overview?start=bad-date")
        assert response.status_code == 422


def test_lazy_ui_sections_filters_and_cache(business_analysis, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from frontend.components import analytics as ui
    from frontend.services import api

    ui.cached.clear()
    calls = []

    def get(path, params=None, **kwargs):
        if path == "/platform/settings":
            return {"demo_mode": False, "analytics_data_source": "Live data"}
        calls.append((path, params))
        if path.endswith("/version"):
            return {"version": "TEST MODE"}
        if path.endswith("/filters"):
            return {"salesperson": ["Rep"], "territory": ["Unknown"], "product": []}
        name = path.rsplit("/", 1)[-1]
        f = AnalyticsFilters(start=params["start"], end=params["end"])
        raw = topics(business_analysis.model_dump(mode="json"))
        return a.build(name, f, [conversation()], {k: raw[k] for k in a.SECTION_TOPICS[name]}).model_dump(
            mode="json"
        )

    monkeypatch.setattr(api, "get", get)
    app_test = AppTest.from_string("from frontend.views.analytics_dashboard import render\nrender()").run(
        timeout=30
    )
    assert not app_test.exception
    assert not any(p.endswith("/products") for p, _ in calls)
    assert len(app_test.tabs) == 7
    assert not app_test.dataframe
    assert not app_test.text_input
    assert not app_test.number_input
    assert not any(e.label == "Investigate records and conversations" for e in app_test.expander)
    assert any(
        "Market Signals &amp; Actionable Insights" in e.value
        or "Market Signals & Actionable Insights" in e.value
        for e in app_test.markdown
    )
    for section in (
        "Salesperson Performance",
        "Product Intelligence",
        "Scheme Intelligence",
        "Retailer Intelligence",
        "Competitor Intelligence",
        "Territory Intelligence",
    ):
        from frontend.components.overview import TAB_LABELS

        section_id = {
            "Salesperson Performance": "salespersons",
            "Product Intelligence": "products",
            "Scheme Intelligence": "schemes",
            "Retailer Intelligence": "retailers",
            "Competitor Intelligence": "competitors",
            "Territory Intelligence": "territories",
        }[section]
        app_test.session_state["analytics:section"] = next(
            k for k, v in TAB_LABELS.items() if v == section_id
        )
        app_test.run(timeout=30)
        assert not app_test.exception, section
    for removed in ("Opportunities", "Sales Opportunities"):
        app_test.session_state["analytics:section"] = removed
        app_test.run(timeout=30)
        assert not app_test.exception
        assert app_test.session_state["analytics:section"] == "Overview"
    before = len(calls)
    app_test.run()
    assert len(calls) == before + 1  # Only the lightweight revision check repeats.
    ui.cached.clear()


def test_overview_panels_preserve_grain_and_compatible_skills(business_analysis):
    raw = topics(business_analysis.model_dump(mode="json"))
    raw["competitors"] *= 3
    first = {
        **raw["evaluations"][0],
        "definition": {"name": "Configured skill", "rule": "Original"},
        "item": {"criterion_id": "skill", "applicability": "applicable", "score": 4},
    }
    second = {**first, "salesperson": "Second Rep", "item": {**first["item"], "score": 8}}
    incompatible = {
        **first,
        "definition": {"name": "Configured skill", "rule": "Different"},
        "item": {**first["item"], "score": 0},
    }
    raw["evaluations"] = [first, second, incompatible]
    panels = a.overview_panels([conversation()], raw)
    assert panels["threat_matrix"][0]["count"] == 1
    assert panels["product_matrix"][0]["frequency"] == 100
    assert not panels["product_matrix"][0]["sufficient"]
    assert panels["skill_profile"][0]["score"] == 6
    assert panels["skill_profile"][0]["assessments"] == 2
    assert panels["skill_profile"][0]["multiple_definitions"]


def sales_fixture(business_analysis):

    raw = topics(business_analysis.model_dump(mode="json"))
    expanded = {key: [] for key in raw}
    conversations = []
    for person, score in (("Rep One", 80), ("Rep Two", 90)):
        for day in (date(2026, 12, 6), date(2026, 12, 7)):
            conversations.append(
                conversation(
                    day=day,
                    salesperson=person,
                    n=5,
                    scored=5,
                    score_sum=score * 5,
                    known=5,
                    committed=5,
                    product_assessable=5,
                    retailer_assessable=5,
                )
            )
            for index in range(5):
                for key, rows in raw.items():
                    for record in rows:
                        row = deepcopy(record)
                        row.update(
                            salesperson=person,
                            day=day,
                            run_id=f"{person}-{day}-{index}",
                            session_id=f"{person}-{day}-{index}",
                        )
                        if key == "evaluations":
                            row["definition"] = {"name": "Configured " + row["item"]["criterion_id"]}
                        expanded[key].append(row)
    return conversations, expanded


def test_salesperson_ranking_thresholds_and_trend(business_analysis):
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    conversations, raw = sales_fixture(business_analysis)
    conversations.append(conversation(salesperson="Limited sample", n=5, scored=1, score_sum=99))
    response = a.build("salespersons", f, conversations, raw)
    assert response.metrics["top_score"].value == 90
    assert [r["name"] for r in response.datasets["leaderboard"]] == ["Rep Two", "Rep One"]
    assert response.datasets["team_trend"][-1]["assessed"] == 11
    assert len(response.datasets["team_trend"]) == 2
    assert all(r["score"] is not None for r in response.datasets["team_trend"])
    assert response.datasets["coaching_priorities"]
    assert len(response.datasets["coaching_priorities"]) <= 3
    assert all(r["assessments"] >= 5 for r in response.datasets["coaching_priorities"])


def test_salesperson_incompatible_rubrics_and_null_cells(business_analysis):
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    conversations, raw = sales_fixture(business_analysis)
    conversations.append(
        conversation(salesperson="Other scoring", rubric="different", n=5, scored=5, score_sum=500)
    )
    for row in raw["evaluations"]:
        if row["salesperson"] == "Rep One":
            row["item"].update(applicability="not_assessable", score=None)
    result = a.build("salespersons", f, conversations, raw)
    assert result.metrics["top_score"].value is None
    assert result.datasets["leaderboard"] == []
    assert all(r["score"] is None for r in result.datasets["team_trend"])
    assert all(r["score"] is None for r in result.datasets["skill_matrix"] if r["salesperson"] == "Rep One")
    assert result.datasets["performance_context"][0]["mixed_rubrics"]


def test_salesperson_ui_summary_and_drilldown(business_analysis, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from frontend.components import analytics as ui
    from frontend.services import api

    conversations, raw = sales_fixture(business_analysis)
    calls = []

    def get(path, params=None, **kwargs):
        if path == "/platform/settings":
            return {"demo_mode": False, "analytics_data_source": "Live data"}
        calls.append(path)
        if path == "/analytics/version":
            return {"version": "TEST MODE SALESPERSON"}
        if path == "/analytics/filters":
            return {"salesperson": ["Rep One", "Rep Two"], "territory": ["Unknown"], "product": []}
        if path.startswith("/analytics/details/"):
            return []
        query = AnalyticsFilters(start=params["start"], end=params["end"])
        return a.build(path.rsplit("/", 1)[-1], query, conversations, raw).model_dump(mode="json")

    monkeypatch.setattr(api, "get", get)
    ui.cached.clear()

    app_test = AppTest.from_string(
        'import streamlit as st\nst.session_state.setdefault("analytics:section","Salesperson")\nfrom frontend.views.analytics_dashboard import render\nrender()'
    ).run(timeout=30)
    assert not app_test.exception
    assert not app_test.dataframe
    assert not app_test.text_input
    assert not app_test.number_input
    assert not app_test.expander
    assert not any(p.startswith("/analytics/details/") for p in calls)
    app_test.button(key="sales_person_main_1").click().run(timeout=30)
    assert not app_test.exception
    assert len(app_test.get("dialog")) == 1
    assert "/analytics/details/evaluations" in calls
    ui.cached.clear()


def test_product_metrics_thresholds_and_outcomes(business_analysis, monkeypatch):
    conversations, raw = sales_fixture(business_analysis)
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    result = a.build("products", f, conversations, {"products": raw["products"]})
    assert result.metrics["distinct_products"].value == 4
    assert result.metrics["acceptance"].value == 25
    commitment = result.metrics["purchase_commitments"]
    assert commitment.value == 25
    assert commitment.unit == "%" and commitment.label == "Purchase Commitment Rate"
    assert commitment.numerator == 20 and commitment.denominator == 80
    assert result.metrics["high_performing"].value == 1
    product = result.datasets["product_opportunities"][0]
    assert (
        sum(product[o] for o in ("accepted", "rejected", "deferred", "discussed_only", "unknown"))
        == product["discussed"]
    )
    assert all(p["frequency"] == 100 for p in result.datasets["product_opportunities"])
    accepted = [r for r in raw["products"] if r["item"]["outcome"] == "accepted"]
    for r in accepted[-4:]:
        r["item"].update(outcome="rejected", order_status="not_committed")
    assert a.product_panels(conversations, raw["products"])[1]["high_performing"].value == 1
    config = {**a.policy(), "product_high_performing_percent": 85}
    monkeypatch.setattr(a, "policy", lambda: config)
    panels, metrics = a.product_panels(conversations, raw["products"])
    assert metrics["high_performing"].value == 0
    assert metrics["purchase_commitments"].value == 20


def test_product_commitment_rate_uses_product_records_and_compares_rates(business_analysis):
    conversations, raw = sales_fixture(business_analysis)
    rows = raw["products"]
    previous = deepcopy(rows)
    for row in previous:
        row["item"]["order_status"] = "not_committed"
    previous[0]["item"]["order_status"] = "verbal_commitment"
    filters = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    result = a.build(
        "products", filters, conversations, {"products": rows}, conversations, {"products": previous}
    )
    metric = result.metrics["purchase_commitments"]
    assert metric.value == 25 and metric.previous == 1.25 and metric.delta == 23.75

    _, metrics = a.product_panels(conversations, previous[1:])
    assert metrics["purchase_commitments"].value == 0
    _, metrics = a.product_panels(conversations, [])
    assert metrics["purchase_commitments"].value is None
    _, metrics = a.product_panels([conversation(product_assessable=0)], rows)
    assert metrics["purchase_commitments"].value is None


def test_product_barriers_samples_and_no_fabricated_insights(business_analysis):
    conversations, raw = sales_fixture(business_analysis)
    rejected = [r for r in raw["products"] if r["item"]["outcome"] == "rejected"]
    for row in rejected:
        row["item"]["purchase_barriers"] = [
            "Existing stock",
            "Existing stock",
            "A lower price",
            "An unclear obstacle",
        ]
    panels, _ = a.product_panels(conversations, raw["products"])
    inventory = [
        r
        for r in panels["product_barriers"]
        if r["category"] == "inventory" and r["product_key"] == rejected[0]["product_key"]
    ]
    assert sum(r["count"] for r in inventory) == 20
    assert any(r["category"] == "unclassified" for r in panels["product_barriers"])
    assert len(rejected[0]["item"]["purchase_barriers"]) == 4
    small, _ = a.product_panels(conversations, raw["products"][:1])
    assert small["product_actions"] == []
    assert small["product_opportunities"][0]["classification"] is None
    assert small["product_opportunities"][0]["frequency"] == 5
    empty, metrics = a.product_panels([conversation(product_assessable=0)], [])
    assert all(m.value is None for m in metrics.values())
    unknown = deepcopy(raw["products"])
    for row in unknown:
        row["item"]["outcome"] = "unknown"
    panels, metrics = a.product_panels(conversations, unknown)
    assert metrics["acceptance"].value == 0
    assert panels["product_actions"] == []
    assert all(r["classification"] is None for r in panels["product_opportunities"])


def test_products_ui_summary_filter_and_drilldown(business_analysis, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from frontend.components import analytics as ui
    from frontend.services import api

    conversations, raw = sales_fixture(business_analysis)
    calls = []

    def get(path, params=None, **kwargs):
        if path == "/platform/settings":
            return {"demo_mode": False, "analytics_data_source": "Live data"}
        calls.append((path, params))
        if path == "/analytics/version":
            return {"version": "TEST MODE PRODUCTS"}
        if path == "/analytics/filters":
            return {"salesperson": [], "territory": [], "product": []}
        if path.startswith("/analytics/details/"):
            return []
        filtered = [
            r for r in raw["products"] if not params.get("product") or r["product_key"] == params["product"]
        ]
        return a.build(
            "products",
            AnalyticsFilters(start=params["start"], end=params["end"]),
            conversations,
            {"products": filtered},
        ).model_dump(mode="json")

    monkeypatch.setattr(api, "get", get)
    ui.cached.clear()
    app_test = AppTest.from_string(
        'import streamlit as st\nst.session_state.setdefault("analytics:section","Products")\nfrom frontend.views.analytics_dashboard import render\nrender()'
    ).run(timeout=30)
    assert not app_test.exception
    assert not app_test.dataframe
    assert not app_test.text_input
    assert not app_test.number_input
    assert not app_test.expander
    assert app_test.selectbox(key="product:barrier_selection").value == ""
    # Select the underlying key through the widget's formatted option helper.
    key = a.product_panels(conversations, raw["products"])[0]["product_opportunities"][0]["key"]
    app_test.selectbox(key="product:barrier_selection").set_value(key).run(timeout=30)
    assert not app_test.exception
    app_test.button(key="product_view_barriers").click().run(timeout=30)
    assert not app_test.exception
    assert len(app_test.get("dialog")) == 1
    assert any(
        path == "/analytics/details/products" and params.get("product") == key for path, params in calls
    )
    ui.cached.clear()


def test_overview_outcome_heatmaps_rank_counts_and_keep_unknowns_in_denominators():
    def records(product, outcomes):
        return [
            {"product_key": product, "session_id": f"{product}-{index}",
             "item": {"product_id": product, "brand": "Brand", "product_name": product,
                      "pack_size": "500g", "outcome": outcome}}
            for index, outcome in enumerate(outcomes)
        ]

    products = (
        records("A", ["accepted"] * 10 + ["unknown"] * 10)
        + records("B", ["accepted"] * 9)
        + records("C", ["rejected"] * 4 + ["deferred"] * 3 + ["unknown"] * 3)
        + records("D", ["unknown"] * 5)
    )
    panels = a.overview_panels([conversation(product_assessable=44)], {"products": products})
    accepted = panels["most_accepted_products"]
    assert [row["key"] for row in accepted] == ["A", "B"]
    assert accepted[0]["count"] == 10
    assert accepted[0]["rate"] == 50
    assert accepted[1]["rate"] == 100
    rejected = panels["most_rejected_products"]
    assert len(rejected) == 1 and rejected[0]["key"] == "C"
    assert rejected[0]["count"] == 4
    assert rejected[0]["rate"] == 40
    assert rejected[0]["discussed"] == 10
    assert a.overview_panels([], {})["most_accepted_products"] == []
    assert a.overview_panels([], {})["most_rejected_products"] == []


def test_overview_outcome_heatmaps_bound_results_and_break_ties_consistently():
    products = [
        {"key": str(i), "name": f"Product {i}", "discussed": 1,
         "accepted": 1, "rejected": 0, "sufficient": False}
        for i in reversed(range(8))
    ]
    ranked = a.product_outcome_rankings(products, "accepted")
    assert [row["name"] for row in ranked] == [f"Product {i}" for i in range(6)]
    assert all(not row["sufficient"] for row in ranked)
    assert a.product_outcome_rankings(products, "rejected") == []


def test_product_heatmaps_distinguish_absent_discussions_from_zero_outcomes():
    rows = [
        {"product_key": "A", "territory": "North", "item": {"outcome": "accepted"}},
        {"product_key": "A", "territory": "North", "item": {"outcome": "unknown"}},
        {"product_key": "A", "territory": "South", "item": {"outcome": "rejected"}},
        {"product_key": "A", "territory": "South", "item": {"outcome": "deferred"}},
        {"product_key": "A", "territory": "South", "item": {"outcome": "discussed_only"}},
        {"product_key": "A", "territory": "South", "item": {"outcome": "unknown"}},
        {"product_key": "B", "territory": "East", "item": {"outcome": "accepted"}},
    ]
    ranked = [{"key": "A", "name": "Product A", "sufficient": False}]
    cells = a.product_outcome_heatmap_cells(rows, ranked, "accepted")
    by_territory = {row["territory"]: row for row in cells}
    assert by_territory["North"]["rate"] == 50
    assert by_territory["South"]["rate"] == 0
    assert by_territory["South"]["discussed"] == 4
    assert by_territory["South"]["outcomes"] == {
        "accepted": 0, "rejected": 1, "deferred": 1, "discussed_only": 1, "unknown": 1,
    }
    assert by_territory["South"]["overall_count"] == 1
    assert by_territory["South"]["overall_rank"] == 1
    rejected = a.product_outcome_heatmap_cells(rows, ranked, "rejected")
    assert next(row for row in rejected if row["territory"] == "South")["rate"] == 25
    assert by_territory["East"]["rate"] is None
    assert by_territory["East"]["discussed"] == 0


def test_product_opportunity_rows_classify_observed_rates_without_a_limited_data_type(monkeypatch):
    from frontend.components import overview

    monkeypatch.setattr(overview, "policy", lambda: {
        "minimum_sample": 5, "product_matrix_frequency_percent": 50, "product_high_performing_percent": 80,
    })

    def product(key, frequency, acceptance, **updates):
        return {"key": key, "name": key, "frequency": frequency, "acceptance": acceptance,
                "sufficient": True, "conversations": 6, "sample": 10, "discussed": 10,
                "unknown": 0, "accepted": round(acceptance / 10) if acceptance is not None else 0, **updates}

    rows = overview.product_opportunity_rows([
        product("strong", 50, 80), product("expand", 49, 80),
        product("needs", 49, 79), product("improve", 50, 79),
        product("unknown", 90, 10, unknown=6), product("small", 30, 90, sufficient=False),
        product("missing", None, 60), product("missing_acceptance", 90, None),
    ])
    by_key = {row["key"]: row for row in rows}
    assert {key: row["opportunity"] for key, row in by_key.items()} == {
        "strong": "Strong performer", "expand": "Expand reach", "needs": "Needs attention",
        "improve": "Address purchase barriers", "unknown": "Address purchase barriers",
        "small": "Expand reach", "missing": "Needs attention", "missing_acceptance": "Needs attention",
    }
    assert [r["opportunity_priority"] for r in rows] == sorted(r["opportunity_priority"] for r in rows)
    assert by_key["missing"]["frequency"] is None
    assert by_key["missing_acceptance"]["acceptance"] is None
    assert "missing" in by_key["missing"]["opportunity_explanation"]
    assert overview.product_opportunity_rows([]) == []


def test_product_opportunities_show_full_names_and_open_the_selected_product(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from frontend.components import overview

    selected = []
    monkeypatch.setattr(overview, "navigate", lambda section, filters: selected.append((section, filters)))
    rows = [{"key": "example", "name": "Example Brand Long Product Name 500g", "frequency": 60,
             "acceptance": 40, "conversations": 6, "sample": 10, "accepted": 4, "discussed": 10,
             "sufficient": True, "unknown": 0}]
    app = AppTest.from_string(
        "from frontend.components.overview import product_opportunities\nproduct_opportunities(" + repr(rows) + ")"
    ).run()
    assert not app.exception
    markup = " ".join(item.value for item in app.markdown)
    assert rows[0]["name"] in markup
    assert "60%" in markup and "40%" in markup
    assert "6/10 conversations" in markup and "4/10 discussions" in markup
    assert "Address purchase barriers" in markup
    assert "Limited data" not in markup and "Improve conversion" not in markup
    assert not app.get("plotly_chart")
    app.selectbox(key="overview_opportunity_type").set_value("Strong performer").run()
    assert not app.exception and not app.button
    assert any("No products match this opportunity type" in item.value for item in app.info)
    app.selectbox(key="overview_opportunity_type").set_value("Address purchase barriers").run()
    app.button(key="overview_opportunity:example").click().run()
    assert not app.exception
    assert selected[-1] == ("products", {"product": "example"})


def test_opportunity_filter_shows_only_matching_rows_and_keeps_selection_and_empty_state():
    from streamlit.testing.v1 import AppTest

    from backend.app.services.demo_analytics import request
    from frontend.components.overview import OPPORTUNITY_TYPES, product_opportunity_rows

    app = AppTest.from_string(
        "from backend.app.services.demo_analytics import request\n"
        "from frontend.components.overview import product_opportunities\n"
        "data = request('/analytics/overview', {'start':'2026-11-11','end':'2026-12-10'})\n"
        "rows = data['datasets']['product_matrix']\n"
        "product_opportunities(rows, key_prefix='test')\n", default_timeout=30,
    ).run()
    assert not app.exception
    rows = product_opportunity_rows(request(
        "/analytics/overview", {"start": "2026-11-11", "end": "2026-12-10"}
    )["datasets"]["product_matrix"])
    selector = app.selectbox(key="test_opportunity_type")
    assert selector.options == ["All opportunities", *OPPORTUNITY_TYPES]
    for opportunity in OPPORTUNITY_TYPES:
        app.selectbox(key="test_opportunity_type").set_value(opportunity).run()
        assert not app.exception
        expected = {"test_opportunity:" + row["key"] for row in rows if row["opportunity"] == opportunity}
        assert {button.key for button in app.button} == expected
        if not expected:
            assert any("No products match this opportunity type" in item.value for item in app.info)
        app.run()
        assert app.selectbox(key="test_opportunity_type").value == opportunity
    app.selectbox(key="test_opportunity_type").set_value("All opportunities").run()
    assert len(app.button) == len(rows)


def test_overview_opportunities_render_existing_dataset_without_new_response_fields():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_string(
        "from backend.app.services.demo_analytics import request\n"
        "from frontend.components.overview import render\n"
        "data = request('/analytics/overview', {'start':'2026-11-11','end':'2026-12-10'})\n"
        "data['datasets'].pop('product_opportunities', None)\n"
        "render(data)\n", default_timeout=30,
    ).run()
    assert not app.exception
    assert not any(item.value == "No assessable product discussions in this period." for item in app.info)
    assert len([button for button in app.button if button.key.startswith("overview_opportunity:")]) > 0
    assert any("Naga Maida 500g" in item.value for item in app.markdown)


def test_opportunity_table_still_shows_empty_state_when_source_really_has_no_products():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_string(
        "from frontend.components.overview import product_opportunities\nproduct_opportunities([])"
    ).run()
    assert not app.exception
    assert any(item.value == "No assessable product discussions in this period." for item in app.info)
    assert not app.button


def test_products_tab_uses_the_shared_table_and_rows_open_product_details():
    from streamlit.testing.v1 import AppTest

    from frontend.components.analytics import cached

    cached.clear()
    app = AppTest.from_string(
        "from backend.app.services.demo_analytics import request\n"
        "from frontend.components.products import render\n"
        "params = {'start':'2026-11-11','end':'2026-12-10'}\n"
        "revision = request('/analytics/version')['version']\n"
        "render(request('/analytics/products', params), params, revision)\n", default_timeout=30,
    ).run()
    assert not app.exception
    headings = " ".join(item.value for item in app.markdown)
    assert "Product Opportunities" in headings
    assert "Product Opportunity Matrix" not in headings
    buttons = [button for button in app.button if button.key.startswith("products_opportunity:")]
    assert buttons
    product_name = buttons[0].label.removeprefix("View product: ")
    app.button(key=buttons[0].key).click().run()
    assert not app.exception
    assert len(app.get("dialog")) == 1
    assert any(item.value == product_name for item in app.subheader)
    cached.clear()

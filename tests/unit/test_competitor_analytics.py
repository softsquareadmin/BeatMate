from copy import deepcopy
from datetime import date

from streamlit.testing.v1 import AppTest

from backend.app.schemas.analytics import AnalyticsFilters
from backend.app.services import analytics as a
from backend.app.services import competitor_analytics as c
from tests.unit.test_analytics import conversation, topics


def competitor_fixture(business_analysis):
    raw = topics(business_analysis.model_dump(mode="json"))
    expanded = {key: [] for key in raw}
    conversations = []
    for i in range(12):
        day = date(2026, 12, 6 if i < 6 else 7)
        conversations.append(conversation(day=day, competitor_assessable=1, objection_assessable=1))
        for key, rows in raw.items():
            for record in rows:
                row = deepcopy(record)
                row.update(
                    session_id=f"visit-{i}",
                    run_id=f"run-{i}",
                    day=day,
                    coverage={
                        "competitors": "assessed",
                        "products": "assessed",
                        "competitive_objections": "assessed",
                    },
                )
                if key == "competitors":
                    row["item"]["competitor_name"] = "Sample Rival" if i < 9 else "Other Rival"
                    row["item"]["preference_reasons"] = [
                        "Lower purchase price",
                        "Lower purchase price",
                        "An unclear preference",
                        "Better promotion and lower price",
                    ]
                if key == "competitive_objections":
                    row["item"]["resolution"] = ("resolved", "partially_resolved", "unresolved", "unknown")[
                        i % 4
                    ]
                expanded[key].append(row)
    return conversations, expanded


def build(conversations, raw, previous_conversations=(), previous=None):
    return c.panels(
        AnalyticsFilters(start="2026-12-01", end="2026-12-07"),
        conversations,
        raw,
        previous_conversations,
        previous,
    )


def test_competitor_distinct_counts_preference_categories_and_resolution(business_analysis):
    conversations, raw = competitor_fixture(business_analysis)
    raw["competitors"] *= 3
    raw["competitive_objections"] *= 3
    panels, metrics = build(conversations, raw)
    assert metrics["brands"].value == 2
    assert metrics["mentions"].value == 12
    assert metrics["unresolved"].value == 3
    assert metrics["objection_resolution"].denominator == 9
    assert metrics["objection_resolution"].value == 33.33
    radar = panels["competitor_radar"][0]
    assert radar["conversations"] == 9 and radar["prevalence"] == 75
    price = next(
        r for r in panels["competitor_preferences"] if r["competitor_key"] == "" and r["key"] == "price"
    )
    assert price["count"] == 12
    unclassified = next(
        r
        for r in panels["competitor_preferences"]
        if r["competitor_key"] == "" and r["key"] == "unclassified"
    )
    assert unclassified["count"] == 12
    assert "Better promotion and lower price" in unclassified["examples"]
    assert c.preference_category("not cheaper") == "unclassified"
    assert c.preference_category("mystery terms") == "unclassified"
    assert all(r["count"] == 3 for r in panels["competitor_outcomes"] if not r["competitor_key"])
    assert len(panels["competitor_actions"]) <= 3


def test_aliases_ambiguous_identity_and_local_product_linkage(business_analysis, monkeypatch):
    conversations, raw = competitor_fixture(business_analysis)
    rules = {**a.policy(), "competitor_aliases": {"sample rival alias": "sample rival"}}
    monkeypatch.setattr(a, "policy", lambda: rules)
    raw["competitors"][0]["item"]["competitor_name"] = "Sample Rival Alias"
    uncertain = deepcopy(raw["competitors"][0])
    uncertain["item"].update(
        competitor_id="uncertain", competitor_name="Ambiguous Rival", identification_status="uncertain"
    )
    punctuation = deepcopy(uncertain)
    punctuation["item"].update(
        competitor_id="punctuation", competitor_name="Sample.Rival", identification_status="identified"
    )
    raw["competitors"].extend([uncertain, punctuation])
    # A local product ID from a different visit must not attach to this record.
    raw["products"] = [
        r for r in raw["products"] if not (r["run_id"] == "run-0" and r["item"]["product_id"] == "P1")
    ]
    panels, metrics = build(conversations, raw)
    assert metrics["brands"].value == 3
    assert next(r for r in panels["competitor_radar"] if r["key"] == "sample rival")["conversations"] == 9
    assert all(r["key"] != "ambiguous rival" for r in panels["competitor_radar"])
    associated = next(
        r
        for r in panels["competitive_matrix"]
        if r["product_key"] == "Rava" and r["competitor_key"] == "sample rival"
    )
    assert associated["count"] == 8
    assert panels["competitor_context"][0]["uncertain_records"] == 1


def test_matrix_zero_unavailable_and_unknown_outcomes(business_analysis):
    conversations, raw = competitor_fixture(business_analysis)
    for row in raw["products"]:
        if row["product_key"] == "Maida":
            row["coverage"]["competitors"] = "not_assessable"
    panels, _ = build(conversations, raw)
    assert all(
        r["count"] is None and r["sample"] == 0
        for r in panels["competitive_matrix"]
        if r["product_key"] == "Maida"
    )
    assert all(r["count"] == 0 for r in panels["competitive_matrix"] if r["product_key"] == "Vermicelli")
    for row in raw["competitive_objections"]:
        row["item"].update(resolution="unknown", salesperson_response="A response was provided")
    _, metrics = build(conversations, raw)
    assert metrics["objection_resolution"].value is None
    assert metrics["unresolved"].value == 0
    panels, empty = build([conversation(competitor_assessable=0, objection_assessable=0)], {})
    assert all(m.value is None for m in empty.values())
    assert panels["competitor_actions"] == []
    _, zero = build([conversation(competitor_assessable=1, objection_assessable=1)], {})
    assert zero["brands"].value == 0 and zero["mentions"].value == 0


def test_price_comparability_and_minimum_samples(business_analysis):
    conversations, raw = competitor_fixture(business_analysis)
    panels, metrics = build(conversations, raw, conversations, raw)
    assert len(panels["competitor_prices"]) == 12
    assert panels["competitor_prices"][0]["difference"] == 4
    assert panels["competitor_prices"][0]["competitor_pack_size"] == "0.5kg"
    assert metrics["mentions"].delta == 0
    assert all(r["count"] is not None for r in panels["competitor_trends"] if r["sample"])
    assert all(r["count"] is None for r in panels["competitor_trends"] if not r["sample"])
    for row in raw["competitors"]:
        row["item"]["commercial_details"]["price_type"] = "mrp"
    panels, _ = build(conversations, raw)
    assert panels["competitor_prices"] == []
    for row in raw["competitors"]:
        row["item"]["commercial_details"].update(price_type="retailer_purchase_price", pricing_unit="box")
    for row in raw["products"]:
        row["item"]["commercial_details"]["pricing_unit"] = "box"
    assert build(conversations, raw)[0]["competitor_prices"] == []
    small = {key: rows[:1] for key, rows in raw.items()}
    panels, metrics = build(conversations[:1], small, conversations[:1], small)
    assert panels["competitor_actions"] == []
    assert all(r["count"] is None for r in panels["competitor_trends"])
    assert all(m.delta is None for m in metrics.values())


def test_competitor_comparative_actions_require_current_and_prior_evidence(business_analysis):
    conversations, raw = competitor_fixture(business_analysis)
    previous = deepcopy(raw)
    for row in previous["competitors"]:
        row["item"]["competitor_name"] = "Other Rival"
    panels, _ = build(conversations, raw, conversations, previous)
    emerging = [r for r in panels["competitor_recommendations"] if r["action"] == "Investigate"]
    assert len(emerging) == 1 and emerging[0]["competitor"] == "sample rival"
    assert "does not establish a newly launched brand" in emerging[0]["description"]
    for index, row in enumerate(previous["competitors"]):
        row["item"]["competitor_name"] = "Sample Rival" if index < 6 else "Other Rival"
    panels, _ = build(conversations, raw, conversations, previous)
    assert any(
        r["action"] == "Prioritize" and r["competitor"] == "sample rival"
        for r in panels["competitor_recommendations"]
    )
    insufficient = deepcopy(conversations)
    for row in insufficient:
        row["competitor_assessable"] = 0
    panels, metrics = build(conversations, raw, insufficient, previous)
    assert not any(r["action"] in {"Investigate", "Prioritize"} for r in panels["competitor_recommendations"])
    assert metrics["mentions"].delta is None


def test_competitor_summary_and_clickable_matrix_profile(business_analysis, monkeypatch):
    from frontend.components import analytics as ui
    from frontend.services import api

    conversations, raw = competitor_fixture(business_analysis)
    calls = []

    def get(path, params=None, **kwargs):
        if path == "/platform/settings":
            return {"demo_mode": False, "analytics_data_source": "Live data"}
        calls.append((path, params))
        if path.endswith("/version"):
            return {"version": "TEST MODE COMPETITORS"}
        if path.endswith("/filters"):
            return {"salesperson": [], "territory": [], "product": []}
        if path == "/analytics/sessions":
            return {"rows": [], "total": 0, "page": 1, "page_size": 25}
        if path.startswith("/analytics/details/"):
            return []
        subset = deepcopy(raw)
        if params.get("competitor"):
            subset["competitors"] = [
                r
                for r in subset["competitors"]
                if a.competitor_key(r["item"]["competitor_name"]) == params["competitor"]
            ]
        if params.get("product"):
            subset["products"] = [r for r in subset["products"] if r["product_key"] == params["product"]]
        return a.build(
            "competitors", AnalyticsFilters(start=params["start"], end=params["end"]), conversations, subset
        ).model_dump(mode="json")

    monkeypatch.setattr(api, "get", get)
    ui.cached.clear()
    app = AppTest.from_string(
        'import streamlit as st\nst.session_state.setdefault("analytics:section","Competitors")\nfrom frontend.views.analytics_dashboard import render\nrender()'
    ).run(timeout=30)
    assert not app.exception
    assert not app.dataframe and not app.number_input and not app.text_input and not app.expander
    assert not any("/details/" in path for path, _ in calls)
    app.selectbox(key="competitor:preference_brand").select("other rival").run(timeout=30)
    assert not app.exception
    app.button(key="competitor_cell_0_0").click().run(timeout=30)
    assert not app.exception
    assert len(app.get("dialog")) == 1
    assert any(
        path == "/analytics/competitors"
        and params.get("competitor") == "sample rival"
        and params.get("product") == "Rava"
        for path, params in calls
    )
    assert any(path == "/analytics/details/competitors" for path, _ in calls)
    # Profile subviews load without exposing local identifiers in their display tables.
    app = AppTest.from_string(
        "from frontend.components.competitors import details\n"
        'details({"start":"2026-12-01","end":"2026-12-07"},"TEST MODE PROFILE",competitor="sample rival",product="Rava")'
    ).run(timeout=30)
    for view in (
        "Full competitive matrix",
        "Comparable prices",
        "Competitive objections",
        "Profile & trends",
        "Brand switching context",
    ):
        next(s for s in app.selectbox if s.label == "Explore").select(view).run(timeout=30)
        assert not app.exception
    ui.cached.clear()

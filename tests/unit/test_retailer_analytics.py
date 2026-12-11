from streamlit.testing.v1 import AppTest

from backend.app.schemas.analytics import AnalyticsFilters
from backend.app.services import analytics as a
from tests.unit.test_analytics import conversation, sales_fixture


def retailer_fixture(business_analysis):
    conversations, raw = sales_fixture(business_analysis)
    locations = {}
    for index, row in enumerate(conversations):
        address = "East Road" if index % 2 == 0 else "West Road"
        row.update(store="Shared Shop", address=address, store_key="Shared Shop | " + address)
        locations[row["day"], row["salesperson"]] = (address, row["store_key"])
    for rows in raw.values():
        for row in rows:
            address, key = locations[row["day"], row["salesperson"]]
            row.update(store="Shared Shop", address=address, store_key=key)
    switches = [r for r in raw["retailer_insights"] if r["item"]["category"] == "switching_condition"]
    for row in switches[:10]:
        row["item"]["finding_type"] = "retailer_statement"
    return conversations, raw


def test_retailer_identities_record_grain_and_statement_only_switching(business_analysis):
    conversations, raw = retailer_fixture(business_analysis)
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    raw["retailer_insights"] *= 2
    panels, metrics = a.retailer_panels(f, conversations, raw)
    assert metrics["retailers_engaged"].value == 2
    assert metrics["retailer_records"].value == 40
    assert metrics["switching_opportunities"].value == 10
    assert {r["address"] for r in panels["retailer_performance"]} == {"East Road", "West Road"}
    assert all(r["conversations"] == 10 for r in panels["retailer_performance"])
    assert all(r["conversations"] == 20 and r["prevalence"] == 100 for r in panels["retailer_priorities"])
    assert all(r["sample"] == 10 for r in panels["retailer_trends"])
    assert any(r["source"] == "retailer_statement" for r in panels["retailer_actions"])


def test_retailer_missing_identities_and_unknown_denominators(business_analysis):
    conversations, raw = retailer_fixture(business_analysis)
    conversations.append(
        conversation(n=1, store="Unknown", address="", store_key=" | ", retailer_assessable=0)
    )
    conversations.append(
        conversation(
            n=1, store="Missing address", address="", store_key="Missing address | ", retailer_assessable=0
        )
    )
    panels, metrics = a.retailer_panels(
        AnalyticsFilters(start="2026-12-01", end="2026-12-07"), conversations, raw
    )
    assert metrics["retailers_engaged"].value == 3
    assert panels["retailer_context"][0]["unidentified_conversations"] == 1
    assert panels["retailer_context"][0]["missing_address_profiles"] == 1
    assert not any(r["name"] == "Unknown" for r in panels["retailer_performance"])
    missing = next(r for r in panels["retailer_performance"] if r["name"] == "Missing address")
    assert missing["acceptance"] is None
    empty = [conversation(known=0, committed=0, retailer_assessable=0)]
    _, metrics = a.retailer_panels(AnalyticsFilters(start="2026-12-01", end="2026-12-07"), empty, {})
    assert metrics["commitment"].value is None
    assert metrics["retailer_records"].value is None
    assert metrics["switching_opportunities"].value is None


def test_retailer_zero_vs_missing_trends_and_promotion_interest(business_analysis):
    conversations, raw = retailer_fixture(business_analysis)
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    second = max(r["day"] for r in conversations)
    category = next(
        r["item"]["category"]
        for r in raw["retailer_insights"]
        if r["item"]["category"] != "switching_condition"
    )
    raw["retailer_insights"] = [
        r for r in raw["retailer_insights"] if r["day"] != second or r["item"]["category"] != category
    ]
    panels, _ = a.retailer_panels(f, conversations, raw)
    assert (
        next(r for r in panels["retailer_trends"] if r["date"] == str(second) and r["category"] == category)[
            "prevalence"
        ]
        == 0
    )
    for row in conversations:
        if row["day"] == second:
            row["retailer_assessable"] = 0
    raw["retailer_insights"] = [r for r in raw["retailer_insights"] if r["day"] != second]
    for row in raw["retailer_insights"]:
        row["item"]["category"] = "promotional_influence"
    raw["schemes"] = []
    panels, _ = a.retailer_panels(f, conversations, raw)
    assert all(r["prevalence"] is None for r in panels["retailer_trends"] if r["date"] == str(second))
    promo = [r for r in panels["retailer_recommendations"] if r["category"] == "promotional_influence"]
    assert promo and promo[0]["source"] == "retailer_insights"
    assert "interest alone does not prove purchase influence" in promo[0]["recommendation"].lower()


def test_retailer_main_summary_and_individual_profile(business_analysis, monkeypatch):
    from frontend.components import analytics as ui
    from frontend.services import api

    conversations, raw = retailer_fixture(business_analysis)
    calls = []

    def get(path, params=None, **kwargs):
        if path == "/platform/settings":
            return {"demo_mode": False, "analytics_data_source": "Live data"}
        calls.append((path, params))
        if path == "/analytics/version":
            return {"version": "TEST MODE RETAILERS"}
        if path == "/analytics/filters":
            return {"salesperson": [], "territory": [], "product": []}
        if path == "/analytics/sessions":
            return {"rows": [], "total": 0, "page": 1, "page_size": 25}
        if path.startswith("/analytics/details/"):
            return []
        subset = [r for r in conversations if not params.get("store") or r["store_key"] == params["store"]]
        records = {
            key: [r for r in rows if not params.get("store") or r["store_key"] == params["store"]]
            for key, rows in raw.items()
        }
        return a.build(
            path.rsplit("/", 1)[-1],
            AnalyticsFilters(start=params["start"], end=params["end"]),
            subset,
            records,
        ).model_dump(mode="json")

    monkeypatch.setattr(api, "get", get)
    ui.cached.clear()
    app = AppTest.from_string(
        'import streamlit as st\nst.session_state.setdefault("analytics:section","Retailers")\nfrom frontend.views.analytics_dashboard import render\nrender()'
    ).run(timeout=30)
    assert not app.exception
    assert not app.dataframe
    assert not app.text_input
    assert not app.number_input
    assert not app.expander
    assert len(app.multiselect(key="retailer:trend_categories").value) == 2
    app.button(key="retailer_name_0").click().run(timeout=30)
    assert not app.exception
    assert len(app.get("dialog")) == 1
    assert any(
        path == "/analytics/sessions" and params.get("store") == "Shared Shop | East Road"
        for path, params in calls
    )
    ui.cached.clear()

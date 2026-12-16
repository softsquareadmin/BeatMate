from copy import deepcopy

from streamlit.testing.v1 import AppTest

from backend.app.schemas.analytics import AnalyticsFilters
from backend.app.services import analytics as a
from tests.unit.test_analytics import sales_fixture


def scheme_fixture(business_analysis):
    conversations, raw = sales_fixture(business_analysis)
    for row in conversations:
        row["scheme_assessable"] = row["n"]
    missed = []
    for row in raw["schemes"]:
        item = row["item"]
        item["eligibility_status"] = "eligible"
        gift = item["scheme_id"] == "S1"
        item["accuracy"] = "matched" if gift else "mismatch"
        item["catalogue_scheme_id"] = "approved-gift" if gift else "approved-discount"
        if gift:
            missed.append(
                {
                    **row,
                    "catalogue_scheme_name": "Approved missed offer",
                    "item": {
                        "missed_scheme_id": "M1",
                        "catalogue_scheme_id": "approved-missed",
                        "product_ids": [],
                        "eligibility_status": "eligible",
                        "reason": "TEST MODE confirmed missed opportunity",
                    },
                }
            )
    raw["missed_schemes"] = missed
    return conversations, raw


def test_scheme_metrics_grain_and_supported_gaps(business_analysis):
    conversations, raw = scheme_fixture(business_analysis)
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    # Repeated copies of the same local record must not inflate commercial counts.
    raw["schemes"] *= 2
    raw["missed_schemes"] *= 2
    panels, metrics = a.scheme_panels(f, conversations, raw)
    assert metrics["schemes_discussed"].value == 40
    assert metrics["influenced"].value == 20
    assert metrics["scheme_accuracy"].value == 50
    assert metrics["scheme_accuracy"].denominator == 40
    assert metrics["scheme_influence"].value == 50
    assert metrics["scheme_influence"].denominator == 40
    assert sum(row["discussions"] for row in panels["scheme_people"]) == 40
    assert sum(row["influenced"] for row in panels["scheme_people"]) == 20
    assert {r["key"]: r["count"] for r in panels["communication_gaps"]} == {"missed": 20, "mismatch": 20}
    assert panels["scheme_ranked"][0]["influence"] == 100
    assert all(r["assessed"] == 20 for r in panels["scheme_trend"])
    assert all(r["rate"] == 50 for r in panels["scheme_trend"])
    assert [r["action"] for r in panels["scheme_actions"]] == ["Improve"]
    assert {r["action"] for r in panels["scheme_recommendations"]} == {
        "Improve", "Maintain", "Prioritize", "Focus"
    }
    assert any(r["name"] == "Approved missed offer" for r in panels["scheme_choices"])


def test_scheme_actions_show_lowest_influence_before_limiting(business_analysis):
    conversations, raw = scheme_fixture(business_analysis)
    template = raw["schemes"][0]
    records = []
    for name, influenced, sample in (
        ("Weak", 3, 10),
        ("Weaker", 1, 10),
        ("Weakest", 0, 10),
        ("Third weakest", 2, 10),
        ("Strong", 10, 10),
        ("At threshold", 4, 10),
        ("Insufficient sample", 0, 3),
    ):
        for index in range(sample):
            row = deepcopy(template)
            row.update(run_id=f"{name}-{index}", session_id=f"{name}-{index}")
            row["item"].update(
                catalogue_scheme_id=name,
                scheme_name=name,
                purchase_influence="scheme_driven_conversion" if index < influenced else "regular_purchase",
            )
            records.append(row)
    raw["schemes"] = records
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    panels, _ = a.scheme_panels(f, conversations, raw)
    assert [r["scheme_name"] for r in panels["scheme_actions"]] == [
        "Weakest", "Weaker", "Third weakest"
    ]
    assert [r["influence"] for r in panels["scheme_actions"]] == [0, 10, 20]
    assert all(r["count"] == 10 and r["conversations"] == 10 for r in panels["scheme_actions"])
    assert panels["scheme_ranked"][0]["name"] == "Strong"
    assert {r["scheme_name"] for r in panels["scheme_recommendations"]} == {
        "Strong", "Weak", "Weaker", "Weakest", "Third weakest", "Promotional communication"
    }
    raw["schemes"] = [r for r in records if r["item"]["scheme_name"] == "Strong"]
    panels, _ = a.scheme_panels(f, conversations, raw)
    assert any(r["action"] == "Maintain" for r in panels["scheme_actions"])
    assert not any(r["action"] == "Improve" for r in panels["scheme_actions"])


def test_scheme_unknowns_and_missing_information(business_analysis):
    conversations, raw = scheme_fixture(business_analysis)
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    raw["missed_schemes"] = []
    for row in raw["schemes"]:
        row["item"].update(
            purchase_influence="unknown", eligibility_status="unknown", accuracy="not_assessable"
        )
    panels, metrics = a.scheme_panels(f, conversations, raw)
    assert metrics["scheme_influence"].value is None
    assert metrics["scheme_accuracy"].value is None
    assert panels["scheme_ranked"] == []
    assert panels["scheme_actions"] == []
    assert panels["communication_gaps"] == []
    assert all(row["influenced"] == 0 and row["influence"] is None and row["accuracy"] is None
               for row in panels["scheme_people"])
    for row in conversations:
        row["scheme_assessable"] = 0
    panels, metrics = a.scheme_panels(f, conversations, {})
    assert all(metric.value is None for metric in metrics.values())
    raw["missed_schemes"] = [
        {
            "run_id": "r",
            "session_id": "s",
            "item": {
                "missed_scheme_id": "m",
                "eligibility_status": "unknown",
                "catalogue_scheme_id": "catalogue",
            },
        }
    ]
    assert a.scheme_panels(f, conversations, raw)[0]["communication_gaps"] == []


def test_scheme_small_samples_comparisons_and_unmatched(business_analysis):
    conversations, raw = scheme_fixture(business_analysis)
    f = AnalyticsFilters(start="2026-12-01", end="2026-12-07")
    result = a.build("schemes", f, conversations, raw, conversations, deepcopy(raw))
    assert result.metrics["scheme_accuracy"].delta == 0
    assert result.metrics["influenced"].delta == 0
    one = {"schemes": raw["schemes"][:1], "missed_schemes": []}
    panels, _ = a.scheme_panels(f, conversations, one)
    assert panels["scheme_ranked"] == []
    assert panels["scheme_actions"] == []
    for row in raw["schemes"]:
        row["item"]["catalogue_scheme_id"] = None
    panels, _ = a.scheme_panels(f, conversations, raw)
    assert all(r["unmatched"] for r in panels["scheme_performance"])


def test_scheme_ui_summary_and_salesperson_comparison(business_analysis, monkeypatch):
    from frontend.components import analytics as ui
    from frontend.services import api

    conversations, raw = scheme_fixture(business_analysis)
    calls = []

    def get(path, params=None, **kwargs):
        if path == "/platform/settings":
            return {"demo_mode": False, "analytics_data_source": "Live data"}
        calls.append((path, params))
        if path == "/analytics/version":
            return {"version": "TEST MODE SCHEMES"}
        if path == "/analytics/filters":
            return {"salesperson": [], "territory": [], "product": []}
        if path.startswith("/analytics/details/"):
            return []
        return a.build(
            "schemes", AnalyticsFilters(start=params["start"], end=params["end"]), conversations, raw
        ).model_dump(mode="json")

    monkeypatch.setattr(api, "get", get)
    ui.cached.clear()
    app = AppTest.from_string(
        'import streamlit as st\nst.session_state.setdefault("analytics:section","Schemes")\nfrom frontend.views.analytics_dashboard import render\nrender()'
    ).run(timeout=30)
    assert not app.exception
    assert not app.dataframe
    assert not app.text_input
    assert not app.number_input
    assert not app.expander
    markup = "\n".join(element.value for element in app.markdown)
    assert "Lowest-performing Schemes" in markup
    assert "Salesperson Scheme Performance" in markup
    assert "Scheme Communication Gaps" not in markup
    assert 'aria-label="Salesperson Scheme Performance"' in markup
    assert "Influenced<br>purchases" in markup
    assert "Lowest influence first" in markup
    assert "bm-scheme-insight-low" in markup
    assert "Low influence" in markup
    assert "<b>0.0%</b>" in markup
    assert "Review promotional attractiveness and the stored retailer feedback." not in markup
    assert app.button(key="scheme_insight_0").label == "→"
    assert not any(p.startswith("/analytics/details/") for p, _ in calls)
    app.button(key="scheme_insight_0").click().run(timeout=30)
    assert not app.exception
    assert len(app.get("dialog")) == 1
    assert any(path == "/analytics/schemes" and params.get("scheme") for path, params in calls)
    app.button(key="scheme_view_salespeople").click().run(timeout=30)
    assert not app.exception
    assert len(app.get("dialog")) == 1
    assert any(select.value == "Salesperson comparison" for select in app.selectbox if select.label == "Explore")
    assert any(p == "/analytics/details/schemes" for p, _ in calls)
    ui.cached.clear()


def test_salesperson_scheme_table_preserves_zero_unknown_and_empty_results():
    rows = [
        {"name": "Unknown", "discussions": 5, "influenced": 0, "influence": None,
         "influence_sample": 0, "accuracy": None, "accuracy_sample": 0},
        {"name": "Zero", "discussions": 5, "influenced": 0, "influence": 0,
         "influence_sample": 5, "accuracy": 0, "accuracy_sample": 5},
        {"name": "Higher", "discussions": 10, "influenced": 2, "influence": 20,
         "influence_sample": 10, "accuracy": 100, "accuracy_sample": 5},
    ]
    app = AppTest.from_string(
        "from frontend.components.schemes import salesperson_performance\n"
        "salesperson_performance(" + repr(rows) + ")"
    ).run()
    assert not app.exception
    markup = " ".join(element.value for element in app.markdown)
    assert markup.index('scope="row">Higher') < markup.index('scope="row">Zero') < markup.index('scope="row">Unknown')
    assert '<strong>0%</strong>' in markup and '<strong>N/A</strong>' in markup
    app = AppTest.from_string(
        "from frontend.components.schemes import salesperson_performance\nsalesperson_performance([])"
    ).run()
    assert not app.exception
    assert any("No salesperson scheme discussions" in item.value for item in app.info)

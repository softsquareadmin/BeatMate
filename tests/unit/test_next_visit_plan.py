from copy import deepcopy

import pytest
from streamlit.testing.v1 import AppTest

from backend.app.core.analysis_policy import analysis_policy
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.services.business_report import build_business_report
from backend.app.services.report_highlights import enrich_report_sections, next_visit_priorities
from frontend.services import api


@pytest.fixture
def plan_report(config, business_analysis):
    analysis = business_analysis.model_dump(mode="json")
    presentation = build_business_report(config, business_analysis, {}, analysis_policy())
    presentation["metadata"] = {
        "store": "Test shop", "salesperson": "Test rep", "recording_date": "2026-12-13",
        "duration_seconds": 600, "configuration_name": config.name,
    }
    return {"analysis": analysis, "presentation": presentation, "run": {"id": "next-visit"},
            "session": {"is_test": True}}


def test_plan_uses_recorded_issues_commitments_and_opportunities_without_ai(plan_report, monkeypatch):
    from backend.app.integrations.litellm.client import llm

    def forbidden(*args, **kwargs):
        pytest.fail("The next-visit plan must not call a model")

    monkeypatch.setattr(llm, "complete", forbidden)
    original = deepcopy(plan_report)
    result = enrich_report_sections(plan_report["presentation"], plan_report["analysis"])
    rows = result["performance"]["next_visit_priorities"]
    assert [row["source_ids"] for row in rows] == [["A2"], ["A1"], ["A3"]]
    assert [row["kind"] for row in rows] == ["unresolved", "commitment", "next_visit_opportunity"]
    actions = {row["action_id"]: row for row in plan_report["analysis"]["action_items"]}
    for row in rows:
        action = actions[row["source_ids"][0]]
        assert row["description"] == action["description"]
        assert row["title"] == action["title"]
        assert row["owner"] == action["owner"] and row["due_date"] == action["due_date"]
        assert row["product_ids"] == action["related_product_ids"]
    assert rows[1]["source"] == "Recorded commitment"
    assert rows[1]["owner"] == "Test Rep"
    assert rows[0]["owner"] is None and rows[0]["due_date"] is None
    assert rows[0]["product_label"] == "Maida 1kg"
    assert rows[0]["context"] == "Retailer reports a cheaper competitor."
    assert plan_report == original
    assert enrich_report_sections(result, plan_report["analysis"]) == result


def test_deduplication_retains_product_links_but_never_adds_quantities(plan_report):
    products = {row["product_id"]: row for row in plan_report["presentation"]["products_and_orders"]["product_matrix"]}
    action = plan_report["analysis"]["action_items"][0]
    duplicate = {**action, "action_id": "duplicate", "related_product_ids": ["P4"]}
    rows = next_visit_priorities(products, [action, duplicate], [], [])
    assert len(rows) == 1
    assert rows[0]["product_ids"] == ["P1", "P4"]
    assert rows[0]["source_ids"] == ["A1", "duplicate"]
    assert rows[0]["description"] == action["description"]
    differing_quantity = {**action, "action_id": "other", "description": "Confirm 3 boxes."}
    original_quantity = {**action, "description": "Confirm 2 boxes."}
    assert len(next_visit_priorities(products, [original_quantity, differing_quantity], [], [])) == 2


def test_plan_only_falls_back_to_explicit_unresolved_advice_and_coaching(plan_report):
    data = plan_report["presentation"]
    products = {row["product_id"]: row for row in data["products_and_orders"]["product_matrix"]}
    objections = data["competitors"]["competitive_objections"]
    coaching = data["performance"]["improvements"]
    rows = next_visit_priorities(products, [], objections, coaching)
    assert len(rows) == 2
    assert rows[0]["description"] == objections[0]["recommended_response"]
    assert rows[0]["context"] == objections[0]["objection"]
    assert rows[0]["source"] == "Suggested response to an unresolved objection"
    assert rows[1]["description"] == coaching[0]["recommended_approach"]
    assert rows[1]["source"] == "Coaching recommendation"
    actions = [plan_report["analysis"]["action_items"][0]]
    mixed = next_visit_priorities(products, actions, objections, coaching)
    assert [row["kind"] for row in mixed] == ["unresolved", "commitment", "coaching"]
    resolved = [{**objections[0], "resolution": "resolved"}]
    no_approach = [{**coaching[0], "recommended_approach": None}]
    assert next_visit_priorities(products, [], resolved, no_approach) == []


def test_old_cached_report_gets_plan_without_changes_to_scores_or_other_tabs(plan_report):
    cached = deepcopy(plan_report["presentation"])
    cached["performance"].pop("next_visit_priorities")
    before = deepcopy(cached)
    updated = enrich_report_sections(cached, plan_report["analysis"])
    for field in before:
        if field != "performance":
            assert updated[field] == before[field]
    for field in before["performance"]:
        assert updated["performance"][field] == before["performance"][field]
    assert updated["performance"]["next_visit_priorities"]
    assert cached == before
    # Presentation-only consumers can use the previously stored follow-up list.
    assert enrich_report_sections(cached)["performance"]["next_visit_priorities"]


def test_plan_caps_three_priorities_without_deleting_action_items(config, plan_report):
    analysis = deepcopy(plan_report["analysis"])
    action = analysis["action_items"][-1]
    analysis["action_items"] += [{**action, "action_id": f"more-{index}", "description": f"Review {index} trial packs."}
                                 for index in range(4)]
    report = build_business_report(config, BusinessAnalysisResponse.model_validate(analysis), {}, analysis_policy())
    assert len(report["performance"]["next_visit_priorities"]) == 3
    assert len(analysis["action_items"]) == 7


def test_performance_plan_renders_for_cached_report_and_does_not_fetch_again(plan_report, monkeypatch):
    original, calls = deepcopy(plan_report), []
    plan_report["presentation"]["performance"].pop("next_visit_priorities")

    def get(path, **kwargs):
        calls.append(path)
        return deepcopy(plan_report)

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string(
        "from frontend.views.report import render_report\nrender_report('session', 'next-visit', report_only=True)"
    ).run()
    app.radio(key="report:next-visit:tab").set_value("performance").run()
    assert not app.exception
    markup = "\n".join(item.value for item in app.markdown)
    assert markup.index("Next Visit Plan") < markup.index("Overall effectiveness")
    assert markup.count('class="bm-report-highlight next-visit"') == 3
    assert "Confirm terms before revisiting the price objection." in markup
    assert "Recorded commitment" in markup and "Owner: Test Rep" in markup
    assert "From this call:" in markup
    assert "Evaluation scorecard" in markup and "Coaching priorities" in markup
    app.run()
    assert not app.exception
    assert calls == ["/sessions/session/runs/next-visit/report"]
    assert plan_report["analysis"] == original["analysis"]


def test_no_actions_or_recommendations_shows_empty_state(config, plan_report, monkeypatch):
    analysis = deepcopy(plan_report["analysis"])
    analysis["action_items"] = []
    analysis["competitive_objections"] = []
    analysis["coaching"]["improvements"] = []
    plan_report["analysis"] = analysis
    plan_report["presentation"] = build_business_report(
        config, BusinessAnalysisResponse.model_validate(analysis), {}, analysis_policy(),
    ) | {"metadata": plan_report["presentation"]["metadata"]}
    monkeypatch.setattr(api, "get", lambda *args, **kwargs: deepcopy(plan_report))
    app = AppTest.from_string(
        "from frontend.views.report import render_report\nrender_report('session', 'next-visit', report_only=True)"
    ).run()
    app.radio(key="report:next-visit:tab").set_value("performance").run()
    assert not app.exception
    markup = "\n".join(item.value for item in app.markdown)
    assert "no recorded follow-up actions" in markup
    assert 'class="bm-report-highlight next-visit"' not in markup


def test_pdf_includes_same_next_visit_priorities_and_preserves_raw_analysis(plan_report, monkeypatch):
    from backend.app.services import report_export
    from backend.app.services.reports import export_json, export_pdf

    paragraphs, paragraph = [], report_export.Paragraph

    def capture(value, style):
        paragraphs.append(value)
        return paragraph(value, style)

    monkeypatch.setattr(report_export, "Paragraph", capture)
    original = deepcopy(plan_report)
    assert export_pdf(plan_report).startswith(b"%PDF")
    output = "\n".join(paragraphs)
    assert "Next Visit Plan" in output
    for row in plan_report["presentation"]["performance"]["next_visit_priorities"]:
        assert row["description"] in output
    assert "Recorded commitment" in output and "Owner: Test Rep" in output
    assert "next_visit_priorities" in export_json(plan_report).decode()
    assert plan_report == original

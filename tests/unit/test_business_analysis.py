import json
from copy import deepcopy

import pytest
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from backend.app.ai.prompts.business_analysis import messages
from backend.app.ai.validation.business import validate_business
from backend.app.core.analysis_policy import analysis_policy
from backend.app.core.errors import AppError
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.configuration import Configuration
from backend.app.services.business_report import (
    build_business_report,
    business_metrics,
    comparable_prices,
    competitive_market_rows,
    scheme_communication_review,
)
from backend.app.services.reports import export_json, export_pdf
from frontend.services import api


def test_configured_scheme_communication_is_independent_of_acceptance(config, business_analysis):
    scheme = business_analysis.schemes[0]
    scheme.catalogue_scheme_id = "configured-1"
    scheme.purchase_influence = "rejected"
    knowledge = {"schemes": [
        {"id": "configured-1", "name": "Configured gift", "product": "Rava", "terms": "Approved gift terms"},
        {"id": "configured-2", "name": "Another gift", "product": "Rava", "terms": "Different terms"},
    ]}
    report = build_business_report(config, business_analysis, knowledge, analysis_policy())
    rows = report["schemes"]["communication_review"]
    assert len(rows) == 2
    assert rows[0]["communication_status"] == "Explained"
    assert rows[0]["configured_terms"] == "Approved gift terms"
    assert rows[0]["communicated_terms"] == scheme.communicated_terms
    assert rows[1]["communication_status"] == "Not explained"
    assert rows[1]["communicated_terms"] is None
    business_analysis.coverage.schemes = "not_assessable"
    rows = build_business_report(config, business_analysis, knowledge, analysis_policy())["schemes"]["communication_review"]
    assert rows[0]["communication_status"] == "Explained"
    assert rows[1]["communication_status"] == "Not assessable"


@pytest.mark.parametrize("accuracies,terms,expected", [
    (["mismatch"], "Buy 10, get 1 free at Rs 50", "mismatch"),
    (["matched", "mismatch"], "Buy 10, get 1 free at Rs 50", "mismatch"),
    (["matched"], "Buy 10, get 1 free at Rs 50", "matched"),
    (["matched", "not_assessable"], "Buy 10, get 1 free at Rs 50", "not_assessable"),
    (["not_assessable"], "Buy 10, get 1 free at Rs 50", "not_assessable"),
    (["mismatch"], " ", "not_assessable"),
    ([], "Buy 10, get 1 free at Rs 50", "not_assessable"),
])
def test_scheme_review_preserves_accuracy_and_requires_approved_terms(accuracies, terms, expected):
    schemes = [{"catalogue_scheme_id": "offer", "accuracy": accuracy,
                "communicated_terms": "Buy 10, get 2 free at Rs 45"} for accuracy in accuracies]
    knowledge = {"schemes": [{"id": "offer", "terms": terms}]}
    row = scheme_communication_review(schemes, knowledge, "assessed")[0]
    assert row["accuracy"] == expected
    assert row["communication_status"] == ("Explained" if schemes else "Not explained")


@pytest.fixture
def structured_report(config, business_analysis):
    p = build_business_report(config, validate_business(business_analysis, config, {}), {}, analysis_policy())
    p["metadata"] = {
        "store": "Test Shop",
        "salesperson": "Test Rep",
        "recording_date": "2026-12-03T12:00:00+05:30",
        "duration_seconds": 630,
        "configuration_name": config.name,
    }
    return {
        "session": {"is_test": True},
        "run": {"id": "run", "config_snapshot": config.model_dump(mode="json")},
        "analysis": business_analysis.model_dump(mode="json"),
        "presentation": p,
    }


def test_ten_topics_eight_separate_criteria_and_compact_prompt(config, evidence):
    assert len(config.modules) == 7
    assert sum(len(m.topics) for m in config.modules) == 10
    assert len(config.criteria) == 8
    payload = messages(config.model_dump(mode="json"), evidence.model_dump(), {}, {"store": "TEST MODE"})
    inputs = json.loads(payload[1]["content"].split("\n", 1)[1])
    assert len(inputs["rubric_sets"]) == 1
    assert len(inputs["criteria"]) == 8
    assert all(c["rubric_set_id"] == "R1" and "condition" not in c for c in inputs["criteria"])
    assert inputs["conversation_evidence"] == evidence.model_dump(exclude_none=True)
    assert "input_audio" not in str(payload)
    assert "segment_ids" not in BusinessAnalysisResponse.model_json_schema()["properties"]


def test_saved_configuration_uses_current_executive_summary_instructions(config, evidence):
    saved = config.model_dump(mode="json")
    saved["modules"][0]["topics"][0]["rule"] = "Retired long summary instructions"
    current = Configuration.model_validate(saved)
    payload = messages(current.model_dump(mode="json"), evidence.model_dump(), {}, {})
    inputs = json.loads(payload[1]["content"].split("\n", 1)[1])
    overview = next(module for module in inputs["modules"] if module["id"] == "overview")
    summary = next(topic for topic in overview["topics"] if topic["id"] == "overview.summary")
    rule = analysis_policy()["modules"][0]["topics"][0]["rule"]
    assert summary["instructions"] == rule
    assert "Retired long summary instructions" not in str(payload)
    assert "2–3 sentences, maximum 60 words" in rule
    assert "2–3 sentences, maximum 60 words" in payload[0]["content"]
    assert "visit_summary.summary" in payload[0]["content"]


def test_unknowns_scoring_and_no_aggregate_quantities(config, business_analysis):
    metrics = business_metrics(business_analysis, config)
    assert metrics["overall_score"] == 70
    assert metrics["assessed_criteria"] == 2 and metrics["assessed_weight"] == 30
    assert metrics["products_discussed"] == 4 and metrics["products_accepted"] == 1
    assert metrics["schemes_influenced_purchase"] == 1
    assert metrics["compliance_percentage"] is None
    assert metrics["missed_scheme_status"] == "not_assessable"
    assert not any("quantity" in key for key in metrics)
    business_analysis.coverage.products = "not_assessable"
    assert business_metrics(business_analysis, config)["products_accepted"] is None
    assert business_metrics(business_analysis, config)["product_outcome_distribution"] is None
    for evaluation in business_analysis.evaluations:
        evaluation.applicability, evaluation.score = "not_assessable", None
    assert business_metrics(business_analysis, config)["overall_score"] is None


@pytest.mark.parametrize(
    "mutation,match",
    [
        (lambda r: setattr(r.products[1], "product_id", "P1"), "unique IDs"),
        (lambda r: r.schemes[0].product_ids.append("missing"), "unknown product"),
        (lambda r: setattr(r.competitive_objections[0], "competitor_id", "missing"), "unknown competitor"),
        (lambda r: setattr(r.products[0], "catalogue_product_id", "invented"), "catalogue product"),
        (lambda r: setattr(r.schemes[0], "accuracy", "matched"), "approved catalogue terms"),
        (lambda r: setattr(r.sales_opportunities[-1], "status", "successful"), "Recommended opportunities"),
        (lambda r: r.evaluations.pop(), "every configured criterion"),
        (lambda r: setattr(r.coverage, "products", "not_discussed"), "Coverage contradicts"),
    ],
)
def test_invalid_references_and_contradictions_rejected(config, business_analysis, mutation, match):
    mutation(business_analysis)
    with pytest.raises(AppError, match=match):
        validate_business(business_analysis, config, {})


def test_product_canonicalization_remaps_relationships(config, business_analysis):
    duplicate = business_analysis.products[0].model_copy(deep=True)
    duplicate.product_id, duplicate.pack_size = "P5", "0.5kg"
    business_analysis.products.append(duplicate)
    business_analysis.schemes[0].product_ids = ["P5"]
    result = validate_business(business_analysis, config, {})
    assert len(result.products) == 4
    assert result.schemes[0].product_ids == ["P1"]
    duplicate.order_details = "Conflicting quantity"
    result.products.append(duplicate)
    with pytest.raises(AppError, match="conflicting commercial outcomes"):
        validate_business(result, config, {})


def test_regional_language_product_names_remain_distinct(config, business_analysis):
    business_analysis.products[0].product_name = "ரவை"
    business_analysis.products[1].product_name = "மைதா"
    for product in business_analysis.products[:2]:
        product.brand, product.pack_size = "நாகா", "500g"
    result = validate_business(business_analysis, config, {})
    assert len(result.products) == 4
    assert result.products[0].product_name == "ரவை"
    assert result.products[1].product_name == "மைதா"


def test_approved_terms_and_missed_eligibility(config, business_analysis):
    knowledge = {
        "schemes": [
            {"id": "catalogue-1", "terms": "Authoritative stored terms"},
            {"id": "catalogue-2", "terms": "Another eligible offer"},
        ]
    }
    scheme = business_analysis.schemes[0]
    scheme.catalogue_scheme_id, scheme.accuracy, scheme.eligibility_status = (
        "catalogue-1",
        "matched",
        "eligible",
    )
    scheme.approved_terms = "AI must not rewrite this"
    validated = validate_business(business_analysis, config, knowledge)
    assert validated.schemes[0].approved_terms == "Authoritative stored terms"
    assert business_metrics(validated, config)["compliance_percentage"] == 100
    payload = validated.model_dump(mode="json")
    payload["missed_schemes"] = [
        {
            "missed_scheme_id": "M1",
            "catalogue_scheme_id": "catalogue-2",
            "product_ids": ["P1"],
            "eligibility_status": "eligible",
            "reason": "Requirement and eligible offer established; offer not communicated.",
        }
    ]
    payload["coverage"]["missed_schemes"] = "assessed"
    result = validate_business(BusinessAnalysisResponse.model_validate(payload), config, knowledge)
    assert business_metrics(result, config)["missed_scheme_status"] == "missed"
    payload["missed_schemes"][0]["catalogue_scheme_id"] = "catalogue-1"
    with pytest.raises(AppError, match="cannot also be classified as missed"):
        validate_business(BusinessAnalysisResponse.model_validate(payload), config, knowledge)
    payload["missed_schemes"][0]["eligibility_status"] = "unknown"
    with pytest.raises(ValidationError):
        BusinessAnalysisResponse.model_validate(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("pack_size", "1kg"),
        ("product_name", "Maida"),
        ("identification_status", "uncertain"),
        ("price_type", "mrp"),
        ("currency", "USD"),
        ("pricing_unit", "box"),
        ("reported_price", None),
    ],
)
def test_incompatible_prices_are_excluded(business_analysis, field, value):
    products = [r.model_dump() for r in business_analysis.products]
    competitor = business_analysis.competitors[0].model_dump()
    assert comparable_prices(products, [competitor], {})[0]["difference"] == 4
    if field in {"pack_size", "product_name", "identification_status"}:
        competitor[field] = value
    else:
        competitor["commercial_details"][field] = value
    assert comparable_prices(products, [competitor], {}) == []


def test_schema_rejects_generated_metrics_and_non_finite_prices(business_analysis):
    payload = business_analysis.model_dump(mode="json")
    payload["overall_score"] = 99
    with pytest.raises(ValidationError):
        BusinessAnalysisResponse.model_validate(payload)
    payload.pop("overall_score")
    payload["products"][0]["commercial_details"]["reported_price"] = float("nan")
    with pytest.raises(ValidationError):
        BusinessAnalysisResponse.model_validate(payload)


def test_frozen_configuration_ignores_later_policy(config):
    policy = analysis_policy()
    policy["modules"][0]["topics"][0]["id"] = "historical.summary"
    frozen = Configuration.model_validate(config.model_dump(), context={"backend_policy": policy})
    assert frozen.modules[0].topics[0].id == "historical.summary"
    assert Configuration.model_validate(config.model_dump()).modules[0].topics[0].id == "overview.summary"


def test_typed_outcomes_align_with_backend_classifications():
    from typing import get_args

    from backend.app.schemas.business_analysis import ProductOutcome, VisitOutcome

    policy = analysis_policy()
    groups = {
        group["id"]: {v["id"].split(".", 1)[1] for v in group["values"]} for group in policy["categories"]
    }
    assert groups["product_outcomes"] == set(get_args(ProductOutcome))
    assert groups["visit_outcomes"] == set(get_args(VisitOutcome))


def test_all_exports_use_same_selected_run(structured_report):
    exported = json.loads(export_json(structured_report))
    assert exported["analysis"]["schema_version"] == "2.0"
    assert exported["presentation"]["metrics"]["overall_score"] == 70
    pdf = export_pdf(structured_report)
    assert pdf.startswith(b"%PDF") and len(pdf) > 8000
    assert "evidence" not in exported


def test_scheme_mismatch_highlights_only_confirmed_rows_in_ui_and_pdf(structured_report, monkeypatch):
    from reportlab.lib import colors

    from backend.app.services import report_export

    rows = [
        {"scheme_name": "Quantity offer", "product_label": "Rava", "configured_terms": "Buy 10, get 1 free",
         "communicated_terms": "Buy 10, get 2 free", "communication_status": "Explained", "accuracy": "mismatch"},
        {"scheme_name": "Price offer", "product_label": "Maida", "configured_terms": "Rs 50",
         "communicated_terms": "Rs 50", "communication_status": "Explained", "accuracy": "matched"},
        {"scheme_name": "Unclear offer", "product_label": "Flour", "configured_terms": "Rs 50",
         "communicated_terms": "Discount unclear", "communication_status": "Explained", "accuracy": "not_assessable"},
    ]
    structured_report["presentation"]["schemes"]["communication_review"] = rows
    monkeypatch.setattr(api, "get", lambda *args, **kwargs: deepcopy(structured_report))
    app = AppTest.from_string(
        "from frontend.views.report import render_report\nrender_report('session', 'run')"
    ).run()
    app.radio(key="report:run:tab").set_value("schemes").run()
    assert not app.exception
    html = next(item.value for item in app.markdown if "Quantity offer" in item.value)
    assert html.count('class="bm-report-row-mismatch"') == 1
    assert html.count("Terms mismatch") == 1
    assert "Buy 10, get 1 free" in html and "Buy 10, get 2 free" in html
    tables = []
    original_table = report_export.LongTable

    def capture_table(*args, **kwargs):
        table = original_table(*args, **kwargs)
        if args[0][0][0].getPlainText() == "Configured scheme":
            assert args[0][1][1].getPlainText().startswith("Terms mismatch")
            tables.append(table)
        return table

    monkeypatch.setattr(report_export, "LongTable", capture_table)
    assert export_pdf(structured_report).startswith(b"%PDF")
    assert len(tables) == 1
    scheme_table = tables[0]
    highlights = [cmd for cmd in scheme_table._bkgrndcmds if cmd[-1] == colors.HexColor("#FFF0EE")]
    assert highlights == [("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#FFF0EE"))]


def test_report_tabs_filters_and_show_more_use_cached_payload(structured_report, evidence, monkeypatch):
    paths = []

    def get(path, **kwargs):
        paths.append(path)
        if path.endswith("/conversation"):
            return {"schema_version": "1.0", "package": evidence.model_dump()}
        if path.endswith("/audio"):
            return {"url": "https://example.invalid/audio.wav"}
        return deepcopy(structured_report)

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string(
        "from frontend.views.report import render_report\nrender_report('session', 'run')"
    ).run(timeout=10)
    assert not app.exception
    assert "Next Steps" not in app.radio(key="report:run:tab").options
    for tab in ("products", "schemes", "retailer", "competition", "performance", "overview"):
        app.radio(key="report:run:tab").set_value(tab).run()
        assert not app.exception, tab
        if tab == "products":
            app.selectbox(key="report:run:outcome_filter").set_value("Accepted").run()
            next(button for button in app.button if button.label.startswith("Show more")).click().run()
            assert not app.exception
            assert any(button.label == "Show less" for button in app.button)
    assert paths == ["/sessions/session/runs/run/report"]
    app.button(key="report:run:view_conversation").click().run()
    assert not app.exception
    assert len(app.get("dialog")) == 1
    assert not any(item.label == "Recording & transcript" for item in app.expander)
    assert paths[-1] == "/sessions/session/conversation"
    assert not any(r.key == "report:run:transcript_language" for r in app.radio)
    assert any("English transcript" in c.value for c in app.caption)
    app.run()
    assert paths.count("/sessions/session/conversation") == 1
    assert not any(path.endswith("/audio") for path in paths)


def test_scheme_review_refreshes_older_report_cache(structured_report, monkeypatch):
    structured_report["presentation"]["schemes"]["communication_review"] = [{
        "scheme_name": "Configured gift", "product_label": "Rava", "configured_terms": "One free pack",
        "communicated_terms": "One free pack", "communication_status": "Explained",
    }]
    paths = []

    def get(path, **kwargs):
        paths.append(path)
        return deepcopy(structured_report)

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string(
        "import streamlit as st\n"
        "st.session_state['report_payload:run'] = {'presentation': {}}\n"
        "from frontend.views.report import render_report\nrender_report('session', 'run')"
    ).run()
    app.radio(key="report:run:tab").set_value("schemes").run()
    assert not app.exception and not app.error
    assert any("Configured gift" in item.value and "Explained" in item.value for item in app.markdown)
    assert paths == ["/sessions/session/runs/run/report"]


def test_missing_scheme_comparison_reports_api_mismatch(structured_report):
    p = deepcopy(structured_report["presentation"])
    p["schemes"].pop("communication_review")
    app = AppTest.from_string(
        "from frontend.views.report import _schemes\n" + f"_schemes({p!r}, 'test:')"
    ).run()
    assert not app.exception
    assert "running API" in app.error[0].value
    assert not any("No configured schemes" in item.value for item in app.markdown)


def test_order_preview_uses_accepted_products_and_closes_without_saving(structured_report, monkeypatch):
    paths = []
    original = deepcopy(structured_report)

    def get(path, **kwargs):
        paths.append(path)
        return deepcopy(structured_report)

    def forbidden(*args, **kwargs):
        raise AssertionError("Order preview must not save or submit data")

    monkeypatch.setattr(api, "get", get)
    monkeypatch.setattr(api, "post", forbidden)
    app = AppTest.from_string(
        "from frontend.views.report import render_report\nrender_report('session', 'run')"
    ).run()
    app.radio(key="report:run:tab").set_value("products").run()
    app.selectbox(key="report:run:outcome_filter").set_value("Rejected").run()
    for close in ("cancel_order", "confirm_order"):
        app.button(key="report:run:open_order").click().run()
        assert not app.exception
        preview = next(m.value for m in app.markdown if "Quantity ordered" in m.value)
        assert "Rava 500g" in preview and "Two boxes verbally agreed" in preview
        assert "Maida" not in preview and "Wheat Flour" not in preview
        app.button(key="report:run:" + close).click().run()
        assert not app.exception
        assert not any("Quantity ordered" in m.value for m in app.markdown)
    assert paths == ["/sessions/session/runs/run/report"]
    assert structured_report == original


def test_order_preview_disabled_without_accepted_products(structured_report, monkeypatch):
    matrix = structured_report["presentation"]["products_and_orders"]["product_matrix"]
    structured_report["presentation"]["products_and_orders"]["product_matrix"] = [
        row for row in matrix if row["outcome"] != "accepted"
    ]
    monkeypatch.setattr(api, "get", lambda *args, **kwargs: deepcopy(structured_report))
    app = AppTest.from_string(
        "from frontend.views.report import render_report\nrender_report('session', 'run')"
    ).run()
    app.radio(key="report:run:tab").set_value("products").run()
    assert not app.exception
    assert app.button(key="report:run:open_order").disabled


def test_competitor_and_objection_details_do_not_fetch(structured_report, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Detail views must use cached records")

    monkeypatch.setattr(api, "get", forbidden)
    app = AppTest.from_string(
        "from frontend.views.report import _competitor_details, _objection_details\n"
        f"_competitor_details({structured_report['presentation']['competitors']['competitor_records'][0]!r})\n"
        f"_objection_details({structured_report['presentation']['competitors']['competitive_objections'][0]!r})"
    ).run()
    assert not app.exception


def test_clickable_rows_open_both_details_from_cache(structured_report, monkeypatch):
    paths = []

    def get(path, **kwargs):
        paths.append(path)
        return deepcopy(structured_report)

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string(
        "from frontend.views.report import render_report\nrender_report('session', 'run')"
    ).run()
    app.radio(key="report:run:tab").set_value("competition").run()
    assert not any("Competitors identified" in m.value or "<h3>Competitive objections" in m.value for m in app.markdown)
    assert not any(button.label == "Play" for button in app.button)
    assert not app.get("audio")
    assert not any("<span>Audio</span>" in m.value for m in app.markdown)
    app.button(key="detail:report:run:market_rowsP1").click().run()
    assert not app.exception
    assert any("Test Competitor" in item.value for item in app.markdown)
    assert any("Retailer objection" in item.value for item in app.markdown)
    assert not app.get("audio")
    assert paths == ["/sessions/session/runs/run/report"]


def test_market_rows_combine_competitors_by_actual_product(structured_report):
    p = structured_report["presentation"]
    data = p["competitors"]
    competitor = deepcopy(data["competitor_records"][0])
    competitor.update(competitor_id="C2", competitor_name="Another Brand", product_label="Competitor pack")
    objection = deepcopy(data["competitive_objections"][0])
    objection.update(objection_id="CO2", competitor_id="C2", objection_label="Shelf turnover", resolution="unresolved")
    first = deepcopy(data["competitive_objections"][0])
    first["objection_label"] = "Price concern"
    rows = competitive_market_rows(
        p["products_and_orders"]["product_matrix"], [*data["competitor_records"], competitor],
        [first, objection], data["comparable_prices"],
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["product_label"] == p["products_and_orders"]["product_matrix"][0]["product_label"]
    assert row["competitor_names"] == "Test Competitor, Another Brand"
    assert row["objection_labels"] == "Price concern, Shelf turnover"
    assert row["resolution"] == "unresolved"
    assert len(row["competitive_objections"]) == 2
    assert row["competitive_objections"][1]["objection"] == objection["objection"]


def test_market_rows_keep_competitors_without_objections_and_unlinked_records(structured_report):
    p = structured_report["presentation"]
    data = p["competitors"]
    competitor = deepcopy(data["competitor_records"][0])
    competitor.update(competitor_id="uncertain", competitor_name="Unconfirmed", own_product_id=None,
                      identification_status="uncertain")
    rows = competitive_market_rows(p["products_and_orders"]["product_matrix"],
                                   [*data["competitor_records"], competitor], [], [])
    assert len(rows) == 2
    assert rows[0]["objection_labels"] == "No objection recorded"
    assert rows[0]["resolution"] == "not_applicable"
    assert rows[1]["product_label"] == "Product not linked"
    assert rows[1]["competitor_names"] == "Unconfirmed (uncertain)"


def test_objection_labels_are_dynamic_short_and_backward_compatible(business_analysis):
    from backend.app.schemas.business_analysis import CompetitiveObjection

    old = business_analysis.competitive_objections[0].model_dump(exclude={"objection_label"})
    old["concern_segment_ids"] = ["s1", "s2"]
    assert CompetitiveObjection.model_validate(old).objection_label is None
    assert "concern_segment_ids" not in CompetitiveObjection.model_json_schema()["properties"]
    assert "concern_segment_ids" not in CompetitiveObjection.model_validate(old).model_dump()
    assert old["concern_segment_ids"] == ["s1", "s2"]
    for name in ("Shelf turnover", "Credit gap", "Seasonal demand shift"):
        assert CompetitiveObjection.model_validate({**old, "objection_label": name}).objection_label == name
    with pytest.raises(ValidationError, match="at most three words"):
        CompetitiveObjection.model_validate({**old, "objection_label": "This objection label is too long"})

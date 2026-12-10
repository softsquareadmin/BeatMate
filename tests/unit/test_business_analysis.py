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
from backend.app.services.business_report import build_business_report, business_metrics, comparable_prices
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
    app.button(key="detail:report:run:competitor_rowsC1").click().run()
    assert not app.exception
    assert any(item.value == "Test Competitor" for item in app.subheader)
    app.run()  # Dismissed dialogs leave the report widgets available.
    app.button(key="detail:report:run:objection_rowsCO1").click().run()
    assert not app.exception
    assert any("Retailer objection" in item.value for item in app.markdown)
    assert paths == ["/sessions/session/runs/run/report"]

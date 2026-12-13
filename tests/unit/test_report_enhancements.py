from copy import deepcopy

import pytest
from streamlit.testing.v1 import AppTest

from backend.app.core.analysis_policy import analysis_policy
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.services.business_report import build_business_report
from backend.app.services.report_highlights import enrich_report_sections
from frontend.services import api


def present(config, data):
    return build_business_report(config, BusinessAnalysisResponse.model_validate(data), {}, analysis_policy())


@pytest.fixture
def source(business_analysis):
    return business_analysis.model_dump(mode="json")


@pytest.fixture
def report(config, source):
    p = present(config, source)
    p["metadata"] = {
        "store": "Fixture shop",
        "salesperson": "Fixture rep",
        "recording_date": "2026-12-03T12:00:00+05:30",
        "duration_seconds": 600,
        "configuration_name": config.name,
    }
    return {"analysis": source, "presentation": p, "run": {"id": "run"}, "session": {"is_test": True}}


def test_highlights_preserve_source_data_other_tabs_and_original_collections(report, monkeypatch):
    from backend.app.integrations.litellm.client import llm

    def forbidden(*args, **kwargs):
        pytest.fail("Presentation must not invoke AI")

    monkeypatch.setattr(llm, "complete", forbidden)
    original = deepcopy(report)
    p = enrich_report_sections(report["presentation"], report["analysis"])
    assert report == original
    for section in ("overview", "schemes", "performance", "metrics", "metadata", "tabs", "coverage"):
        assert p[section] == original["presentation"][section]
    for section in ("products_and_orders", "retailer", "competitors"):
        for key, rows in original["presentation"][section].items():
            assert p[section][key] == rows
    assert p == enrich_report_sections(p, report["analysis"])
    assert enrich_report_sections({"schema_version": "1.0", "sections": []}) == {
        "schema_version": "1.0",
        "sections": [],
    }


def test_successful_opportunities_group_products_without_summing_commitments(config, source):
    source["action_items"] = []
    source["products"][2].update(
        outcome="accepted", order_status="verbal_commitment", order_details="Three trial bags verbally agreed"
    )
    source["sales_opportunities"] = [
        {
            "opportunity_id": f"op-{index}",
            "product_ids": [pid],
            "type": "cross_sell",
            "status": "successful",
            "finding_type": "observed",
            "description": f"Retailer accepted {name} as a trial after the product proposal.",
        }
        for index, (pid, name) in enumerate((("P1", "Rava"), ("P3", "Wheat Flour"), ("P1", "Rava")))
    ]
    rows = present(config, source)["products_and_orders"]["opportunity_highlights"]
    assert len(rows) == 1
    assert rows[0]["classification"] == "Successful cross-sell" and rows[0]["tone"] == "green"
    assert rows[0]["product_ids"] == ["P1", "P3"]
    assert rows[0]["quantities"] == [
        "Rava 500g: Two boxes verbally agreed; gift is a different product.",
        "Wheat Flour 5kg: Three trial bags verbally agreed",
    ]
    assert source["products"][0]["order_status"] == "verbal_commitment"


def test_rejections_alone_are_not_missed_sales_and_conditional_interest_is_supported(config, source):
    source["sales_opportunities"] = []
    source["action_items"] = []
    for product in source["products"]:
        product["purchase_barriers"] = []
        product["reason"] = None
    source["products"][1]["reason"] = "Retailer is not interested in this product."
    assert present(config, source)["products_and_orders"]["opportunity_highlights"] == []
    source["products"][2]["reason"] = "Retailer will consider this category after store expansion."
    rows = present(config, source)["products_and_orders"]["opportunity_highlights"]
    assert len(rows) == 1 and rows[0]["classification"] == "Future opportunity"
    assert rows[0]["product_ids"] == ["P3"] and rows[0]["tone"] == "amber"
    assert rows[0]["next_action"]


def test_suggested_missed_opportunities_are_not_presented_as_observed_losses(config, source):
    source["action_items"] = []
    source["sales_opportunities"] = [source["sales_opportunities"][-1]]
    row = present(config, source)["products_and_orders"]["opportunity_highlights"][0]
    assert row["classification"] == "Potential missed opportunity"
    assert row["tone"] == "amber" and row["source"] == "Suggested opportunity"
    source["sales_opportunities"][0].update(status="attempted", finding_type="observed")
    row = present(config, source)["products_and_orders"]["opportunity_highlights"][0]
    assert row["tone"] == "red" and row["source"] == "Observed opportunity"


def test_retailer_conditions_feedback_sources_and_product_links_are_consolidated(config, source):
    condition = "Retailer would order if the purchase price improves."
    feedback = "Previous online discounts caused complaints about retailer margins."
    source["retailer_insights"] = [
        {
            "insight_id": "RI1",
            "category": "price_sensitivity",
            "title": "Price condition",
            "description": condition,
            "related_product_ids": ["P1"],
            "finding_type": "retailer_statement",
        },
        {
            "insight_id": "RI2",
            "category": "price_sensitivity",
            "title": "Repeated price condition",
            "description": condition,
            "related_product_ids": ["P2"],
            "finding_type": "inference",
        },
        {
            "insight_id": "RI3",
            "category": "profitability",
            "title": "Online margin feedback",
            "description": feedback,
            "related_product_ids": ["P2"],
            "finding_type": "retailer_statement",
        },
        {
            "insight_id": "RI4",
            "category": "supply",
            "title": "Supply interruption",
            "description": "Retailer reported a long delivery interruption.",
            "related_product_ids": ["P3"],
            "finding_type": "retailer_statement",
        },
        {
            "insight_id": "RI5",
            "category": "switching_condition",
            "title": "Store plans",
            "description": "May reconsider the category after renovation.",
            "related_product_ids": ["P4"],
            "finding_type": "inference",
        },
        {
            "insight_id": "RI6",
            "category": "inventory",
            "title": "Assortment feedback",
            "description": "Too many variants create inventory pressure.",
            "related_product_ids": [],
            "finding_type": "retailer_statement",
        },
    ]
    for product in source["products"]:
        product["purchase_barriers"] = [condition] if product["product_id"] in {"P2", "P3"} else []
    data = present(config, source)["retailer"]
    assert len(data["buying_triggers"]) == 2 and len(data["voice_of_retailer"]) == 3
    price = next(row for row in data["buying_triggers"] if row["description"] == condition)
    assert price["product_ids"] == ["P1", "P2", "P3"]
    assert price["source"] == "Retailer-reported feedback · Paraphrased"
    inferred = next(row for row in data["buying_triggers"] if "renovation" in row["description"])
    assert "AI-supported interpretation" in inferred["source"]
    assert all(row["business_implication"] for row in data["voice_of_retailer"])
    assert feedback in [row["description"] for row in data["voice_of_retailer"]]
    assert not {row["description"] for row in data["buying_triggers"]}.intersection(
        row["description"] for row in data["voice_of_retailer"]
    )


def test_deduplication_does_not_merge_different_prices_or_negations():
    from backend.app.services.report_highlights import same_finding

    assert not same_finding(
        "The reported product purchase price was INR 45 per pack.",
        "The reported product purchase price was INR 46 per pack.",
    )
    assert not same_finding(
        "Retailer is willing to buy if stock improves.", "Retailer is not willing to buy if stock improves."
    )


def test_retailer_highlights_prioritize_direct_feedback_and_affected_products(config, source):
    for product in source["products"]:
        product["purchase_barriers"] = []
    conditions = [f"Retailer would order if recorded condition {index} is met." for index in range(4)]
    source["retailer_insights"] = [
        {
            "insight_id": f"RI{index}",
            "category": "price_sensitivity",
            "title": f"Condition {index}",
            "description": conditions[index],
            "related_product_ids": ids,
            "finding_type": "inference" if index == 0 else "retailer_statement",
        }
        for index, ids in enumerate((["P1", "P2", "P3"], ["P1"], ["P2"], ["P2", "P3"]))
    ]
    rows = present(config, source)["retailer"]["buying_triggers"]
    assert [row["description"] for row in rows] == [conditions[index] for index in (3, 2, 1, 0)]


def test_three_highlight_sections_are_capped_without_show_more(report):
    retailer = report["presentation"]["retailer"]
    data = {}
    for field in ("buying_triggers", "voice_of_retailer"):
        data[field] = [{**deepcopy(retailer[field][0]), "title": f"Finding {index}"} for index in range(5)]
    competitive = {
        "intelligence_alerts": [
            {
                **deepcopy(report["presentation"]["competitors"]["intelligence_alerts"][0]),
                "title": f"Alert {index}",
            }
            for index in range(5)
        ]
    }
    app = AppTest.from_string(
        "import streamlit as st\n"
        "from frontend.components.report_insights import retailer_intelligence, competitive_intelligence\n"
        "retailer_intelligence(st.session_state['retailer'], 'test:')\n"
        "competitive_intelligence(st.session_state['competitors'], 'test:')"
    )
    app.session_state["retailer"] = data
    app.session_state["competitors"] = competitive
    for field in ("buying_triggers", "voice_of_retailer", "competitive_alerts"):
        app.session_state["report_more:test:" + field] = True
    app.run()
    assert not app.exception
    markup = "\n".join(item.value for item in app.markdown)
    for kind in ("trigger", "feedback", "competitive"):
        assert markup.count(f'class="bm-report-highlight {kind} ') == 3
    assert not any(button.label.startswith(("Show more", "Show less")) for button in app.button)
    assert (
        len(data["buying_triggers"])
        == len(data["voice_of_retailer"])
        == len(competitive["intelligence_alerts"])
        == 5
    )


def test_shared_evidence_has_distinct_sales_and_retailer_presentations(config, source):
    condition = "Retailer will consider the category once the store expansion is complete."
    source["sales_opportunities"] = []
    source["action_items"] = []
    source["products"][2].update(reason=condition, purchase_barriers=[condition])
    source["retailer_insights"] = [
        {
            "insight_id": "RI1",
            "category": "other",
            "title": "Store plan",
            "description": condition,
            "related_product_ids": ["P3"],
            "finding_type": "retailer_statement",
        }
    ]
    p = present(config, source)
    opportunity = p["products_and_orders"]["opportunity_highlights"][0]
    trigger = p["retailer"]["buying_triggers"][0]
    assert opportunity["description"] != trigger["description"]
    assert opportunity["supporting_finding"] == trigger["description"] == condition
    assert opportunity["related_section"] == "Retailer Insights"
    assert opportunity["next_action"] != condition


@pytest.mark.parametrize(
    "description, expected",
    [
        ("Unclear if the retailer will buy after expansion.", False),
        ("Retailer will not order until current stock is exhausted.", True),
        ("Retailer is not interested in the product.", False),
    ],
)
def test_ambiguous_interest_is_not_a_buying_trigger(description, expected):
    from backend.app.services.report_highlights import purchase_condition

    assert purchase_condition(description) is expected


def test_competitor_alerts_group_a_brand_but_do_not_cross_assign_product_prices(config, source):
    source["competitors"][0]["competitor_name"] = "Fixture Rival"
    other = deepcopy(source["competitors"][0])
    other.update(competitor_id="C2", own_product_id="P2", product_name="Maida", pack_size="1kg")
    other["commercial_details"]["reported_price"] = 42
    source["products"][1]["commercial_details"] = {
        "reported_price": 43,
        "price_type": "retailer_purchase_price",
        "currency": "INR",
        "pricing_unit": "pack",
    }
    source["competitors"].append(other)
    objection = deepcopy(source["competitive_objections"][0])
    objection.update(objection_id="CO2", product_id="P2", competitor_id="C2", resolution="unresolved")
    source["competitive_objections"].append(objection)
    p = present(config, source)
    rows = p["competitors"]["intelligence_alerts"]
    assert len(rows) == 1 and rows[0]["product_ids"] == ["P1", "P2"]
    assert rows[0]["tone"] == "red" and rows[0]["competitor_name"] == "Fixture Rival"
    figures = {(row["product_label"], row["reported_price"]) for row in rows[0]["figures"]}
    assert ("Rava 0.5kg", 30) in figures and ("Maida 1kg", 42) in figures
    assert ("Rava 0.5kg", 42) not in figures and ("Maida 1kg", 30) not in figures
    assert len(p["competitors"]["market_rows"]) == 2
    assert len(p["competitors"]["competitive_objections"]) == 2


def test_noncomparable_prices_are_displayed_as_separate_reported_figures(config, source):
    source["products"][0]["commercial_details"].update(reported_price=77, price_type="wholesale_price")
    source["competitors"][0]["commercial_details"].update(reported_price=61, price_type="consumer_price")
    row = present(config, source)["competitors"]["intelligence_alerts"][0]
    assert row["comparisons"] == []
    assert {figure["price_type"] for figure in row["figures"]} == {"wholesale_price", "consumer_price"}
    assert {figure["reported_price"] for figure in row["figures"]} == {77, 61}
    assert all("difference" not in figure for figure in row["figures"])


def test_competitor_mentions_are_not_automatically_alerts_and_uncertain_names_stay_uncertain(config, source):
    source["competitive_objections"] = []
    source["competitors"][0]["preference_reasons"] = []
    source["competitors"][0]["commercial_details"]["reported_price"] = None
    assert present(config, source)["competitors"]["intelligence_alerts"] == []
    assert len(present(config, source)["competitors"]["market_rows"]) == 1
    source["competitors"][0].update(identification_status="uncertain", competitor_name="Possibly a brand")
    source["competitors"][0]["preference_reasons"] = ["Strong reported consumer demand"]
    row = present(config, source)["competitors"]["intelligence_alerts"][0]
    assert row["competitor_name"] == "Unidentified competitor (uncertain)"
    assert "Possibly a brand" not in row["title"]


def test_unlinked_objections_remain_available_for_alerts_and_complete_details(config, source):
    source["competitors"] = []
    source["competitive_objections"][0]["competitor_id"] = None
    p = present(config, source)
    assert len(p["competitors"]["intelligence_alerts"]) == 1
    assert p["competitors"]["intelligence_alerts"][0]["objections"][0]["objection_id"] == "CO1"
    assert p["competitors"]["market_rows"][0]["competitive_objections"][0]["objection_id"] == "CO1"


def test_reported_margins_and_promotions_are_preserved_in_alerts(config, source):
    commercial = source["competitors"][0]["commercial_details"]
    commercial.update(
        reported_margin="Reported 14 percent margin", promotions="Introductory trial-pack benefit"
    )
    alert = present(config, source)["competitors"]["intelligence_alerts"][0]
    assert [(row["title"], row["value"]) for row in alert["commercial_observations"]] == [
        ("Reported margin", "Reported 14 percent margin"),
        ("Reported promotion", "Introductory trial-pack benefit"),
    ]


@pytest.mark.parametrize("nested", [False, True])
def test_new_sections_support_old_cached_presentations_and_alert_detail_navigation(
    report, monkeypatch, nested
):
    for field in ("opportunity_highlights",):
        report["presentation"]["products_and_orders"].pop(field)
    report["presentation"]["retailer"].pop("buying_triggers")
    report["presentation"]["retailer"].pop("voice_of_retailer")
    report["presentation"]["competitors"].pop("intelligence_alerts")
    original, calls = deepcopy(report), []

    def get(path, **kwargs):
        calls.append(path)
        return deepcopy(report)

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string(
        "from frontend.views.report import render_report\n"
        f"render_report('session', 'run', report_only={nested!r})"
    ).run()
    app.radio(key="report:run:tab").set_value("products").run()
    assert not app.exception
    markup = "\n".join(item.value for item in app.markdown)
    assert markup.index("Sales Opportunities Identified") < markup.index("Product &amp; order matrix")
    assert "Upselling &amp; cross-selling" not in markup
    app.button(key="report_more_button:report:run:opportunities").click().run()
    assert any(button.label == "Show less" for button in app.button)
    app.radio(key="report:run:tab").set_value("retailer").run()
    assert not app.exception
    markup = "\n".join(item.value for item in app.markdown)
    assert "What Will Make This Retailer Buy?" in markup and "Voice of the Retailer" in markup
    assert "What influences this retailer?" not in markup and "<h3>Retailer concerns" not in markup
    assert "Paraphrased" in markup and "AI-supported interpretation" in markup
    app.radio(key="report:run:tab").set_value("competition").run()
    assert not app.exception
    app.button(key="report:run:alert_detail:0").click().run()
    assert not app.exception
    assert bool(app.get("dialog")) is not nested
    assert any("Retailer objection" in item.value for item in app.markdown)
    assert any("Salesperson response" in item.value for item in app.markdown)
    assert calls == ["/sessions/session/runs/run/report"] and report == original


def test_exports_include_new_sections_and_all_original_details(report, monkeypatch):
    from backend.app.services import report_export
    from backend.app.services.reports import export_json, export_pdf

    paragraphs, headings, paragraph = [], [], report_export.Paragraph

    def capture(value, style):
        paragraphs.append(value)
        if style.name == "Heading3":
            headings.append(value)
        return paragraph(value, style)

    monkeypatch.setattr(report_export, "Paragraph", capture)
    original = deepcopy(report)
    assert export_pdf(report).startswith(b"%PDF")
    output = "\n".join(paragraphs)
    assert "Sales Opportunities Identified" in output and "What Will Make This Retailer Buy?" in output
    assert "Voice of the Retailer" in output and "Competitive Intelligence Alerts" in output
    assert "Upselling &amp; cross-selling" not in headings and "Primary purchase drivers" not in headings
    assert "Competitor purchase price is lower." in output and "Explained the cross-product gift." in output
    assert "opportunity_highlights" in export_json(report).decode()
    assert report == original

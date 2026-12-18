from copy import deepcopy

from streamlit.testing.v1 import AppTest

from backend.app.schemas.analytics import AnalyticsFilters
from backend.app.services import analytics as a
from backend.app.services import territory_analytics as t
from tests.unit.test_analytics import conversation, topics


def territory_fixture(business_analysis):
    raw = topics(business_analysis.model_dump(mode="json"))
    expanded = {key: [] for key in raw}
    conversations = []
    regions = [(f"Region {name}", 6) for name in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon")] + [
        ("Limited sample", 2),
        ("Unknown", 1),
        (" n/a ", 1),
        ("", 1),
    ]
    commitments = [6, 3, 5, 0, 4, 1, 1, 1, 1]
    for region_index, (territory, n) in enumerate(regions):
        for visit in range(n):
            committed = int(visit < commitments[region_index])
            conversations.append(
                conversation(
                    territory=territory,
                    committed=committed,
                    outcome="partial_commitment" if committed else "rejected",
                    commercial_assessable=1,
                    scheme_assessable=1,
                    objection_assessable=1,
                    competitor_assessable=1,
                )
            )
            for key, records in raw.items():
                for record in records:
                    row = deepcopy(record)
                    row.update(
                        territory=territory,
                        session_id=f"visit-{region_index}-{visit}",
                        run_id=f"run-{region_index}-{visit}",
                        coverage={
                            "products": "assessed",
                            "retailer_insights": "assessed",
                            "competitors": "assessed",
                            "competitive_objections": "assessed",
                        },
                    )
                    if key == "products":
                        product = row["item"]
                        if region_index == 0 and product["product_id"] == "P2":
                            product["outcome"] = "accepted" if visit < 3 else "rejected"
                        if region_index == 1 and product["product_id"] == "P1":
                            product["outcome"] = "accepted" if visit < 3 else "rejected"
                        if region_index in {2, 3}:
                            product["outcome"] = "accepted" if region_index == 2 else "rejected"
                        if product["outcome"] == "accepted":
                            product["purchase_barriers"] = []
                    if key == "retailer_insights":
                        if row["item"]["insight_id"] == "RI1":
                            row["item"]["category"] = "inventory"
                        else:
                            row["item"]["category"] = (
                                "promotional_influence" if region_index == 2 else "price_sensitivity"
                            )
                    expanded[key].append(row)
    # A sparse product remains grey, while fully observed non-acceptance is 0%.
    for row in expanded["products"][::4][:2]:
        sparse = deepcopy(row)
        sparse["item"].update(product_id="P5", product_name="Malt Mix", pack_size="500g")
        sparse["product_key"] = "Malt Mix|500g"
        expanded["products"].append(sparse)
    return conversations, expanded


def test_territory_kpis_identities_and_sample_gated_rankings(business_analysis):
    conversations, raw = territory_fixture(business_analysis)
    raw["products"] *= 2
    panels, metrics = t.panels(conversations, raw, conversations, raw)
    assert metrics["territories"].value == 6
    assert metrics["conversations"].value == 35
    assert metrics["commitment"].denominator == 35
    assert metrics["acceptance"].denominator == 142
    assert all(metric.delta == 0 for metric in metrics.values())
    assert panels["territory_context"][0]["unassigned_conversations"] == 3
    assert len(panels["territory_ranked"]) == 5
    assert panels["territory_ranked"][0]["key"] == "Region Alpha"
    assert all(row["identified"] and row["conversations"] >= 5 for row in panels["territory_ranked"])
    assert not any(row["key"] in {"", "Limited sample"} for row in panels["territory_ranked"])
    assert next(row for row in panels["territory_performance"] if row["key"] == "")["conversations"] == 3
    variants = [conversation(territory="North"), conversation(territory="north")]
    variant_panels, variant_metrics = t.panels(variants, {})
    assert variant_metrics["territories"].value == 2
    assert variant_panels["territory_context"][0]["text_variants"] == 1


def test_territory_matrix_distinguishes_zero_missing_and_thin_samples(business_analysis):
    conversations, raw = territory_fixture(business_analysis)
    panels, _ = t.panels(conversations, raw)
    cells = panels["territory_acceptance_matrix"]
    observed = next(
        row for row in cells if row["territory"] == "Region Delta" and row["product_key"] == "Rava"
    )
    assert observed["acceptance"] == 0 and observed["discussions"] == 6
    sparse = next(
        row for row in cells if row["territory"] == "Region Alpha" and row["product_key"] == "Malt Mix|500g"
    )
    assert sparse["acceptance"] is None and sparse["discussions"] == 2
    missing = next(
        row for row in cells if row["territory"] == "Region Beta" and row["product_key"] == "Malt Mix|500g"
    )
    assert missing["acceptance"] is None and missing["discussions"] == 0
    for row in conversations:
        if row["territory"] == "Region Beta":
            row["rubric"] = "different assessment"
    assert all(row["score"] is None for row in t.panels(conversations, raw)[0]["territory_performance"])


def test_territory_concern_union_and_conservative_recommendations(business_analysis):
    conversations, raw = territory_fixture(business_analysis)
    raw["retailer_insights"] *= 2
    panels, _ = t.panels(conversations, raw)
    inventory = next(
        row
        for row in panels["regional_concerns"]
        if row["territory"] == "Region Alpha" and row["key"] == "inventory"
    )
    assert inventory["count"] == 6 and inventory["sample"] == 6 and inventory["prevalence"] == 100
    assert inventory["insight_conversations"] == 6 and inventory["barrier_conversations"] == 6
    assert all(row["count"] <= row["sample"] for row in panels["regional_concerns"])
    assert len(panels["territory_actions"]) <= 3
    assert len({row["category"] for row in panels["territory_actions"]}) == len(panels["territory_actions"])
    assert all(row["territory"] not in {"", "Limited sample"} for row in panels["territory_recommendations"])
    # Promotional interest must never be presented as proven influence.
    raw["retailer_insights"] = [
        row for row in raw["retailer_insights"] if row["item"]["category"] == "promotional_influence"
    ]
    panels, _ = t.panels(conversations, raw)
    promotions = [row for row in panels["territory_recommendations"] if row["mode"] == "concerns"]
    assert promotions and "does not prove purchase influence" in promotions[0]["recommendation"]
    # Unknown source coverage is excluded from the combined comparison.
    for row in raw["products"] + raw["retailer_insights"]:
        if row["territory"] == "Region Alpha":
            row["coverage"]["retailer_insights"] = "not_assessable"
    for row in conversations:
        if row["territory"] == "Region Alpha":
            row["commercial_assessable"] = 0
    panels, _ = t.panels(conversations, raw)
    assert not any(row["territory"] == "Region Alpha" for row in panels["regional_concerns"])


def test_territory_insights_choose_distinct_issues_and_strongest_support(business_analysis):
    conversations, raw = territory_fixture(business_analysis)
    for row in raw["products"]:
        item = row["item"]
        item["outcome"] = "accepted" if item["product_id"] in {"P1", "P3"} else "rejected"
        visit = int(row["session_id"].rsplit("-", 1)[1])
        item["purchase_barriers"] = []
        if item["outcome"] == "rejected":
            if row["territory"] == "Region Delta" or visit < 5:
                item["purchase_barriers"].append("Existing stock")
            if row["territory"] == "Region Beta":
                item["purchase_barriers"].append("Competitor lower price")
    for row in raw["retailer_insights"]:
        visit = int(row["session_id"].rsplit("-", 1)[1])
        row["item"]["category"] = (
            "customer_demand"
            if row["territory"] == "Region Gamma" and row["item"]["insight_id"] == "RI2" and visit < 5
            else "inventory"
        )
    panels, _ = t.panels(conversations, raw)
    actions = panels["territory_actions"]
    assert [(row["category"], row["territory"]) for row in actions] == [
        ("pricing", "Region Beta"), ("inventory", "Region Delta"), ("demand", "Region Gamma")
    ]
    assert actions[1]["signal_rate"] == 100
    assert len({row["recommendation"] for row in actions}) == 3
    # The runner-up recurring topic is still available even when inventory is more frequent.
    demand = next(row for row in actions if row["category"] == "demand")
    assert "5 of 6" in demand["description"]
    assert len([row for row in panels["territory_recommendations"] if row["category"] == "inventory"]) > 3
    assert t.panels(list(reversed(conversations)), {key: list(reversed(rows)) for key, rows in raw.items()})[0]["territory_actions"] == actions

    # A single supported issue produces one card rather than repeated regional versions.
    for row in raw["products"]:
        row["item"]["purchase_barriers"] = [
            barrier for barrier in row["item"]["purchase_barriers"] if barrier == "Existing stock"
        ]
    for row in raw["retailer_insights"]:
        row["item"]["category"] = "inventory"
    panels, _ = t.panels(conversations, raw)
    assert [row["category"] for row in panels["territory_actions"]] == ["inventory"]


def test_no_regional_comparison_from_unknown_or_insufficient_data(business_analysis):
    conversations, raw = territory_fixture(business_analysis)
    for row in conversations:
        row["territory"] = "Unknown"
    for records in raw.values():
        for row in records:
            row["territory"] = "Unknown"
    panels, metrics = t.panels(conversations, raw)
    assert metrics["territories"].value == 0
    assert metrics["conversations"].value == 35
    assert panels["territory_ranked"] == [] and panels["territory_actions"] == []
    assert panels["territory_context"][0]["unassigned_conversations"] == 35
    panels, metrics = t.panels([conversation(territory="One", known=0, committed=0)], {})
    assert panels["territory_ranked"] == []
    assert metrics["commitment"].value is None and metrics["acceptance"].value is None
    assert all(metric.delta is None for metric in metrics.values())


def test_unknown_product_outcomes_do_not_appear_as_zero_acceptance(business_analysis):
    conversations, raw = territory_fixture(business_analysis)
    unknown = deepcopy(raw)
    for row in unknown["products"]:
        row["item"]["outcome"] = "unknown"
    panels, metrics = t.panels(conversations, unknown)
    assert metrics["acceptance"].value is None
    assert metrics["acceptance"].denominator == 142
    assert all(row["acceptance"] is None for row in panels["territory_acceptance_matrix"])
    assert all(row["acceptance"] is None for row in panels["territory_performance"])
    assert not any(row["mode"] == "products" for row in panels["territory_actions"])
    _, comparison = t.panels(conversations, raw, conversations, unknown)
    assert comparison["acceptance"].previous is None and comparison["acceptance"].delta is None


def test_territory_main_and_all_profile_views(business_analysis, monkeypatch):
    from frontend.components import analytics as ui
    from frontend.services import api

    conversations, raw = territory_fixture(business_analysis)
    calls = []

    def get(path, params=None, **kwargs):
        if path == "/platform/settings":
            return {"demo_mode": False, "analytics_data_source": "Live data"}
        calls.append((path, params))
        if path.endswith("/version"):
            return {"version": "TEST MODE TERRITORIES"}
        if path.endswith("/filters"):
            return {"salesperson": [], "territory": [], "product": []}
        if path == "/analytics/sessions":
            return dict(rows=[], total=0, page=1, page_size=25)
        if path.startswith("/analytics/details/"):
            return []

        def included(row):
            return (not params.get("territory") or row["territory"] == params["territory"]) and (
                not params.get("territory_missing") or not t.identity(row["territory"])
            )

        visits = [r for r in conversations if included(r)]
        scoped = {key: [r for r in rows if included(r)] for key, rows in raw.items()}
        if params.get("product"):
            scoped["products"] = [r for r in scoped["products"] if r["product_key"] == params["product"]]
        return a.build(
            path.rsplit("/", 1)[-1],
            AnalyticsFilters(start=params["start"], end=params["end"]),
            visits,
            scoped,
        ).model_dump(mode="json")

    monkeypatch.setattr(api, "get", get)
    ui.cached.clear()

    app = AppTest.from_string(
        'import streamlit as st\nst.session_state.setdefault("analytics:section","Territories")\nfrom frontend.views.analytics_dashboard import render\nrender()'
    ).run(timeout=30)
    assert not app.exception
    assert not app.dataframe and not app.number_input and not app.text_input and not app.expander
    assert not any("/details/" in path for path, _ in calls)
    assert len(app.multiselect(key="territory:concern_selection").value) == 3
    app.button(key="territory_cell_0_0").click().run(timeout=30)
    assert not app.exception and len(app.get("dialog")) == 1
    assert any(
        path == "/analytics/territories"
        and params.get("territory") == "Region Alpha"
        and params.get("product") == "Maida"
        for path, params in calls
    )
    app = AppTest.from_string(
        'from frontend.components.territories import details\ndetails({"start":"2026-12-01","end":"2026-12-07"},"TEST MODE PROFILE",territory="Region Alpha")'
    ).run(timeout=30)
    for view in (
        "Product outcomes",
        "Salesperson performance",
        "Regional retailer concerns",
        "Purchase barriers",
        "Scheme effectiveness",
        "Competitor presence",
        "Commercial opportunities",
        "Recommendations",
        "Supporting conversations",
    ):
        next(s for s in app.selectbox if s.label == "Explore").select(view).run(timeout=30)
        assert not app.exception
    app = AppTest.from_string(
        'from frontend.components.territories import details\ndetails({"start":"2026-12-01","end":"2026-12-07"},"TEST MODE UNASSIGNED",territory="")'
    ).run(timeout=30)
    assert not app.exception
    assert any(
        path == "/analytics/territories"
        and params.get("territory_missing") is True
        and params.get("territory") == ""
        for path, params in calls
    )
    ui.cached.clear()


def test_territory_competitor_matrix_filters_and_scopes_evidence(business_analysis, monkeypatch):
    from frontend.components import analytics as ui

    conversations, raw = territory_fixture(business_analysis)
    for row in raw["competitors"]:
        territory = t.identity(row["territory"])
        row["item"]["competitor_name"] = {
            "Region Alpha": "Alpha Rival",
            "Region Beta": "Beta Rival",
            "": "Unassigned Rival",
        }.get(territory, "Regional Rival")
    calls = []

    def cached(path, params, revision, organization):
        calls.append((path, dict(params)))
        if path == "/analytics/sessions":
            return dict(rows=[], total=0, page=1, page_size=25)
        if path.startswith("/analytics/details/"):
            return []

        def included(row):
            return (not params.get("territory") or t.identity(row["territory"]) == params["territory"]) and (
                not params.get("territory_missing") or not t.identity(row["territory"])
            )

        visits = [row for row in conversations if included(row)]
        scoped = {key: [row for row in rows if included(row)] for key, rows in raw.items()}
        return a.build(
            path.rsplit("/", 1)[-1], AnalyticsFilters(**params), visits, scoped
        ).model_dump(mode="json")

    monkeypatch.setattr(ui, "cached", cached)
    params = {"start": "2026-12-01", "end": "2026-12-07", "salesperson": "Rep One"}
    def app_for(query):
        app = AppTest.from_string(
            "import streamlit as st\n"
            "from frontend.components.territories import render\n"
            "render(st.session_state['data'], st.session_state['params'], 'TEST TERRITORY COMPETITORS')"
        )
        app.session_state["data"] = cached("/analytics/territories", query, "TEST TERRITORY COMPETITORS", "")
        app.session_state["params"] = query
        return app.run(timeout=30)

    def matrix_header(app):
        return next(item.value for item in app.markdown if 'class="bm-competitor-matrix-head"' in item.value)

    app = app_for(params)
    assert not app.exception
    assert any("Competitor Presence by Territory" in item.value for item in app.markdown)
    assert not any("Territory Insights & Actions" in item.value for item in app.markdown)
    assert "Alpha Rival" in matrix_header(app) and "Beta Rival" in matrix_header(app)

    app.selectbox(key="territory:competitor_selection").select("Region Beta").run(timeout=30)
    assert not app.exception
    assert "Beta Rival" in matrix_header(app) and "Alpha Rival" not in matrix_header(app)
    query = {**params, "territory": "Region Beta", "territory_missing": False}
    assert calls[-1] == ("/analytics/competitors", query)

    app.button(key="competitor_cell_0_0").click().run(timeout=30)
    assert not app.exception and len(app.get("dialog")) == 1
    assert any(
        path == "/analytics/competitors" and args.get("competitor") == "beta rival"
        and args.get("territory") == "Region Beta" and args.get("salesperson") == "Rep One"
        and args.get("product")
        for path, args in calls
    )
    assert any(
        path == "/analytics/details/competitors" and args.get("territory") == "Region Beta"
        for path, args in calls
    )

    app = app_for(params)
    app.selectbox(key="territory:competitor_selection").select("").run(timeout=30)
    assert not app.exception
    assert "Unassigned Rival" in matrix_header(app) and "Alpha Rival" not in matrix_header(app)
    assert calls[-1] == ("/analytics/competitors", {**params, "territory": "", "territory_missing": True})
    app.selectbox(key="territory:competitor_selection").select(None).run(timeout=30)
    assert not app.exception and "Alpha Rival" in matrix_header(app)
    assert calls[-1] == ("/analytics/competitors", params)

    app.button(key="territory_view_competitors").click().run(timeout=30)
    assert not app.exception and len(app.get("dialog")) == 1
    assert any(select.value == "Full competitive matrix" for select in app.selectbox)

    app = app_for({**params, "territory": "Region Alpha"})
    assert not app.exception
    assert "Alpha Rival" in matrix_header(app) and "Beta Rival" not in matrix_header(app)
    assert "Region Beta" not in app.selectbox(key="territory:competitor_selection").options

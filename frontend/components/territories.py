"""Regional performance summaries and touch-friendly territory drill-downs."""

from html import escape

import plotly.graph_objects as go
import streamlit as st

from backend.app.repositories.common import organization_id
from frontend.components import analytics as ui
from frontend.components import competitors
from frontend.components.overview import heading, icon, plot


def number(value, suffix="%"):
    return "N/A" if value is None else f"{value:,.1f}".removesuffix(".0") + suffix


def reset_pages():
    for key in list(st.session_state):
        if key.startswith("territory:record_page:"):
            del st.session_state[key]


def open_detail(territory=None, product="", mode="summary"):
    reset_pages()
    st.session_state["territory:detail"] = dict(territory=territory, product=product, mode=mode)


def kpis(metrics):
    cards = []
    for key, symbol in (
        ("territories", "people"),
        ("conversations", "mic"),
        ("commitment", "cart"),
        ("acceptance", "box"),
    ):
        m = metrics[key]
        delta, previous = m.get("delta"), m.get("previous")
        hint, color = "No comparable previous period", "neutral"
        if delta is not None:
            hint = (
                f"{delta:+.1f} percentage points"
                if m["unit"] == "%"
                else f"{100 * delta / previous:+.0f}% vs previous period"
                if previous
                else "Previous period: 0"
            )
            color = "up" if delta > 0 else "down" if delta < 0 else "neutral"
        if m.get("denominator") is not None:
            hint = (
                f"{m['denominator']:g} "
                + ("known conversation outcomes" if key == "commitment" else "discussed product records")
                + (f" · {delta:+.1f}\u00a0pp" if delta is not None else "")
            )
        tooltip = (
            "Includes analyzed conversations with unassigned territories."
            if key != "territories"
            else "Identified recorded territory labels only; Unassigned is excluded. No locations are inferred."
        )
        if key == "acceptance":
            tooltip = "Accepted / all discussed product records, including unknown outcomes. N/A when no product outcome is available."
        cards.append(
            f'<article class="bm-exec-kpi" title="{escape(tooltip)}">{icon(symbol)}<div><small>{escape(m["label"])}</small><strong>{number(m["value"], m["unit"])}</strong><p class="{color}">{escape(hint)}</p></div></article>'
        )
    st.markdown('<div class="bm-exec-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


def performance(data):
    rows = data["territory_ranked"][:5]
    minimum = data["territory_context"][0]["minimum_sample"]
    if not rows:
        st.info(
            f"At least two identified territories with {minimum} conversations and known outcomes each are needed for a ranked comparison."
        )
        return
    with st.container(key="territory_performance_table"):
        st.markdown(
            '<div class="bm-territory-table-head"><span>Territory</span><span>Conversations</span><span>Commitment</span><span>Acceptance</span><span>Effectiveness</span></div>',
            unsafe_allow_html=True,
        )
        for index, row in enumerate(rows):
            with st.container(key=f"territory_row_{index}"):
                name, count, commitment, acceptance, effectiveness = st.columns(
                    [1.6, 0.9, 1.1, 1.3, 1.1], gap="small", vertical_alignment="center"
                )
                name.button(
                    f"{index + 1}. {row['name']}",
                    key=f"territory_name_{index}",
                    type="tertiary",
                    help=row["name"],
                    on_click=open_detail,
                    args=(row["key"],),
                )
                count.markdown(
                    f'<div class="bm-territory-number">{row["conversations"]}</div>', unsafe_allow_html=True
                )
                commitment.markdown(
                    f'<div class="bm-territory-number" title="{row["commitment_sample"]:g} known conversation outcomes">{number(row["commitment"])}</div>',
                    unsafe_allow_html=True,
                )
                value = row["acceptance"] if row["product_known"] >= minimum else None
                acceptance.markdown(
                    f'<div class="bm-territory-rate" title="{row["product_sample"]:g} discussed product records; {row["product_known"]} known outcomes, at least {minimum} needed"><b>{number(value)}</b><span><i style="width:{value or 0}%"></i></span></div>',
                    unsafe_allow_html=True,
                )
                score = row["score"] if row["score_sample"] >= minimum else None
                effectiveness.markdown(
                    f'<div class="bm-territory-number" title="{row["score_sample"]:g} scored conversations; comparable rubric required">{number(score)}</div>',
                    unsafe_allow_html=True,
                )
    st.caption(
        f"Ranked by commitment rate. Each displayed rate requires at least {minimum} usable observations."
    )
    if data["territory_context"][0]["mixed_rubrics"]:
        st.caption(
            "Effectiveness is unavailable across different assessment rubrics. Select one rubric in Filters to compare scores."
        )


def acceptance_matrix(data):
    rows = data["territory_acceptance_matrix"]
    context = data["territory_context"][0]
    columns = sorted(
        [
            r
            for r in data["territory_performance"]
            if r["key"] and r["conversations"] >= context["minimum_sample"]
        ],
        key=lambda r: (-r["conversations"], r["name"]),
    )[:5]
    if len(columns) < 2:
        st.info(
            "At least two identified territories with sufficient conversations are needed to compare product acceptance."
        )
        return
    product_scores = {}
    for row in rows:
        product_scores.setdefault((row["product_key"], row["product"]), 0)
        if row["territory"] in {r["key"] for r in columns}:
            product_scores[row["product_key"], row["product"]] += row["discussions"]
    products = sorted(product_scores, key=lambda key: (-product_scores[key], key[1]))[:5]
    lookup = {(r["territory"], r["product_key"]): r for r in rows}
    if not any(lookup[t["key"], p]["acceptance"] is not None for t in columns for p, _name in products):
        st.info(
            f"No product–territory pairs have the {context['minimum_sample']} discussion records needed for an acceptance comparison."
        )
        return
    css = [
        f".st-key-territory_matrix_grid{{--bm-territory-cols:minmax(130px,1.7fr) repeat({len(columns)},minmax(64px,1fr));--bm-territory-minwidth:{130 + 69 * len(columns)}px}}"
    ]
    for i, (product, _name) in enumerate(products):
        for j, territory in enumerate(columns):
            value = lookup[territory["key"], product]["acceptance"]
            color = (
                "#EDF0F5"
                if value is None
                else "#AED6B7"
                if value >= 80
                else "#D8E7B9"
                if value >= 60
                else "#FFE3AE"
                if value >= 35
                else "#EDB3BA"
            )
            css.append(f".st-key-territory_cell_{i}_{j} button{{background:{color}!important}}")
    st.markdown("<style>" + "".join(css) + "</style>", unsafe_allow_html=True)
    with st.container(key="territory_matrix_grid"):
        labels = "<span>Product / pack</span>" + "".join(
            f'<span title="{escape(r["name"])}">{escape(r["name"])}</span>' for r in columns
        )
        st.markdown('<div class="bm-territory-matrix-head">' + labels + "</div>", unsafe_allow_html=True)
        for i, (product, title) in enumerate(products):
            with st.container(key=f"territory_matrix_row_{i}"):
                cells = st.columns([1.7] + [1] * len(columns), gap="small", vertical_alignment="center")
                cells[0].markdown(
                    f'<div class="bm-territory-product" title="{escape(title)}">{escape(title)}</div>',
                    unsafe_allow_html=True,
                )
                for j, territory in enumerate(columns):
                    cell = lookup[territory["key"], product]
                    cells[j + 1].button(
                        number(cell["acceptance"]),
                        key=f"territory_cell_{i}_{j}",
                        width="stretch",
                        help=f"{territory['name']} · {title} · {cell['discussions']} discussed product records: {cell['accepted']} accepted, {cell['rejected']} rejected, {cell['deferred']} deferred, {cell['unknown']} unknown outcomes. N/A: missing or insufficient known outcomes. Open analysis.",
                        on_click=open_detail,
                        args=(territory["key"], product, "products"),
                    )
    st.markdown(
        '<div class="bm-territory-legend"><span><i style="background:#EDB3BA"></i>Lower</span><span><i style="background:#FFE3AE"></i>Moderate</span><span><i style="background:#AED6B7"></i>Higher acceptance</span><span><i style="background:#EDF0F5"></i>N/A</span></div>',
        unsafe_allow_html=True,
    )
    st.caption(
        f"At least {context['minimum_sample']} known product outcomes per cell. "
        + ("Scroll horizontally for more territories. " if len(columns) > 3 else "")
        + "Tap a cell for analysis."
    )


def concerns(data):
    minimum = data["territory_context"][0]["minimum_sample"]
    choices = sorted(
        [
            r
            for r in data["territory_performance"]
            if r["key"] and r["concern_sample"] >= minimum and r["conversations"] >= minimum
        ],
        key=lambda r: (-r["conversations"], r["name"]),
    )
    if len(choices) < 2:
        st.info(
            "At least two identified territories with sufficient assessable retailer and product information are needed for a regional concern comparison."
        )
        return
    options = {r["key"]: r["name"] for r in choices}
    key = "territory:concern_selection"
    defaults = list(options)[:3]
    if key in st.session_state:
        valid = [v for v in st.session_state[key] if v in options][:4]
        if valid != st.session_state[key]:
            del st.session_state[key]
            defaults = valid
    chosen = st.multiselect(
        "Compare territories",
        list(options),
        default=defaults,
        format_func=options.get,
        max_selections=4,
        key=key,
        label_visibility="collapsed",
    )
    if len(chosen) < 2:
        st.caption("Choose two to four territories to compare.")
        return
    rows = [r for r in data["regional_concerns"] if r["territory"] in chosen]
    totals = {}
    for row in rows:
        totals[row["key"], row["name"]] = totals.get((row["key"], row["name"]), 0) + row["count"]
    categories = sorted(totals, key=lambda k: (-totals[k], k[1]))[:5][::-1]
    if not categories:
        st.info("No commercial concerns were recorded in the assessable conversations for these territories.")
        return
    lookup = {(r["territory"], r["key"]): r for r in rows}
    samples = {r["key"]: r["concern_sample"] for r in choices}
    palette = ["#347BD7", "#D3984B", "#8B76B9", "#3B9299"]
    fig = go.Figure()
    for index, territory in enumerate(chosen):
        values = [
            lookup.get(
                (territory, category),
                {
                    "count": 0,
                    "sample": samples[territory],
                    "prevalence": 0,
                    "insight_conversations": 0,
                    "barrier_conversations": 0,
                },
            )
            for category, _name in categories
        ]
        fig.add_trace(
            go.Bar(
                y=[name for _category, name in categories],
                x=[r["prevalence"] for r in values],
                name=territory,
                orientation="h",
                marker_color=palette[index],
                customdata=[
                    [r["count"], r["sample"], r["insight_conversations"], r["barrier_conversations"]]
                    for r in values
                ],
                hovertemplate="%{y}<br>%{x:.1f}% prevalence · %{customdata[0]} / %{customdata[1]} assessable conversations<br>%{customdata[2]} with retailer findings; %{customdata[3]} with purchase barriers (may overlap)<extra>%{fullData.name}</extra>",
            )
        )
    fig.update_layout(barmode="group", bargap=0.3)
    fig.update_xaxes(
        title="Conversation prevalence (%)",
        range=[0, 105],
        tickvals=[0, 25, 50, 75, 100],
        ticksuffix="%",
        gridcolor="#E5EBF4",
    )
    plot(fig, "territory_concerns_plot")
    st.markdown(
        '<div class="bm-territory-legend">'
        + "".join(
            f'<span><i style="background:{palette[i]}"></i>{escape(name)}</span>'
            for i, name in enumerate(chosen)
        )
        + "</div>",
        unsafe_allow_html=True,
    )
    st.caption(
        "Both retailer findings and product discussions must be assessable. Each conversation counts once per concern; original sources remain in the profile."
    )


def action_cards(rows):
    if not rows:
        st.info(
            "No regional recommendations meet the evidence threshold for identified territories in this period."
        )
    for index, row in enumerate(rows):
        ui.insight_card(
            f'<div class="bm-territory-insight"><span class="bm-territory-action">{escape(row["action"])}</span><strong>{escape(row["title"])}</strong><p>{escape(row["description"])}</p><p>{escape(row["recommendation"])}</p></div>',
            key=f"territory_action_{index}",
            title=row["title"],
            on_click=open_detail,
            args=(row["territory"], "", row["mode"]),
        )


def load(section, query, revision):
    return ui.cached("/analytics/" + section, query, revision, str(organization_id()))


def open_competitor_detail(competitor="", product="", mode="matrix", *, params):
    competitors.reset_record_pages()
    st.session_state["territory:competitor_detail"] = dict(
        params=params, competitor=competitor, product=product, mode=mode
    )


def competitor_matrix(data, params, revision):
    options = {row["key"]: row["name"] for row in data["territory_performance"]}
    key = "territory:competitor_selection"
    if st.session_state.get(key) not in [None, *options]:
        st.session_state.pop(key, None)
    with st.container(key="territory_competitor_header"):
        title_column, filter_column = st.columns([3, 1.3], gap="small", vertical_alignment="top")
        with title_column:
            heading(
                "Competitor Presence by Territory",
                "Own products and competitor mentions by territory",
                "trophy",
            )
        territory = filter_column.selectbox(
            "Territory",
            [None, *options],
            format_func=lambda value: options.get(value, "All territories"),
            key=key,
            label_visibility="collapsed",
            disabled=not options,
        )
    if not options:
        st.info("No territory conversations are available for this selection.")
        return
    query = {**params}
    if territory is not None:
        query.update(territory=territory, territory_missing=territory == "")
    data = load("competitors", query, revision)

    def selected(competitor="", product="", mode="matrix"):
        open_competitor_detail(competitor, product, mode, params=query)

    competitors.matrix(data["datasets"]["competitive_matrix"], on_select=selected)
    st.button(
        "View full territory competitor matrix →",
        key="territory_view_competitors",
        type="tertiary",
        on_click=selected,
    )


@st.dialog("Territory intelligence", width="large")
def details(params, revision, territory=None, product="", mode="summary"):
    base = load("territories", params, revision)
    directory = base["datasets"]["territory_performance"]
    options = {r["key"]: r["name"] for r in directory}
    query = {**params}
    if territory is None:
        st.dataframe(
            [
                {
                    "Territory": r["name"],
                    "Conversations": r["conversations"],
                    "Commitment %": r["commitment"],
                    "Known outcomes": r["commitment_sample"],
                    "Acceptance %": r["acceptance"],
                    "Product records": r["product_sample"],
                    "Effectiveness %": r["score"],
                    "Scored conversations": r["score_sample"],
                }
                for r in directory
            ],
            hide_index=True,
            width="stretch",
        )
        territory = st.selectbox(
            "Territory",
            [None] + list(options),
            format_func=lambda v: options.get(v, "All territories in current filters"),
            on_change=reset_pages,
        )
    if territory is not None:
        query["territory"] = territory
        query["territory_missing"] = territory == ""
        st.subheader(options.get(territory, territory or "Unassigned"))
    if product:
        query["product"] = product
        label = next(
            (
                r["product"]
                for r in base["datasets"]["territory_acceptance_matrix"]
                if r["product_key"] == product
            ),
            "Selected product / pack",
        )
        st.write("**Product / pack:** " + label)
    data = load("territories", query, revision)
    d = data["datasets"]
    kpis(data["metrics"])
    st.caption(
        "Conversation-derived outcomes and recommendations; purchase commitments are not verified transactions. Rankings are withheld for insufficient samples."
    )
    if territory == "":
        st.caption(
            "These visits have no identified territory. Recorded placeholders are kept together; locations are not inferred."
        )
    views = [
        "Performance summary",
        "Product outcomes",
        "Salesperson performance",
        "Regional retailer concerns",
        "Purchase barriers",
        "Scheme effectiveness",
        "Competitor presence",
        "Commercial opportunities",
        "Recommendations",
        "Supporting conversations",
    ]
    default = {"products": 1, "concerns": 3, "barriers": 4, "recommendations": 8}.get(mode, 0)
    view = st.selectbox("Explore", views, index=default)
    topic = "conversations"
    if view == "Performance summary":
        st.dataframe(
            [
                {
                    "Territory": r["name"],
                    "Analyzed conversations": r["conversations"],
                    "Commitment %": r["commitment"],
                    "Known outcomes": r["commitment_sample"],
                    "Acceptance %": r["acceptance"],
                    "Product records": r["product_sample"],
                    "Sales effectiveness %": r["score"],
                    "Scored conversations": r["score_sample"],
                }
                for r in d["territory_performance"]
            ],
            hide_index=True,
            width="stretch",
        )
        if d["territory_context"][0]["mixed_rubrics"]:
            st.caption("Sales effectiveness cannot be combined across different assessment rubrics.")
    elif view in {"Product outcomes", "Purchase barriers"}:
        products = load("products", query, revision)["datasets"]
        if view == "Product outcomes":
            st.dataframe(
                [
                    {
                        "Product / pack": r["name"],
                        "Discussed records": r["discussed"],
                        "Accepted": r["accepted"],
                        "Rejected": r["rejected"],
                        "Deferred": r["deferred"],
                        "Acceptance %": r["acceptance"] if r["discussed"] > r["unknown"] else None,
                        "Unknown outcomes": r["unknown"],
                        "Primary driver": r["primary_driver"],
                    }
                    for r in products["products"]
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.dataframe(
                [
                    {
                        "Product / pack": r["product"],
                        "Barrier": r["name"],
                        "Non-acceptance records": r["count"],
                    }
                    for r in products["product_barriers"]
                ],
                hide_index=True,
                width="stretch",
            )
        topic = "products"
    elif view == "Salesperson performance":
        people = load("salespersons", query, revision)["datasets"]
        st.dataframe(
            [
                {
                    "Salesperson": r["name"],
                    "Conversations": r["conversations"],
                    "Effectiveness %": r["score"] if not d["territory_context"][0]["mixed_rubrics"] else None,
                    "Scored conversations": r["scored"],
                    "Commitment %": r["commitment"],
                    "Acceptance %": r["acceptance"],
                }
                for r in people["salespersons"]
            ],
            hide_index=True,
            width="stretch",
        )
        topic = "evaluations"
    elif view == "Regional retailer concerns":
        st.dataframe(
            [
                {
                    "Territory": r["territory_name"],
                    "Concern": r["name"],
                    "Conversations": r["count"],
                    "Assessable conversations": r["sample"],
                    "Prevalence %": r["prevalence"],
                    "Retailer findings": r["insight_conversations"],
                    "Purchase barriers": r["barrier_conversations"],
                }
                for r in d["regional_concerns"]
            ],
            hide_index=True,
            width="stretch",
        )
        st.caption(
            "Combined prevalence uses conversations assessable for both sources. Partially assessable original findings remain available below; product barriers are in their own view."
        )
        topic = "retailer_insights"
    elif view == "Scheme effectiveness":
        schemes = load("schemes", query, revision)["datasets"]
        st.dataframe(
            [
                {
                    "Scheme": r["name"],
                    "Discussion records": r["discussions"],
                    "Communication accuracy %": r["accuracy"],
                    "Assessed records": r["assessed"],
                    "Influence %": r["influence"],
                    "Influence sample": r["influence_sample"],
                    "Conversions": r["conversions"],
                    "Upsells": r["upsells"],
                }
                for r in schemes["schemes"]
            ],
            hide_index=True,
            width="stretch",
        )
        topic = "schemes"
    elif view == "Competitor presence":
        competitors = load("competitors", query, revision)["datasets"]
        st.dataframe(
            [
                {
                    "Competitor": r["name"],
                    "Conversations": r["conversations"],
                    "Mention prevalence %": r["prevalence"],
                    "Assessable conversations": r["sample"],
                }
                for r in competitors["competitor_radar"]
            ],
            hide_index=True,
            width="stretch",
        )
        st.caption("Conversation presence is not market share.")
        topic = "competitors"
    elif view == "Commercial opportunities":
        opportunities = load("opportunities", query, revision)["datasets"]
        st.dataframe(
            [
                {"Opportunity type": r["name"], "Records": r["count"]}
                for r in opportunities["opportunity_types"]
            ],
            hide_index=True,
            width="stretch",
        )
        st.caption(
            "Observed opportunities and recommendations are labelled separately in their original records."
        )
        topic = "sales_opportunities"
    elif view == "Recommendations":
        for row in d["territory_recommendations"]:
            st.write(f"**{row['action']} · {row['title']}**")
            st.write(row["description"])
            st.write(row["recommendation"])
        if not d["territory_recommendations"]:
            st.info("No recommendations meet the evidence threshold in this selection.")
    page = st.number_input(
        "Supporting record page", min_value=1, step=1, key="territory:record_page:" + topic
    )
    path = "/analytics/sessions" if topic == "conversations" else "/analytics/details/" + topic
    payload = ui.cached(path, {**query, "page": page}, revision, str(organization_id()))
    rows = payload["rows"] if topic == "conversations" else payload
    if not rows:
        st.caption("No matching stored records on this page.")
    fields = (
        "title",
        "description",
        "product_name",
        "brand",
        "pack_size",
        "outcome",
        "purchase_driver",
        "purchase_barriers",
        "reason",
        "order_details",
        "competitor_name",
        "identification_status",
        "preference_reasons",
        "scheme_name",
        "communicated_terms",
        "accuracy",
        "purchase_influence",
        "retailer_response",
        "type",
        "status",
        "applicability",
        "score",
    )
    for index, row in enumerate(rows):
        item = row.get("item", {})
        source = item.get("finding_type") or item.get("information_source")
        source = {
            "inference": "AI-supported inference",
            "retailer_statement": "Retailer statement",
            "observed": "Observed opportunity",
            "recommendation": "Recommendation",
        }.get(source, (source or "").replace("_", " ").capitalize())
        with st.expander(
            f"{row['day']} · {row['store']} · {source or row.get('salesperson') or 'Conversation'}"
        ):
            if source:
                st.caption(source)
            if topic == "conversations":
                st.write("**Conversation outcome:** " + (row.get("outcome") or "unknown").replace("_", " "))
            for field in fields:
                if item.get(field) is not None and item[field] != []:
                    st.write(f"**{field.replace('_', ' ').title()}**")
                    st.write(item[field])
            if st.button("Open stored conversation report", key=f"territory_report_{index}"):
                st.session_state["territory:report"] = (row["session_id"], row["run_id"])
                st.rerun(scope="app")


def render(data, params, revision):
    kpis(data["metrics"])
    d = data["datasets"]
    context = d["territory_context"][0]
    if context["unassigned_conversations"]:
        st.caption(
            f"Territory missing: {context['unassigned_conversations']} of {data['coverage']['conversations']} conversations. See Unassigned in territory profiles."
        )
    if context["text_variants"]:
        st.caption(
            "Some territory labels differ only in case or spacing. They remain separate until corrected at source."
        )
    for kinds in (("performance", "matrix"), ("concerns", "competitors")):
        for column, kind in zip(st.columns(2, gap="medium"), kinds, strict=True):
            with column, st.container(border=True, key="territory_card_" + kind):
                if kind == "performance":
                    heading(
                        "Territory Performance Comparison",
                        "Commitment, product acceptance and sales effectiveness",
                        "bars",
                    )
                    performance(d)
                    st.button(
                        "View detailed territory performance →",
                        key="territory_view_performance",
                        type="tertiary",
                        on_click=open_detail,
                    )
                elif kind == "matrix":
                    heading(
                        "Product Acceptance by Territory",
                        "Acceptance rates for the most discussed products",
                        "box",
                    )
                    acceptance_matrix(d)
                    st.button(
                        "View product–territory details →",
                        key="territory_view_matrix",
                        type="tertiary",
                        on_click=open_detail,
                        args=(None, "", "products"),
                    )
                elif kind == "concerns":
                    heading(
                        "Regional Commercial Concerns",
                        "Prevalence of retailer findings and purchase barriers",
                        "people",
                    )
                    concerns(d)
                    st.button(
                        "View all regional concerns →",
                        key="territory_view_concerns",
                        type="tertiary",
                        on_click=open_detail,
                        args=(None, "", "concerns"),
                    )
                else:
                    competitor_matrix(d, params, revision)
    pending = st.session_state.pop("territory:detail", None)
    competitor_pending = st.session_state.pop("territory:competitor_detail", None)
    report = st.session_state.pop("territory:report", None) or st.session_state.pop("competitor:report", None)
    if report:
        from frontend.views.analytics_dashboard import report_dialog

        report_dialog(*report)
    elif pending:
        details(params, revision, **pending)
    elif competitor_pending:
        competitors.details(revision=revision, **competitor_pending)

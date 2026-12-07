"""Voice-of-retailer summary with individual store intelligence in dialogs."""

from collections import Counter
from datetime import datetime
from html import escape

import plotly.graph_objects as go
import streamlit as st

from backend.app.repositories.common import organization_id
from frontend.components import analytics as ui
from frontend.components.overview import heading, icon, plot

COLORS = {
    "inventory": "#2168D8",
    "promotional_influence": "#8068C5",
    "switching_condition": "#C67645",
    "brand_preference": "#218B93",
    "price_sensitivity": "#CB8E2D",
    "profitability": "#5C69B9",
    "customer_demand": "#348EAE",
    "supply": "#6C8A41",
    "credit_payment": "#A56898",
    "other": "#8C98AA",
}
SOURCE_LABELS = {
    "retailer_statement": "Retailer statement",
    "observation": "Observation",
    "inference": "AI-supported inference",
}


def open_detail(store="", mode="profile", concern=""):
    st.session_state["retailer:detail"] = {"store": store, "mode": mode, "concern": concern}


def kpis(data):
    cards = []
    for key, symbol in (
        ("retailers_engaged", "people"),
        ("retailer_records", "bulb"),
        ("switching_opportunities", "box"),
        ("commitment", "cart"),
    ):
        m = data["metrics"][key]
        value = m["value"]
        display = (
            "N/A"
            if value is None
            else f"{value:,.1f}".removesuffix(".0") + ("%" if key == "commitment" else "")
        )
        hint, color = "No comparable previous period", "neutral"
        delta, previous = m.get("delta"), m.get("previous")
        if delta is not None:
            hint = (
                f"{delta:+.1f} percentage points"
                if key == "commitment"
                else f"{100 * delta / previous:+.0f}% vs previous period"
                if previous
                else "Previous period: 0"
            )
            color = "up" if delta > 0 else "down" if delta < 0 else "neutral"
        if key == "commitment":
            hint = f"{m['denominator']:g} conversations with known outcomes" + (
                f" · {delta:+.1f} pp" if delta is not None else ""
            )
        if key == "switching_opportunities":
            hint = "Retailer-stated conditions; not confirmed conversions"
        tooltip = (
            "Store identities use the recorded name and address; missing names are excluded."
            if key == "retailers_engaged"
            else "Conversation-derived intelligence, not verified transaction history."
        )
        cards.append(
            f'<article class="bm-exec-kpi" title="{escape(tooltip)}">{icon(symbol)}<div><small>{escape(m["label"])}</small><strong>{display}</strong><p class="{color}">{escape(hint)}</p></div></article>'
        )
    st.markdown('<div class="bm-exec-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


def priorities(rows):
    rows = rows[:5][::-1]
    if not rows:
        st.info("No assessable retailer insights were captured in this selection.")
        return
    fig = go.Figure(
        go.Bar(
            x=[r["conversations"] for r in rows],
            y=[r["name"] for r in rows],
            orientation="h",
            marker_color="#347BD7",
            text=[r["conversations"] for r in rows],
            textposition="outside",
            customdata=[
                [r["key"], r["prevalence"], r["sample"], r["statements"], r["observations"], r["inferences"]]
                for r in rows
            ],
            hovertemplate="%{y}<br>%{x} distinct conversations (%{customdata[1]:.1f}%)<br>%{customdata[2]} assessable conversations<br>Finding records: %{customdata[3]} statements, %{customdata[4]} observations, %{customdata[5]} inferences<extra></extra>",
        )
    )
    fig.update_xaxes(
        range=[0, max(r["conversations"] for r in rows) * 1.2],
        title="Conversations",
        gridcolor="#E5EBF4",
        dtick=1 if max(r["conversations"] for r in rows) < 6 else None,
    )

    def selected():
        points = st.session_state["retailer_priorities_plot"]["selection"]["points"]
        if points:
            open_detail(mode="insights", concern=points[0]["customdata"][0])

    plot(fig, "retailer_priorities_plot", on_select=selected, selection_mode="points")
    st.caption("Distinct conversations per topic; one conversation can contain several topics.")


def concern_trends(data):
    options = {r["key"]: r["name"] for r in data["retailer_priorities"]}
    if not options:
        st.info("No retailer categories are available for this period.")
        return
    key = "retailer:trend_categories"
    defaults = list(options)[:3]
    if key in st.session_state:
        valid = [v for v in st.session_state[key] if v in options]
        if valid != st.session_state[key]:
            del st.session_state[key]
            defaults = valid
    selected = st.multiselect(
        "Concern categories",
        list(options),
        default=defaults,
        format_func=options.get,
        key=key,
        label_visibility="collapsed",
    )
    if not selected:
        st.caption("Choose at least one category to compare.")
        return
    fig = go.Figure()
    series_values = []
    for category in selected:
        rows = [r for r in data["retailer_trends"] if r["category"] == category]
        if sum(r["prevalence"] is not None for r in rows) < 2:
            continue
        series_values.append(tuple(r["prevalence"] for r in rows))
        style_index = list(COLORS).index(category) if category in COLORS else 0
        fig.add_trace(
            go.Scatter(
                x=[r["date"] for r in rows],
                y=[r["prevalence"] for r in rows],
                mode="lines+markers",
                name=options[category],
                connectgaps=False,
                line=dict(
                    color=COLORS.get(category, "#347BD7"),
                    width=2,
                    dash=("solid", "dash", "dot", "dashdot")[style_index % 4],
                ),
                marker=dict(size=6, symbol=("circle", "diamond", "square", "triangle-up")[style_index % 4]),
                customdata=[[r["count"], r["sample"]] for r in rows],
                hovertemplate="%{x}<br>%{y:.1f}% prevalence<br>%{customdata[0]} / %{customdata[1]} assessable conversations<extra>%{fullData.name}</extra>",
            )
        )
    if not fig.data:
        st.info("At least two periods with sufficient assessable conversations are needed for a trend.")
        return
    dates = sorted({r["date"] for r in data["retailer_trends"]})
    fig.update_yaxes(range=[0, 100], ticksuffix="%", gridcolor="#E5EBF4")
    fig.update_xaxes(
        type="category",
        tickvals=dates,
        ticktext=[datetime.fromisoformat(day).strftime("%d %b") for day in dates],
    )
    plot(fig, "retailer_concern_trends")
    legend = "".join(
        f'<span><i style="background:{COLORS.get(category, "#347BD7")}"></i>{escape(options[category])}</span>'
        for category in selected
    )
    st.markdown('<div class="bm-retailer-legend">' + legend + "</div>", unsafe_allow_html=True)
    if len(set(series_values)) < len(series_values):
        st.caption("Some categories have identical measured prevalence, so their lines overlap.")


def performance(rows):
    if not rows:
        st.info("No identified retailers with analyzed conversations in this selection.")
        return
    duplicate_names = Counter(r["name"] for r in rows)
    with st.container(key="retailer_performance_table"):
        st.markdown(
            '<div class="bm-retailer-table-head"><span>Retailer</span><span>Conversations</span><span>Commitment</span><span>Acceptance</span></div>',
            unsafe_allow_html=True,
        )
        for index, row in enumerate(rows[:5]):
            with st.container(key=f"retailer_row_{index}"):
                name, count, commitment, acceptance = st.columns(
                    [1.7, 0.8, 1, 1.25], gap="small", vertical_alignment="center"
                )
                label = row["name"]
                if duplicate_names[label] > 1:
                    label += " · " + (row["address"][:30] or "address unavailable")
                name.button(
                    label,
                    key=f"retailer_name_{index}",
                    type="tertiary",
                    help=row["address"] or "Address not recorded",
                    on_click=open_detail,
                    args=(row["key"],),
                )
                count.markdown(
                    f'<div class="bm-retailer-number">{row["conversations"]:g}</div>', unsafe_allow_html=True
                )
                commitment.markdown(
                    '<div class="bm-retailer-number">'
                    + ("N/A" if row["commitment"] is None else f"{row['commitment']:.0f}%")
                    + "</div>",
                    unsafe_allow_html=True,
                )
                score = row["acceptance"]
                display = "N/A" if score is None else f"{score:.0f}%"
                acceptance.markdown(
                    f'<div class="bm-retailer-rate"><b>{display}</b><span><i style="width:{score if score is not None else 0}%;"></i></span></div>',
                    unsafe_allow_html=True,
                )


@st.dialog("Retailer intelligence profile", width="large")
def details(params, revision, store="", mode="profile", concern=""):
    query = {**params, **({"store": store} if store else {})}
    if concern:
        query["concern"] = concern
    data = ui.cached("/analytics/retailers", query, revision, str(organization_id()))
    d = data["datasets"]
    options = {
        r["key"]: r["name"] + " · " + (r["address"] or "address not recorded")
        for r in d["retailer_performance"]
    }
    if not store:
        if mode == "profile":
            st.dataframe(
                [
                    {
                        "Retailer": r["name"],
                        "Address": r["address"] or "Not recorded",
                        "Territories": ", ".join(r["territories"]) or "Unknown",
                        "Conversations": r["conversations"],
                        "Last conversation": r["last_visit"],
                        "Commitment %": r["commitment"],
                        "Acceptance %": r["acceptance"],
                    }
                    for r in d["retailer_performance"]
                ],
                hide_index=True,
                use_container_width=True,
            )
        if st.session_state.get("retailer:detail_selection", "") not in [""] + list(options):
            st.session_state["retailer:detail_selection"] = ""
        chosen = st.selectbox(
            "Retailer",
            [""] + list(options),
            format_func=lambda v: options.get(v, "All recorded retailers"),
            key="retailer:detail_selection",
        )
        if chosen:
            query["store"] = chosen
            data = ui.cached("/analytics/retailers", query, revision, str(organization_id()))
            d = data["datasets"]
    if query.get("store") and d["retailer_performance"]:
        profile = d["retailer_performance"][0]
        st.subheader(profile["name"])
        st.write(
            profile["address"]
            or "Address not recorded. Identity is based on the recorded store label and may be ambiguous."
        )
        st.caption(
            "Territory: "
            + (", ".join(profile["territories"]) or "Unknown")
            + " · Latest conversation: "
            + profile["last_visit"]
        )
        st.caption(
            "Grouped by exact recorded name and address; these are conversation-derived findings, not verified transaction history."
        )
    elif d["retailer_context"][0]["unidentified_conversations"]:
        st.caption(
            f"{d['retailer_context'][0]['unidentified_conversations']} conversations have no identified retailer and are not merged into a retailer profile."
        )
    ui.kpis(data["metrics"], ["conversations", "commitment", "acceptance", "switching_opportunities"])
    if mode == "recommendations":
        if not d["retailer_recommendations"]:
            st.caption("No recommendations meet the evidence threshold in this selection.")
        for action in d["retailer_recommendations"]:
            st.write(f"**{action['title']}**")
            st.write(action["description"])
            st.write(action["recommendation"])
    views = [
        "Conversation history",
        "Products & purchase drivers",
        "Retailer findings",
        "Competitor preferences",
        "Promotions",
        "Commitments & next visits",
    ]
    view = st.selectbox(
        "Explore",
        views,
        index=4
        if mode == "promotions"
        else 1
        if mode == "barriers"
        else 2
        if mode in {"insights", "recommendations"} or concern
        else 0,
    )
    if view == "Products & purchase drivers":
        # Aggregated outcomes are already available in the existing product service.
        products = ui.cached("/analytics/products", query, revision, str(organization_id()))
        st.dataframe(
            [
                {
                    "Product / pack": r["name"],
                    "Accepted": r["accepted"],
                    "Rejected": r["rejected"],
                    "Deferred": r["deferred"],
                    "Discussed": r["discussed"],
                    "Primary driver": r["primary_driver"],
                }
                for r in products["datasets"]["products"]
            ],
            hide_index=True,
            use_container_width=True,
        )
    if view == "Retailer findings" and not concern:
        categories = {r["key"]: r["name"] for r in d["retailer_priorities"]}
        selected = st.selectbox(
            "Topic", [""] + list(categories), format_func=lambda v: categories.get(v, "All topics")
        )
        if selected:
            query["concern"] = selected
    topics = {
        "Conversation history": "conversations",
        "Products & purchase drivers": "products",
        "Retailer findings": "retailer_insights",
        "Competitor preferences": "competitors",
        "Promotions": "schemes",
        "Commitments & next visits": "action_items",
    }
    topic = topics[view]
    page = st.number_input("Supporting record page", min_value=1, step=1)
    path = "/analytics/sessions" if topic == "conversations" else "/analytics/details/" + topic
    payload = ui.cached(path, {**query, "page": page}, revision, str(organization_id()))
    rows = payload["rows"] if topic == "conversations" else payload
    if not rows:
        st.caption("No matching stored records on this page.")
    if topic == "action_items":
        st.caption(
            "Commitments are distinct from recommendations. Extracted dates do not establish whether an action was completed."
        )
    fields = (
        "title",
        "description",
        "product_name",
        "brand",
        "pack_size",
        "outcome",
        "purchase_driver",
        "purchase_barriers",
        "order_details",
        "competitor_name",
        "identification_status",
        "preference_reasons",
        "information_source",
        "scheme_name",
        "communicated_terms",
        "purchase_influence",
        "retailer_response",
        "owner",
        "due_date",
        "recommended_approach",
    )
    for index, row in enumerate(rows):
        item = row.get("item", {})
        source = SOURCE_LABELS.get(item.get("finding_type"), "")
        if topic == "action_items":
            source = {
                "commitment": "Recorded commitment",
                "unresolved": "Unresolved item",
                "recommended_follow_up": "Recommended follow-up",
                "next_visit_opportunity": "Next-visit recommendation",
            }.get(item.get("type"), "")
        with st.expander(f"{row['day']} · {row['store']}" + (" · " + source if source else "")):
            if source:
                st.caption(source)
            if topic == "conversations":
                st.write("**Purchase commitment outcome**")
                st.write((row.get("outcome") or "unknown").replace("_", " ").capitalize())
            for field in fields:
                if item.get(field) is not None and item.get(field) != []:
                    st.write(f"**{field.replace('_', ' ').title()}**")
                    st.write(item[field])
            if st.button("Open stored visit report", key=f"retailer_report_{index}"):
                st.session_state["retailer:report"] = (row["session_id"], row["run_id"])
                st.rerun(scope="app")


def render(data, params, revision):
    kpis(data)
    d = data["datasets"]
    for kinds in (("priorities", "trends"), ("performance", "insights")):
        columns = st.columns(2, gap="medium")
        for column, kind in zip(columns, kinds, strict=True):
            with column, st.container(border=True, key="retailer_card_" + kind):
                if kind == "priorities":
                    heading(
                        "What Matters to Retailers?",
                        "Commercial priorities and concerns captured in conversations",
                        "people",
                    )
                    priorities(d["retailer_priorities"])
                    st.button(
                        "View all retailer insights →",
                        key="retailer_view_insights",
                        type="tertiary",
                        on_click=open_detail,
                        args=("", "insights"),
                    )
                elif kind == "trends":
                    heading(
                        "Retailer Concern Trends",
                        "Share of assessable conversations by topic over time",
                        "bars",
                    )
                    concern_trends(d)
                elif kind == "performance":
                    heading("Retailer Performance", "Key commercial outcomes by recorded retailer", "box")
                    performance(d["retailer_performance"])
                    st.button(
                        "View detailed retailer performance →",
                        key="retailer_view_performance",
                        type="tertiary",
                        on_click=open_detail,
                    )
                else:
                    heading(
                        "Retailer Insights & Actions",
                        "Key takeaways and recommended management actions",
                        "bulb",
                    )
                    if not d["retailer_actions"]:
                        st.info("No recurring retailer signals meet the evidence threshold in this period.")
                    for index, action in enumerate(d["retailer_actions"]):
                        st.markdown(
                            f'<div class="bm-retailer-insight"><span class="bm-retailer-action">{escape(action["action"])}</span><strong>{escape(action["title"])}</strong><p>{escape(action["description"])}</p><p>{escape(action["recommendation"])}</p></div>',
                            unsafe_allow_html=True,
                        )
                        st.button(
                            "Review insight →",
                            key=f"retailer_insight_{index}",
                            type="tertiary",
                            on_click=open_detail,
                            args=(
                                "",
                                "promotions"
                                if action["source"] == "scheme_analysis"
                                else "barriers"
                                if action["source"] == "product_barriers"
                                else "insights",
                                ""
                                if action["source"] in {"scheme_analysis", "product_barriers"}
                                else action["category"],
                            ),
                        )
                    st.button(
                        "View retailer recommendations →",
                        key="retailer_view_recommendations",
                        type="tertiary",
                        on_click=open_detail,
                        args=("", "recommendations"),
                    )
    pending = st.session_state.pop("retailer:detail", None)
    report = st.session_state.pop("retailer:report", None)
    if report:
        from frontend.views.analytics_dashboard import report_dialog

        report_dialog(*report)
    elif pending:
        details(params, revision, **pending)

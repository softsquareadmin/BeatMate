"""Voice-of-retailer summary with individual store intelligence in dialogs."""

from collections import Counter
from html import escape

import plotly.graph_objects as go
import streamlit as st

from backend.app.repositories.common import organization_id
from frontend.components import analytics as ui
from frontend.components.overview import heading, icon, plot

SOURCE_LABELS = {
    "retailer_statement": "Retailer statement",
    "observation": "Observation",
    "inference": "AI-supported inference",
}


def open_detail(store="", mode="profile", concern="", territory=""):
    st.session_state["retailer:detail"] = {
        "store": store, "mode": mode, "concern": concern, "territory": territory
    }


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


def territory_performance(data, metric):
    groups = [row for row in data["retailer_territory_rankings"] if row["metric"] == metric]
    minimum = data["retailer_context"][0]["minimum_sample"]
    if not groups:
        st.info("No identified territories have retailer records in this selection.")
        return
    for index, group in enumerate(groups):
        with st.expander(
            f'{group["territory"]} · {group["eligible"]} qualifying '
            f'{"retailer" if group["eligible"] == 1 else "retailers"}', expanded=index == 0
        ):
            if not group["eligible"]:
                st.info(f"No retailers meet the {minimum}-observation requirement for {metric}.")
                continue
            if group["all_tied"]:
                st.caption(f"All qualifying retailers have the same {metric} rate.")
            columns = st.columns(2, gap="small")
            for column, band in zip(columns, ("top", "bottom"), strict=True):
                with column:
                    rows = group[band]
                    if not rows:
                        st.caption("No additional retailer to compare.")
                    for position, row in enumerate(rows):
                        rates = []
                        for key, title in (("commitment", "Commitment"), ("acceptance", "Acceptance")):
                            sample = row[f"{key}_sample"] or 0
                            valid = sample >= minimum and (key != "acceptance" or row["acceptance_conversations"] >= minimum)
                            value = row[key] if valid else None
                            display = "N/A" if value is None else f"{value:.1f}%"
                            hint = f"{sample:g} {'known conversation outcomes' if key == 'commitment' else 'product discussions'}"
                            rates.append(
                                f'<div class="{"selected" if key == metric else ""}" title="{hint}">'
                                f'<span>{title}</span><b>{display}</b></div>'
                            )
                        ui.insight_card(
                            f'<div class="bm-retailer-insight bm-retailer-ranked {band}">'
                            f'<span class="bm-retailer-action">#{row["rank"]}</span>'
                            f'<strong>{escape(row["name"])}</strong>'
                            f'<small>{escape(row["address"] or "Address not recorded")}</small>'
                            '<div class="bm-retailer-ranked-rates">' + "".join(rates) + '</div>'
                            f'<small>{row["conversations"]:g} conversations</small></div>',
                            key=f"retailer_rank_{metric}_{index}_{band}_{position}",
                            title=row["name"],
                            on_click=open_detail,
                            args=(row["key"], "profile", "", group["territory"]),
                        )
            if group["eligible"] < 4:
                st.caption("Fewer than four qualifying retailers; each retailer appears once.")
            if group["excluded"]:
                subject = "retailer has" if group["excluded"] == 1 else "retailers have"
                st.caption(f'{group["excluded"]} {subject} insufficient data for this ranking.')
    st.caption(
        f"Each ranked rate requires {minimum} supporting observations. Acceptance also requires "
        f"{minimum} conversations with known product outcomes. Equal rates are ordered by sample size, then name."
    )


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
def details(params, revision, store="", mode="profile", concern="", territory=""):
    query = {**params, **({"store": store} if store else {}), **({"territory": territory} if territory else {})}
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
    for kinds in (("priorities", "territories"), ("performance", "insights")):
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
                elif kind == "territories":
                    with st.container(key="retailer_territory_header"):
                        title, controls = st.columns([3, 1.2], gap="small", vertical_alignment="top")
                        with title:
                            heading(
                                "Retailer Performance by Territory",
                                "Top 2 and bottom 2 retailers within each territory",
                                "bars",
                            )
                        selected = controls.selectbox(
                            "Rank by", ["Commitment", "Acceptance"], key="retailer:territory_metric"
                        )
                    territory_performance(d, selected.lower())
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
                        ui.insight_card(
                            f'<div class="bm-retailer-insight"><span class="bm-retailer-action">{escape(action["action"])}</span><strong>{escape(action["title"])}</strong><p>{escape(action["description"])}</p><p>{escape(action["recommendation"])}</p></div>',
                            key=f"retailer_insight_{index}",
                            title=action["title"],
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

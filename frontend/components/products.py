"""Product intelligence summary and lazy, stored-data detail dialogs."""

from collections import Counter
from html import escape

import plotly.graph_objects as go
import streamlit as st

from backend.app.repositories.common import organization_id
from frontend.components import analytics as ui
from frontend.components.overview import heading, icon, plot

OUTCOMES = ("accepted", "rejected", "deferred", "discussed_only", "unknown")
COLORS = {
    "accepted": "#279666",
    "rejected": "#DF7480",
    "deferred": "#DEAF48",
    "discussed_only": "#397EDE",
    "unknown": "#A3ACBC",
}


def open_detail(product="", mode="product"):
    st.session_state["product:detail"] = {"product": product, "mode": mode}


def kpis(data):
    cards = []
    for key, symbol in (
        ("distinct_products", "box"),
        ("acceptance", "cart"),
        ("purchase_commitments", "mic"),
        ("high_performing", "trophy"),
    ):
        metric = data["metrics"][key]
        value = metric["value"]
        display = (
            "N/A"
            if value is None
            else f"{value:,.1f}".removesuffix(".0") + ("%" if key == "acceptance" else "")
        )
        hint, color = "No comparable previous period", "neutral"
        delta, previous = metric.get("delta"), metric.get("previous")
        if delta is not None:
            hint = (
                f"{delta:+.1f} percentage points"
                if key == "acceptance"
                else f"{100 * delta / previous:+.0f}% vs previous period"
                if previous
                else "Previous period: 0"
            )
            color = "up" if delta > 0 else "down" if delta < 0 else "neutral"
        if key == "high_performing":
            hint = f"Acceptance ≥ {data['datasets']['product_policy'][0]['acceptance_threshold']:g}% · sufficient sample"
            color = "neutral"
        tooltip = "Conversation-derived product records; not units sold or verified transactions."
        if key == "purchase_commitments":
            tooltip = "Product records explicitly marked as verbal purchase commitments."
        cards.append(
            f'<article class="bm-exec-kpi" title="{tooltip}">{icon(symbol)}<div><small>{escape(metric["label"])}</small><strong>{display}</strong><p class="{color}">{escape(hint)}</p></div></article>'
        )
    st.markdown('<div class="bm-exec-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


def select_product(key):
    def selected():
        points = st.session_state[key]["selection"]["points"]
        if points:
            open_detail(points[0]["customdata"][0])

    return selected


def matrix_label_positions(rows):
    """Label a few well-supported products only where a short name fits safely.

    Use conservative bounds for the narrow mobile plot, keeping labels away
    from every marker and from other labels. Full names remain in tooltips.
    """
    labels, occupied = {}, []
    for row in sorted(rows, key=lambda r: (-r["conversations"], r["name"])):
        if not row["sufficient"] or len(labels) >= 3:
            continue
        x, y = row["frequency"], row["acceptance"]
        for left, bottom in ((x - 43, y + 5), (x - 43, y - 15), (x + 5, y + 5), (x + 5, y - 15)):
            right, top = left + 38, bottom + 10
            if left < 0 or right > 100 or bottom < 0 or top > 100:
                continue
            if any(
                left - 2 <= p["frequency"] <= right + 2 and bottom - 2 <= p["acceptance"] <= top + 2
                for p in rows
            ):
                continue
            if any(
                not (right + 3 < a or left - 3 > c or top + 3 < b or bottom - 3 > d)
                for a, b, c, d in occupied
            ):
                continue
            name = row["name"]
            labels[row["key"]] = {
                "x": left,
                "y": bottom,
                "text": name if len(name) <= 18 else name[:17] + "…",
            }
            occupied.append((left, bottom, right, top))
            break
    return labels


def opportunity_matrix(rows, settings):
    rows = [r for r in rows if r["frequency"] is not None][:12]
    if not rows:
        st.info("No assessable product discussions in this period.")
        return
    fx, fy = settings["frequency_threshold"], settings["acceptance_threshold"]
    fig = go.Figure()
    for x0, x1, y0, y1, color, text in (
        (0, fx, fy, 100, "#E5EFFF", "Expand product reach"),
        (fx, 100, fy, 100, "#E0F3E8", "Strong performers"),
        (0, fx, 0, fy, "#EDF0F5", "Low traction"),
        (fx, 100, 0, fy, "#FCE8E6", "Conversion opportunity"),
    ):
        fig.add_shape(type="rect", x0=x0, x1=x1, y0=y0, y1=y1, fillcolor=color, line_width=0, layer="below")
        fig.add_annotation(
            x=(x0 + x1) / 2, y=(fy + 100) / 2 if y1 == 100 else 8, text=text, showarrow=False, font_size=10
        )
    labels = matrix_label_positions(rows)
    for row in rows:
        color = {
            None: "#98A2B1",
            "strong": "#279666",
            "expand": "#2979DB",
            "conversion": "#CB6570",
            "low": "#8D97A7",
        }[row["classification"]]
        outcomes = " · ".join(f"{kind.replace('_', ' ')}: {row[kind]}" for kind in OUTCOMES)
        fig.add_trace(
            go.Scatter(
                x=[row["frequency"]],
                y=[row["acceptance"]],
                mode="markers",
                name=row["name"],
                marker=dict(
                    size=min(24, 11 + row["conversations"] ** 0.5),
                    color=color,
                    symbol="circle" if row["sufficient"] else "circle-open",
                    line=dict(color="white" if row["sufficient"] else "#8D99AB", width=1.8),
                ),
                customdata=[
                    [
                        row["key"],
                        row["name"],
                        row["conversations"],
                        row["sample"],
                        row["discussed"],
                        outcomes,
                        "Sufficient sample"
                        if row["sufficient"]
                        else "Insufficient sample for classification",
                    ]
                ],
                hovertemplate="%{customdata[1]}<br>Discussion frequency: %{x:.1f}%<br>Acceptance: %{y:.1f}%<br>%{customdata[2]} / %{customdata[3]} assessable conversations<br>%{customdata[4]} product records<br>%{customdata[5]}<br>%{customdata[6]}<extra></extra>",
            )
        )
        if row["key"] in labels:
            label = labels[row["key"]]
            fig.add_annotation(
                x=label["x"],
                y=label["y"],
                text=escape(label["text"]),
                showarrow=False,
                xanchor="left",
                yanchor="bottom",
                font=dict(size=10, color="#263650"),
            )
    fig.update_xaxes(
        range=[-3, 103],
        tickvals=[0, 25, 50, 75, 100],
        ticksuffix="%",
        title="Discussion frequency",
        gridcolor="white",
    )
    fig.update_yaxes(
        range=[-3, 103],
        tickvals=[0, 25, 50, 75, 100],
        ticksuffix="%",
        title="Acceptance rate",
        gridcolor="white",
    )
    plot(
        fig,
        "product_opportunity_plot",
        on_select=select_product("product_opportunity_plot"),
        selection_mode="points",
    )
    st.caption(
        f"Hover or tap a point for its full name and counts. Grey outlines: fewer than {settings['minimum_sample']} conversations or known outcomes. Reference lines: {fx:g}% frequency / {fy:g}% acceptance."
    )


def performance(rows, key="product_performance_plot", limit=5, interactive=True):
    rows = rows[:limit][::-1]
    if not rows:
        st.info("No assessed product outcomes in this period.")
        return
    fig = go.Figure()
    for outcome in OUTCOMES:
        percentages = [100 * r[outcome] / r["discussed"] for r in rows]
        fig.add_bar(
            y=[r["name"] for r in rows],
            x=percentages,
            orientation="h",
            name=outcome.replace("_", " ").title(),
            marker_color=COLORS[outcome],
            text=[f"{p:.0f}%" if p >= 12 else "" for p in percentages],
            textposition="inside",
            customdata=[[r["key"], r[outcome], r["discussed"]] for r in rows],
            hovertemplate="%{y}<br>"
            + outcome.replace("_", " ").title()
            + ": %{customdata[1]} / %{customdata[2]} records (%{x:.1f}%)<extra></extra>",
        )
    fig.update_layout(barmode="stack")
    fig.update_xaxes(range=[0, 100], ticksuffix="%", title=None, gridcolor="#E4EAF3")
    kwargs = {"on_select": select_product(key), "selection_mode": "points"} if interactive else {}
    plot(fig, key, **kwargs)
    legend = "".join(
        f'<span><i style="background:{COLORS[o]}"></i>{o.replace("_", " ").title()}</span>' for o in OUTCOMES
    )
    st.markdown('<div class="bm-product-legend">' + legend + "</div>", unsafe_allow_html=True)


def barrier_chart(rows, product="", key="product_barrier_plot"):
    counts = Counter()
    for row in rows:
        if not product or row["product_key"] == product:
            counts[row["name"]] += row["count"]
    ranked = counts.most_common(5)[::-1]
    if not ranked:
        st.info("No purchase barriers captured for rejected or deferred products in this selection.")
        return
    fig = go.Figure(
        go.Bar(
            y=[r[0] for r in ranked],
            x=[r[1] for r in ranked],
            orientation="h",
            marker_color="#347BD7",
            text=[r[1] for r in ranked],
            textposition="outside",
            hovertemplate="%{y}: %{x} product records<extra></extra>",
        )
    )
    fig.update_xaxes(visible=False, range=[0, max(r[1] for r in ranked) * 1.2])
    plot(fig, key)
    st.caption(
        "Rejected/deferred product records containing each category. Unclear descriptions stay unclassified."
    )


@st.dialog("Product intelligence details", width="large")
def details(params, revision, product="", mode="product"):
    query = {**params, **({"product": product} if product else {})}
    data = ui.cached("/analytics/products", query, revision, str(organization_id()))
    options = {r["key"]: r["name"] for r in data["datasets"]["product_opportunities"]}
    if not product:
        if mode == "performance":
            st.dataframe(
                [
                    {
                        "Product / pack": r["name"],
                        "Discussed": r["discussed"],
                        "Accepted": r["accepted"],
                        "Rejected": r["rejected"],
                        "Deferred": r["deferred"],
                        "Discussed only": r["discussed_only"],
                        "Unknown": r["unknown"],
                        "Acceptance %": r["acceptance"],
                    }
                    for r in data["datasets"]["product_opportunities"]
                ],
                hide_index=True,
                use_container_width=True,
            )
        if st.session_state.get("product:detail_selection", "") not in [""] + list(options):
            st.session_state["product:detail_selection"] = ""
        chosen = st.selectbox(
            "Product / pack",
            [""] + list(options),
            format_func=lambda v: options.get(v, "All products"),
            key="product:detail_selection",
        )
        if chosen:
            query["product"] = chosen
            data = ui.cached("/analytics/products", query, revision, str(organization_id()))
    else:
        st.subheader(options.get(product, "Selected product"))
    ui.kpis(data["metrics"], ["distinct_products", "acceptance", "purchase_commitments", "high_performing"])
    if mode == "recommendations" or product:
        for insight in data["datasets"]["product_recommendations"]:
            st.write(f"**{insight['title']}**")
            st.write(insight["description"])
            st.write(insight["recommendation"])
    choices = [
        "Performance",
        "Purchase drivers",
        "Purchase barriers",
        "Competitor alternatives",
        "Scheme influence",
        "Territory performance",
        "Sales opportunities",
        "Supporting conversations",
    ]
    selected = st.selectbox("Explore", choices, index=2 if mode == "barriers" else 0)
    if selected == "Performance":
        performance(
            data["datasets"]["product_opportunities"], "product_detail_performance", interactive=False
        )
        ui.line(data["datasets"]["product_trend"], "date", "acceptance", "name", "product_detail_trend")
    elif selected == "Purchase drivers":
        ui.bars(data["datasets"]["purchase_drivers"], "count", "product_detail_drivers")
    elif selected == "Purchase barriers":
        barrier_chart(data["datasets"]["product_barriers"], key="product_detail_barriers")
    elif selected == "Territory performance":
        related = ui.cached("/analytics/territories", query, revision, str(organization_id()))
        st.dataframe(
            [
                {
                    "Territory": r["territory"],
                    "Product": r["name"],
                    "Discussed": r["discussed"],
                    "Acceptance %": r["acceptance"],
                }
                for r in related["datasets"]["territory_products"]
            ],
            hide_index=True,
            use_container_width=True,
        )
    topic = {
        "Competitor alternatives": "competitors",
        "Scheme influence": "schemes",
        "Sales opportunities": "sales_opportunities",
        "Supporting conversations": "conversations",
    }.get(selected, "products")
    page = st.number_input("Supporting record page", min_value=1, step=1)
    path = "/analytics/sessions" if topic == "conversations" else "/analytics/details/" + topic
    payload = ui.cached(path, {**query, "page": page}, revision, str(organization_id()))
    rows = payload["rows"] if topic == "conversations" else payload
    if not rows:
        st.caption("No matching stored records on this page.")
    fields = (
        "product_name",
        "brand",
        "pack_size",
        "outcome",
        "order_status",
        "purchase_driver",
        "reason",
        "order_details",
        "purchase_barriers",
        "competitor_name",
        "identification_status",
        "preference_reasons",
        "information_source",
        "scheme_name",
        "communicated_terms",
        "approved_terms",
        "accuracy",
        "purchase_influence",
        "description",
        "type",
        "status",
        "finding_type",
        "commercial_details",
    )
    for index, row in enumerate(rows):
        with st.expander(f"{row['day']} · {row['store']} · {row['salesperson']}"):
            for field in fields:
                value = row.get("item", {}).get(field)
                if value is not None and value != []:
                    st.write(f"**{field.replace('_', ' ').title()}**")
                    if isinstance(value, dict):
                        st.write({k.replace("_", " ").title(): v for k, v in value.items()})
                    else:
                        st.write(value)
            if topic == "conversations":
                st.write(row.get("name", "Stored conversation"))
            if st.button("Open stored visit report", key=f"product_report_{index}"):
                st.session_state["product:report"] = (row["session_id"], row["run_id"])
                st.rerun(scope="app")


def render(data, params, revision):
    kpis(data)
    d = data["datasets"]
    for kinds in (("matrix", "performance"), ("barriers", "insights")):
        columns = st.columns(2, gap="medium")
        for column, kind in zip(columns, kinds, strict=True):
            with column, st.container(border=True, key="product_card_" + kind):
                if kind == "matrix":
                    heading(
                        "Product Opportunity Matrix", "Discussion frequency vs. purchase acceptance", "box"
                    )
                    opportunity_matrix(d["product_opportunities"], d["product_policy"][0])
                    st.button(
                        "View product opportunity details →",
                        key="product_view_opportunity",
                        type="tertiary",
                        on_click=open_detail,
                    )
                elif kind == "performance":
                    heading("Product Performance", "All purchase outcomes by product", "bars")
                    performance(d["product_opportunities"])
                    st.button(
                        "View detailed product performance →",
                        key="product_view_performance",
                        type="tertiary",
                        on_click=open_detail,
                        args=("", "performance"),
                    )
                elif kind == "barriers":
                    heading(
                        "Purchase Barriers by Product",
                        "Reasons captured in rejected or deferred discussions",
                        "bulb",
                    )
                    options = {r["key"]: r["name"] for r in d["product_opportunities"]}
                    if st.session_state.get("product:barrier_selection", "") not in [""] + list(options):
                        st.session_state["product:barrier_selection"] = ""
                    selected = st.selectbox(
                        "Barrier product",
                        [""] + list(options),
                        format_func=lambda v, labels=options: labels.get(v, "All products"),
                        key="product:barrier_selection",
                        label_visibility="collapsed",
                    )
                    barrier_chart(d["product_barriers"], selected)
                    st.button(
                        "View all purchase barriers →",
                        key="product_view_barriers",
                        type="tertiary",
                        on_click=open_detail,
                        args=(selected, "barriers"),
                    )
                else:
                    heading(
                        "Product Insights & Actions",
                        "Key takeaways and recommended management actions",
                        "bulb",
                    )
                    if not d["product_actions"]:
                        st.info("No product insights meet the minimum conversation sample in this period.")
                    for index, row in enumerate(d["product_actions"]):
                        st.markdown(
                            f'<div class="bm-product-insight {row["type"]}"><span class="bm-product-action">{escape(row["action"])}</span><strong>{escape(row["title"])}</strong><p>{escape(row["description"])}</p><p>{escape(row["recommendation"])}</p></div>',
                            unsafe_allow_html=True,
                        )
                        st.button(
                            "Review " + row["product"] + " →",
                            key=f"product_insight_{index}",
                            type="tertiary",
                            on_click=open_detail,
                            args=(row["product_key"],),
                        )
                    st.button(
                        "View product recommendations →",
                        key="product_view_recommendations",
                        type="tertiary",
                        on_click=open_detail,
                        args=("", "recommendations"),
                    )
    pending = st.session_state.pop("product:detail", None)
    report = st.session_state.pop("product:report", None)
    if report:
        from frontend.views.analytics_dashboard import report_dialog

        report_dialog(*report)
    elif pending:
        details(params, revision, **pending)

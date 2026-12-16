"""Executive Overview cards. All values come from the shared analytics service."""

from html import escape
from textwrap import wrap

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from backend.app.services.analytics import policy

TAB_LABELS = {
    "Overview": "overview",
    "Salesperson": "salespersons",
    "Products": "products",
    "Schemes": "schemes",
    "Retailers": "retailers",
    "Competitors": "competitors",
    "Territories": "territories",
}

PATHS = {
    "mic": '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8"/>',
    "cart": '<path d="M2 3h3l3 13h11l3-9H6M9 21h.01M19 21h.01"/>',
    "box": '<path d="m12 2 9 5v10l-9 5-9-5V7Zm0 10 9-5M12 12 3 7M12 12v10M7 4l10 6"/>',
    "bars": '<path d="M4 21v-6M10 21V9M16 21V4M22 21V1"/>',
    "bulb": '<path d="M9 18h6M9 22h6M8 14a7 7 0 1 1 8 0l-1 4H9Z"/>',
    "people": '<circle cx="9" cy="7" r="4"/><path d="M2 22v-3a7 7 0 0 1 14 0v3M17 3a4 4 0 0 1 0 8M19 15a7 7 0 0 1 3 6"/>',
    "trophy": '<path d="M7 2h10v7a5 5 0 0 1-10 0ZM7 5H2v3a5 5 0 0 0 5 5M17 5h5v3a5 5 0 0 1-5 5M12 14v7M7 22h10"/>',
}

OPPORTUNITY_TYPES = {
    "Address purchase barriers": (0, "red", "Frequently discussed; acceptance below target"),
    "Needs attention": (1, "amber", "Low reach and acceptance"),
    "Expand reach": (2, "blue", "Accepted often; rarely discussed"),
    "Strong performer": (3, "green", "High reach and acceptance"),
}


def icon(name):
    return f'<span class="bm-exec-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{PATHS[name]}</svg></span>'


def navigate(section, filters=None):
    st.session_state["analytics:section"] = next(k for k, v in TAB_LABELS.items() if v == section)
    filters = filters or {}
    for name in ("product", "salesperson", "territory", "store"):
        if name in filters:
            st.session_state["analytics:" + name] = filters[name]
    st.session_state["analytics:drill"] = filters
    st.session_state["analytics:load_details"] = bool(filters)


def heading(title, subtitle, symbol):
    st.markdown(
        f'<div class="bm-exec-heading">{icon(symbol)}<div><h3>{escape(title)}</h3><p>{escape(subtitle)}</p></div></div>',
        unsafe_allow_html=True,
    )


def kpis(metrics):
    cards = []
    for key, title, symbol in (
        ("conversations", "Conversations Analyzed", "mic"),
        ("commitment", "Purchase Commitment Rate", "cart"),
        ("acceptance", "Product Acceptance Rate", "box"),
        ("score", "Average Sales Effectiveness", "bars"),
    ):
        m = metrics[key]
        value = m["value"]
        suffix = "" if key == "conversations" else "%"
        display = "N/A" if value is None else f"{value:,.1f}".removesuffix(".0") + suffix
        comparison, color = "No comparable previous period", "neutral"
        delta, previous = m.get("delta"), m.get("previous")
        if delta is not None:
            if key == "conversations":
                comparison = (
                    f"{100 * delta / previous:+.0f}% vs previous period"
                    if previous
                    else "No previous-period conversations"
                )
            else:
                comparison = f"{delta:+.1f} percentage points"
            color = "up" if delta > 0 else "down" if delta < 0 else "neutral"
        sample = m.get("denominator")
        tooltip = (
            f"{sample:g} assessed observations" if sample is not None else "Distinct analyzed conversations"
        )
        if key == "score":
            tooltip += "; overall performance on a 0–100 scale"
        cards.append(
            f'<article class="bm-exec-kpi" title="{escape(tooltip)}">{icon(symbol)}<div><small>{title}</small><strong>{display}</strong><p class="{color}">{escape(comparison)}</p></div></article>'
        )
    st.markdown('<div class="bm-exec-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


def plot(fig, key, **kwargs):
    fig.update_layout(
        height=285,
        margin=dict(l=8, r=12, t=22, b=12),
        font=dict(family="Inter, sans-serif", size=11, color="#263650"),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        showlegend=False,
    )
    fig.update_xaxes(automargin=True, title_standoff=14)
    fig.update_yaxes(automargin=True, title_standoff=14)
    st.plotly_chart(
        fig, width="stretch", key=key, config={"displayModeBar": False, "responsive": True}, **kwargs
    )


def product_opportunity_rows(products, settings=None):
    settings = settings or policy()
    frequency_threshold = settings.get("frequency_threshold", settings.get("product_matrix_frequency_percent", 50))
    acceptance_threshold = settings.get("acceptance_threshold", settings.get("product_high_performing_percent", 80))
    result = []
    for product in products:
        frequency, acceptance = product["frequency"], product["acceptance"]
        if frequency is None or acceptance is None:
            opportunity = "Needs attention"
        elif frequency >= frequency_threshold:
            opportunity = "Strong performer" if acceptance >= acceptance_threshold else "Address purchase barriers"
        else:
            opportunity = "Expand reach" if acceptance >= acceptance_threshold else "Needs attention"
        priority, tone, explanation = OPPORTUNITY_TYPES[opportunity]
        if frequency is None or acceptance is None:
            explanation = "Review missing discussion or acceptance results"
        result.append({**product, "opportunity": opportunity, "opportunity_priority": priority,
                       "opportunity_tone": tone, "opportunity_explanation": explanation})
    return sorted(result, key=lambda row: (
        row["opportunity_priority"],
        (row["acceptance"] if row["opportunity_priority"] < 2 else -row["acceptance"])
        if row["acceptance"] is not None else 101,
        -(row["frequency"] or 0), row["name"], row["key"],
    ))


def product_opportunities(rows, *, on_select=None, key_prefix="overview", settings=None):
    settings = settings or policy()
    rows = product_opportunity_rows(rows, settings)
    with st.container(key=key_prefix + "_opportunity_header"):
        title, controls = st.columns([3, 2], vertical_alignment="center")
        with title:
            heading("Product Opportunities", "", "box")
        opportunity = controls.selectbox(
            "Opportunity type", ["All opportunities", *OPPORTUNITY_TYPES],
            key=key_prefix + "_opportunity_type", label_visibility="collapsed",
        )
        st.caption("Where to focus next, with products needing action first")
    if not rows:
        st.info("No assessable product discussions in this period.")
        return
    total = len(rows)
    if opportunity != "All opportunities":
        rows = [row for row in rows if row["opportunity"] == opportunity]
    if not rows:
        st.info("No products match this opportunity type. Select another type or All opportunities.")
        st.caption(f"0 of {total} products")
        return

    def percent(value):
        return f"{value:.1f}".removesuffix(".0") + "%" if value is not None else "N/A"

    with st.container(key=key_prefix + "_product_opportunities"):
        st.markdown(
            '<div class="bm-opportunity-grid bm-opportunity-header" role="row">'
            '<span role="columnheader">Product</span>'
            '<span role="columnheader">Discussion<br>frequency</span>'
            '<span role="columnheader">Acceptance<br>rate</span>'
            '<span role="columnheader">Opportunity</span></div>', unsafe_allow_html=True,
        )
        for row in rows:
            frequency = percent(row["frequency"])
            acceptance = percent(row["acceptance"])
            with st.container(key=key_prefix + "_opportunity_row_" + row["key"]):
                st.markdown(
                    '<div class="bm-opportunity-grid" role="row">'
                    f'<span role="cell"><strong>{escape(row["name"])}</strong></span>'
                    f'<span role="cell"><b>{frequency}</b><small>{row["conversations"]}/{row["sample"]} conversations</small></span>'
                    f'<span role="cell"><b>{acceptance}</b><small>{row["accepted"]}/{row["discussed"]} discussions</small></span>'
                    f'<span role="cell"><span class="bm-opportunity-badge {row["opportunity_tone"]}">{escape(row["opportunity"])}</span>'
                    f'<small>{escape(row["opportunity_explanation"])}</small></span></div>',
                    unsafe_allow_html=True,
                )
                st.button(
                    "View product: " + row["name"], key=key_prefix + "_opportunity:" + row["key"],
                    on_click=on_select or navigate,
                    args=(row["key"],) if on_select else ("products", {"product": row["key"]}),
                    width="stretch",
                )


def product_outcome_heatmap(rows, outcome):
    if not rows:
        st.info(f"No {outcome} products in the demo data for these filters.")
        return
    products = list(dict.fromkeys(row["key"] for row in rows))
    territories = list(dict.fromkeys(row["territory"] for row in rows))
    names = {row["key"]: row["name"] for row in rows}
    limited = {row["key"] for row in rows if not row["sufficient"]}
    cells = {(row["key"], row["territory"]): row for row in rows}
    z, text, customdata = [], [], []
    for product in products:
        values, labels, details = [], [], []
        for territory in territories:
            row = cells[(product, territory)]
            values.append(row["rate"])
            rate = f"{row['rate']:.1f}".removesuffix(".0") if row["rate"] is not None else None
            labels.append(f"{rate}%" if rate is not None else "")
            details.append([escape(row["name"]), row["count"], row["discussed"],
                            row["overall_count"], row["overall_rank"],
                            *[row["outcomes"][name] for name in
                              ("accepted", "rejected", "deferred", "discussed_only", "unknown")]])
        z.append(values)
        text.append(labels)
        customdata.append(details)
    accepted = outcome == "accepted"
    colors = ["#F0F9F4", "#BCE6CD", "#65BD91", "#217A52"] if accepted else [
        "#FFF4F2", "#F8CCC5", "#EA8B83", "#B93D46",
    ]
    fig = go.Figure(go.Heatmap(
        z=z, x=territories, y=products, text=text, customdata=customdata,
        texttemplate="%{text}", textfont=dict(size=11), colorscale=colors,
        zmin=0, zmax=100, xgap=3, ygap=3, hoverongaps=False,
        colorbar=dict(orientation="h", thickness=9, len=1, x=0.5, xanchor="center", y=-0.06,
                      yanchor="top", tickvals=[0, 50, 100], ticksuffix="%", outlinewidth=0),
        hovertemplate="%{customdata[0]}<br>%{x}<br>%{z:.1f}% " + outcome
                      + "<br>%{customdata[1]} of %{customdata[2]} discussions"
                      + "<br>Overall rank #%{customdata[4]}: %{customdata[3]} " + outcome
                      + " across selected territories"
                      + "<br><br>Outcomes in this territory:"
                      + "<br>Accepted: %{customdata[5]} · Rejected: %{customdata[6]}"
                      + "<br>Deferred: %{customdata[7]} · Discussed only: %{customdata[8]}"
                      + "<br>Unknown: %{customdata[9]}<extra></extra>",
    ))
    for row in rows:
        if row["rate"] is None:
            fig.add_annotation(x=row["territory"], y=row["key"], text="—", showarrow=False,
                               font=dict(size=13, color="#8D99AB"))
    fig.update_layout(
        height=440, margin=dict(l=150, r=8, t=65, b=58),
        font=dict(family="Inter, sans-serif", size=11, color="#263650"),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="#F3F5F9",
    )
    fig.update_xaxes(side="top", tickangle=0, automargin=True, fixedrange=True,
                     tickfont_size=10, title=None)
    fig.update_yaxes(
        autorange="reversed", tickmode="array", tickvals=products,
        ticktext=["<br>".join(escape(line) for line in wrap(names[key], width=22))
                  + (" *" if key in limited else "") for key in products],
        tickfont_size=11, automargin=True, fixedrange=True, title=None,
    )
    with st.container(key="overview_heatmap_" + outcome):
        st.plotly_chart(fig, width="stretch", key="overview_" + outcome + "_heatmap",
                        config={"displayModeBar": False, "responsive": True})


def retailer_bars(rows):
    rows = rows[:5][::-1]
    if not rows:
        st.info("No assessable retailer insights in this period.")
        return
    fig = go.Figure(
        go.Bar(
            y=[r["name"] for r in rows],
            x=[r["conversations"] for r in rows],
            orientation="h",
            marker_color="#3174D0",
            text=[r["conversations"] for r in rows],
            textposition="outside",
            hovertemplate="%{y}: %{x} conversations<extra></extra>",
        )
    )
    fig.update_xaxes(visible=False, range=[0, max(r["conversations"] for r in rows) * 1.2])
    fig.update_yaxes(tickfont_size=12)
    plot(fig, "overview_retailer_plot")


def threat_matrix(rows):
    if not rows:
        st.info("No identified competitors linked to own products in this period.")
        return
    frame = pd.DataFrame(rows)
    products = frame.groupby("product")["count"].sum().nlargest(5).index
    competitors = frame.groupby("competitor")["count"].sum().nlargest(4).index
    matrix = (
        frame[frame["product"].isin(products) & frame["competitor"].isin(competitors)]
        .pivot(index="product", columns="competitor", values="count")
        .reindex(index=products, columns=competitors)
    )
    fig = go.Figure(
        go.Heatmap(
            z=matrix.values,
            x=matrix.columns,
            y=matrix.index,
            colorscale=["#EDF2F9", "#FFF0CD", "#FFD8B6", "#F7ABAF"],
            zmin=0,
            texttemplate="%{z}",
            hoverongaps=False,
            xgap=5,
            ygap=5,
            hovertemplate="%{y} · %{x}<br>%{z} conversations<extra></extra>",
            showscale=False,
        )
    )
    fig.update_xaxes(side="top")
    fig.update_yaxes(autorange="reversed")
    plot(fig, "overview_threat_plot")


def skill_bars(rows):
    if not rows:
        st.info("No applicable skill assessments in this period.")
        return
    html = []
    for row in rows[:8]:
        score = row["score"]
        color = (
            "#98A1B0"
            if row["assessments"] < policy()["minimum_sample"]
            else "#2B9865"
            if score >= 8
            else "#3174D0"
            if score >= 6
            else "#D09B25"
        )
        html.append(
            f'<div class="bm-exec-skill" title="{row["assessments"]} assessments"><span>{escape(row["name"])}</span><div class="bm-exec-track"><i style="width:{score * 10}%;background:{color}"></i></div><b>{score:.1f} / 10</b></div>'
        )
    st.markdown('<div class="bm-exec-skills">' + "".join(html) + "</div>", unsafe_allow_html=True)


def render(data, params=None):
    kpis(data["metrics"])
    with st.container(border=True, key="overview_signals"):
        heading("Market Signals & Actionable Insights", "", "bulb")
        if not data["signals"]:
            st.caption("No market signals meet the evidence threshold in this period.")
        for i, signal in enumerate(data["signals"][:3]):
            target = (
                "products"
                if signal["metric"] == "acceptance"
                else "salespersons"
                if signal["metric"] == "criterion_score"
                else "competitors"
                if signal["metric"] == "competitor_mentions"
                else "schemes"
                if signal["metric"] == "scheme_accuracy"
                else "retailers"
            )
            left, right = st.columns([5, 2], vertical_alignment="center")
            with left:
                st.markdown(
                    f'<div class="bm-exec-signal"><strong>{escape(signal["title"])}</strong><p>{escape(signal["description"])} <small>({signal["count"]} observations)</small></p></div>',
                    unsafe_allow_html=True,
                )
            right.button(
                "View " + target + " →",
                key=f"overview_signal_{i}",
                type="tertiary",
                on_click=navigate,
                args=(target, signal["filters"]),
            )
    from backend.app.services.demo_analytics import request
    from frontend.components.analytics import cached

    demo_revision = request("/analytics/version")["version"] + ":product-territory-outcomes-v2"
    heatmaps = cached("/analytics/product-outcomes", params or data["period"], demo_revision, "demo")
    d = data["datasets"]
    for pair in (("accepted", "rejected"), ("product", "retailer"), ("threat", "skills")):
        columns = st.columns(2, gap="medium")
        for column, kind in zip(columns, pair, strict=True):
            with column, st.container(border=True, key="overview_card_" + kind):
                if kind in {"accepted", "rejected"}:
                    heading(
                        "Most Accepted Products Overall" if kind == "accepted" else "Most Rejected Products Overall",
                        f"Demo data · Top 6 by total {kind} count across selected territories", "box",
                    )
                    product_outcome_heatmap(heatmaps[kind], kind)
                    continue
                elif kind == "product":
                    product_opportunities(d.get("product_matrix", d.get("product_opportunities", [])))
                    target = "products"
                elif kind == "retailer":
                    heading(
                        "What Matters Most to Retailers?",
                        "Commercial concerns and purchase drivers",
                        "people",
                    )
                    retailer_bars(d["retailer_concerns"])
                    target = "retailers"
                elif kind == "threat":
                    heading(
                        "Competitive Threat Matrix",
                        "Competitor mentions associated with own products",
                        "trophy",
                    )
                    threat_matrix(d["threat_matrix"])
                    target = "competitors"
                else:
                    heading("Sales Team Skill Profile", "Average evaluation score by sales skill", "bars")
                    skill_bars(d["skill_profile"])
                    target = "salespersons"
                st.button(
                    "View "
                    + {
                        "products": "product intelligence",
                        "retailers": "retailer intelligence",
                        "competitors": "competitor intelligence",
                        "salespersons": "salesperson performance",
                    }[target]
                    + " →",
                    key="overview_view_" + kind,
                    type="tertiary",
                    on_click=navigate,
                    args=(target,),
                )

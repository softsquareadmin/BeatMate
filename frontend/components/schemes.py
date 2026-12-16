"""Compact scheme dashboard backed exclusively by stored promotional findings."""

from datetime import datetime
from html import escape

import plotly.graph_objects as go
import streamlit as st

from backend.app.repositories.common import organization_id
from frontend.components import analytics as ui
from frontend.components.overview import heading, icon, plot

GAPS = {
    "": "All supported gaps",
    "missed": "Eligible scheme not communicated",
    "mismatch": "Communicated terms mismatch",
}


def open_detail(scheme="", mode="performance", gap=""):
    st.session_state["scheme:detail"] = {"scheme": scheme, "mode": mode, "gap": gap}


def kpis(data):
    cards = []
    for key, symbol in (
        ("schemes_discussed", "box"),
        ("scheme_accuracy", "trophy"),
        ("influenced", "cart"),
        ("scheme_influence", "bars"),
    ):
        m = data["metrics"][key]
        rate = m.get("unit") == "%"
        value = m["value"]
        display = "N/A" if value is None else f"{value:,.1f}".removesuffix(".0") + ("%" if rate else "")
        notes = []
        if m.get("denominator") is not None:
            notes.append(f"{m['denominator']:g} assessed scheme records")
        color = "neutral"
        delta, previous = m.get("delta"), m.get("previous")
        if delta is not None:
            notes.append(
                f"{delta:+.1f} percentage points"
                if rate
                else f"{100 * delta / previous:+.0f}% vs previous period"
                if previous
                else "Previous period: 0"
            )
            color = "up" if delta > 0 else "down" if delta < 0 else "neutral"
        elif not notes:
            notes.append("No comparable previous period")
        title = "Conversation-derived promotional findings, not verified purchases or campaign ROI."
        cards.append(
            f'<article class="bm-exec-kpi" title="{title}">{icon(symbol)}<div><small>{escape(m["label"])}</small><strong>{display}</strong><p class="{color}">{escape(" · ".join(notes))}</p></div></article>'
        )
    st.markdown('<div class="bm-exec-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


def effectiveness(rows, settings):
    rows = rows[:5][::-1]
    if not rows:
        st.info(
            f"No scheme has at least {settings['minimum_sample']} known-influence records across enough conversations to rank yet."
        )
        return
    fig = go.Figure(
        go.Bar(
            x=[r["influence"] for r in rows],
            y=list(range(len(rows))),
            orientation="h",
            marker_color=[
                "#279666"
                if r["influence"] >= settings["high_influence"]
                else "#D7A344"
                if r["influence"] < settings["low_influence"]
                else "#3178D6"
                for r in rows
            ],
            text=[f"{r['influence']:.0f}%" for r in rows],
            textposition="auto",
            customdata=[
                [
                    r["key"],
                    r["name"],
                    r["discussions"],
                    r["conversions"],
                    r["upsells"],
                    r["regular"],
                    r["rejected"],
                    "N/A" if r["accuracy"] is None else f"{r['accuracy']:.1f}%",
                    r["assessed"],
                    r["influence_sample"],
                ]
                for r in rows
            ],
            hovertemplate="%{customdata[1]}<br>Influence: %{x:.1f}%<br>Discussed: %{customdata[2]}<br>Conversions: %{customdata[3]} · Upsells: %{customdata[4]}<br>Regular purchases: %{customdata[5]} · Rejected: %{customdata[6]}<br>Communication accuracy: %{customdata[7]} (%{customdata[8]} assessed)<br>%{customdata[9]} known-influence records<extra></extra>",
        )
    )
    zero = [(index, row) for index, row in enumerate(rows) if row["influence"] == 0]
    if zero:
        fig.add_trace(
            go.Scatter(
                x=[0 for _ in zero],
                y=[index for index, _ in zero],
                mode="markers",
                marker=dict(size=12, color="#D7A344", symbol="diamond"),
                cliponaxis=False,
                customdata=[[row["key"], row["name"], row["influence_sample"]] for _, row in zero],
                hovertemplate="%{customdata[1]}<br>Influence: 0%<br>%{customdata[2]} known-influence records<extra></extra>",
            )
        )
        for index, _row in zero:
            fig.add_annotation(
                x=2, y=index, text="0%", showarrow=False, xanchor="left", font=dict(size=11, color="#976C1B")
            )
    fig.update_yaxes(tickvals=list(range(len(rows))), ticktext=[r["name"][:30] for r in rows])
    fig.update_xaxes(range=[0, 100], ticksuffix="%", gridcolor="#E5EBF4")

    def selected():
        points = st.session_state["scheme_effectiveness_plot"]["selection"]["points"]
        if points:
            open_detail(points[0]["customdata"][0])

    plot(fig, "scheme_effectiveness_plot", on_select=selected, selection_mode="points")
    st.caption("Ranked by reported purchase influence; unknown influence is excluded from the denominator.")


def influence_trend(rows):
    valid = [r for r in rows if r["rate"] is not None]
    if valid:
        latest = valid[-1]
        st.markdown(
            f'<div class="bm-scheme-latest">Latest assessable rate <strong>{latest["rate"]:.1f}%</strong><small>{escape(latest["date"])} · {latest["assessed"]:g} records</small></div>',
            unsafe_allow_html=True,
        )
    if len(valid) < 2:
        st.info("At least two periods with sufficient known-influence samples are needed for a trend.")
        return
    fig = go.Figure(
        go.Scatter(
            x=[r["date"] for r in rows],
            y=[r["rate"] for r in rows],
            mode="lines+markers",
            line=dict(color="#1768EF", width=2.5),
            marker=dict(size=7, color="white", line=dict(color="#1768EF", width=2)),
            fill="tozeroy",
            fillcolor="rgba(36,117,242,.12)",
            connectgaps=False,
            customdata=[[r["assessed"], r["influenced"]] for r in rows],
            hovertemplate="%{x}<br>Influence: %{y:.1f}%<br>%{customdata[1]} influenced / %{customdata[0]} known-influence records<extra></extra>",
        )
    )
    fig.update_yaxes(range=[0, 100], ticksuffix="%", gridcolor="#E5EBF4")
    fig.update_xaxes(
        type="category",
        tickvals=[r["date"] for r in rows],
        ticktext=[datetime.fromisoformat(r["date"]).strftime("%d %b") for r in rows],
    )
    plot(fig, "scheme_influence_trend")


def salesperson_performance(rows):
    if not rows:
        st.info("No salesperson scheme discussions in this selection.")
        return
    rows = sorted(rows, key=lambda r: (r["influence"] is None, -(r["influence"] or 0),
                                      -r["discussions"], r["name"].casefold()))

    def percent(value):
        return f"{value:.1f}".removesuffix(".0") + "%" if value is not None else "N/A"

    body = []
    for row in rows:
        body.append(
            f'<tr><th scope="row">{escape(row["name"])}</th>'
            f'<td>{row["discussions"]}</td><td>{row["influenced"]}</td>'
            f'<td title="Based on {row["influence_sample"]:g} discussions with known influence">'
            f'<strong>{percent(row["influence"])}</strong></td>'
            f'<td title="Based on {row["accuracy_sample"]:g} eligible discussions with assessable accuracy">'
            f'{percent(row["accuracy"])}</td></tr>'
        )
    st.markdown(
        '<div class="bm-scheme-people-table"><table aria-label="Salesperson Scheme Performance"><thead><tr>'
        '<th scope="col">Salesperson</th>'
        '<th scope="col" title="Number of scheme discussions">Discussions</th>'
        '<th scope="col" title="Scheme-driven conversions and upsells">Influenced<br>purchases</th>'
        '<th scope="col" title="Influenced purchases divided by discussions with known influence">Influence<br>rate</th>'
        '<th scope="col" title="Correctly communicated offers among eligible discussions with assessable accuracy">'
        'Communication<br>accuracy</th></tr></thead><tbody>' + "".join(body) + '</tbody></table></div>',
        unsafe_allow_html=True,
    )


@st.dialog("Scheme intelligence details", width="large")
def details(params, revision, scheme="", mode="performance", gap=""):
    query = {**params, **({"scheme": scheme} if scheme else {})}
    if mode == "gaps":
        gap = st.selectbox("Communication gap", list(GAPS), index=list(GAPS).index(gap), format_func=GAPS.get)
    if gap:
        query["scheme_gap"] = gap
    data = ui.cached("/analytics/schemes", query, revision, str(organization_id()))
    d = data["datasets"]
    choices = {r["key"]: r["name"] for r in d["scheme_choices"]}
    if not scheme:
        if mode == "performance":
            st.dataframe(
                [
                    {
                        "Scheme": r["name"],
                        "Discussed": r["discussions"],
                        "Influence %": r["influence"],
                        "Known influence sample": r["influence_sample"],
                        "Accuracy %": r["accuracy"],
                        "Accuracy sample": r["assessed"],
                        "Unmatched catalogue reference": r["unmatched"],
                    }
                    for r in d["scheme_performance"]
                ],
                hide_index=True,
                use_container_width=True,
            )
        if st.session_state.get("scheme:detail_selection", "") not in [""] + list(choices):
            st.session_state["scheme:detail_selection"] = ""
        chosen = st.selectbox(
            "Promotion",
            [""] + list(choices),
            format_func=lambda v: choices.get(v, "All schemes"),
            key="scheme:detail_selection",
        )
        if chosen:
            query["scheme"] = chosen
            data = ui.cached("/analytics/schemes", query, revision, str(organization_id()))
            d = data["datasets"]
    else:
        st.subheader(choices.get(scheme, "Selected promotion"))
    ui.kpis(data["metrics"], ["schemes_discussed", "scheme_accuracy", "influenced", "scheme_influence"])
    if mode == "recommendations":
        if not d["scheme_recommendations"]:
            st.caption("No recommendations meet the evidence threshold in this selection.")
        for row in d["scheme_recommendations"]:
            st.write(f"**{row['title']}**")
            st.write(row["description"])
            st.write(row["recommendation"])
    views = [
        "Scheme overview",
        "Purchase influence",
        "Communication review",
        "Missed eligible opportunities",
        "Salesperson comparison",
        "Territory comparison",
        "Supporting conversations",
    ]
    view = st.selectbox("Explore", views, index=4 if mode == "salespeople" else 3 if gap == "missed" else 2 if mode == "gaps" else 0)
    if view == "Purchase influence":
        ui.bars(d["scheme_influence_details"], "count", "scheme_detail_influence")
    elif view == "Communication review":
        ui.bars(d["scheme_accuracy_details"], "count", "scheme_detail_accuracy")
        st.caption(
            "Not assessable is distinct from correctly or incorrectly communicated. Accuracy excludes unknown or ineligible offers."
        )
    elif view in {"Salesperson comparison", "Territory comparison"}:
        rows = d["scheme_people" if view == "Salesperson comparison" else "scheme_territories"]
        st.dataframe(
            [
                {
                    "Salesperson" if view == "Salesperson comparison" else "Territory": r["name"],
                    "Discussed": r["discussions"],
                    "Influenced purchases": r["influenced"],
                    "Influence %": r["influence"],
                    "Influence sample": r["influence_sample"],
                    "Accuracy %": r["accuracy"],
                    "Accuracy sample": r["accuracy_sample"],
                }
                for r in rows
            ],
            hide_index=True,
            use_container_width=True,
        )
    topic = (
        "conversations"
        if view == "Supporting conversations"
        else "missed_schemes"
        if view == "Missed eligible opportunities"
        else "schemes"
    )
    page = st.number_input("Supporting record page", min_value=1, step=1)
    path = "/analytics/sessions" if topic == "conversations" else "/analytics/details/" + topic
    payload = ui.cached(path, {**query, "page": page}, revision, str(organization_id()))
    rows = payload["rows"] if topic == "conversations" else payload
    if not rows:
        st.caption("No matching stored records on this page.")
    for index, row in enumerate(rows):
        item = row.get("item", {})
        name = item.get("scheme_name") or row.get("catalogue_scheme_name") or "Approved promotion"
        with st.expander(f"{row['day']} · {row['store']} · {name}"):
            if row.get("related_products"):
                st.write("**Associated products**")
                st.write(", ".join(row["related_products"]))
            for field in (
                "scheme_type",
                "communicated_terms",
                "approved_terms",
                "promotional_benefit",
                "accuracy",
                "eligibility_status",
                "purchase_influence",
                "retailer_response",
                "reason",
            ):
                if item.get(field) is not None:
                    st.write(f"**{field.replace('_', ' ').title()}**")
                    st.write(item[field])
            st.caption(row["salesperson"] + " · " + row["territory"])
            if st.button("Open stored visit report", key=f"scheme_report_{index}"):
                st.session_state["scheme:report"] = (row["session_id"], row["run_id"])
                st.rerun(scope="app")


def render(data, params, revision):
    kpis(data)
    d = data["datasets"]
    for kinds in (("effectiveness", "trend"), ("salespeople", "insights")):
        columns = st.columns(2, gap="medium")
        for column, kind in zip(columns, kinds, strict=True):
            with column, st.container(border=True, key="scheme_card_" + kind):
                if kind == "effectiveness":
                    heading(
                        "Scheme Effectiveness", "Reported purchase influence for the top schemes", "trophy"
                    )
                    effectiveness(d["scheme_ranked"], d["scheme_policy"][0])
                    st.button(
                        "View detailed scheme performance →",
                        key="scheme_view_performance",
                        type="tertiary",
                        on_click=open_detail,
                    )
                elif kind == "trend":
                    heading(
                        "Scheme Influence Over Time",
                        "Share of assessed scheme records influencing decisions",
                        "bars",
                    )
                    influence_trend(d["scheme_trend"])
                elif kind == "salespeople":
                    heading(
                        "Salesperson Scheme Performance",
                        "Scheme discussions, purchase influence and communication accuracy",
                        "people",
                    )
                    salesperson_performance(d["scheme_people"])
                    st.button(
                        "View salesperson scheme details →",
                        key="scheme_view_salespeople",
                        type="tertiary",
                        on_click=open_detail,
                        args=("", "salespeople"),
                    )
                else:
                    low_performers = any(row["action"] == "Improve" for row in d["scheme_actions"])
                    threshold = d["scheme_policy"][0]["low_influence"]
                    heading(
                        "Lowest-performing Schemes" if low_performers else "Scheme Insights & Actions",
                        f"Lowest influence first · Below {threshold:g}% reported purchase influence"
                        if low_performers
                        else "Key takeaways and recommended management actions",
                        "bulb",
                    )
                    if not d["scheme_actions"]:
                        st.info("No scheme insights meet the evidence threshold in this period.")
                    for index, row in enumerate(d["scheme_actions"]):
                        if row["action"] == "Improve":
                            influence = row["influence"]
                            markup = (
                                '<div class="bm-scheme-insight bm-scheme-insight-low">'
                                '<div class="bm-scheme-low-header">'
                                f'<span class="bm-scheme-rank">#{index + 1}'
                                f'{" · Lowest influence" if index == 0 else ""}</span>'
                                '<span class="bm-scheme-low-badge">Low influence</span></div>'
                                f'<strong>{escape(row["scheme_name"])}</strong>'
                                '<div class="bm-scheme-low-metric">'
                                f'<b>{influence:.1f}%</b><span>reported purchase influence</span></div>'
                                '<div class="bm-scheme-influence-track" aria-hidden="true">'
                                f'<span style="width:{max(0, min(100, influence)):.1f}%"></span></div></div>'
                            )
                        else:
                            markup = (
                                f'<div class="bm-scheme-insight"><span class="bm-scheme-action">{escape(row["action"])}</span><strong>{escape(row["title"])}</strong><p>{escape(row["description"])}</p><p>{escape(row["recommendation"])}</p></div>'
                            )
                        ui.insight_card(
                            markup,
                            key=f"scheme_insight_{index}",
                            title=row["title"],
                            on_click=open_detail,
                            args=(row["scheme"], "gaps" if row["gap"] else "performance", row["gap"]),
                        )
                    st.button(
                        "View scheme recommendations →",
                        key="scheme_view_recommendations",
                        type="tertiary",
                        on_click=open_detail,
                        args=("", "recommendations"),
                    )
    pending = st.session_state.pop("scheme:detail", None)
    report = st.session_state.pop("scheme:report", None)
    if report:
        from frontend.views.analytics_dashboard import report_dialog

        report_dialog(*report)
    elif pending:
        details(params, revision, **pending)

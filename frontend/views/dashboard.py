from html import escape

import streamlit as st

from frontend.components.design import section, title
from frontend.services import api

# ── Criterion display names ───────────────────────────────────────────────────

_CRITERION_LABELS = {
    "needs_discovery":               "Needs Discovery",
    "product_knowledge":             "Product Knowledge",
    "scheme_explanation":            "Scheme Explanation",
    "value_profitability":           "Value & Profitability",
    "objection_handling":            "Objection Handling",
    "upselling_cross_selling":       "Upselling / Cross-sell",
    "closing":                       "Closing",
    "relationship_building":         "Relationship Building",
    "product_knowledge_positioning": "Product Knowledge",
    "value_profitability_communication": "Value & Profitability",
}

def _crit_label(cid):
    return _CRITERION_LABELS.get(cid, cid.replace("_", " ").title())


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fmt_score(v):
    return "—" if v is None else f"{v:.1f}"


def _score_color(v):
    if v is None:
        return "#DCE3EE", "#52607A"
    if v >= 7:
        return "#E3F5EE", "#0B5C41"
    if v >= 5:
        return "#FFF3DF", "#8B4B12"
    return "#FFEAEA", "#B84242"


def _outcome_label(key):
    return {
        "positive_outcome": "Positive",
        "negative_outcome": "Negative",
        "neutral_outcome":  "Neutral",
        "unknown":          "Unknown",
    }.get(key, key.replace("_", " ").title())


def _outcome_color(key):
    return {
        "positive_outcome": "#16A36A",
        "negative_outcome": "#E03E3E",
        "neutral_outcome":  "#F5821F",
    }.get(key, "#8A99B5")


# ── Filter bar ────────────────────────────────────────────────────────────────

_PERIOD_OPTIONS = [
    ("1 Week",  7),
    ("1 Month", 30),
    ("1 Year",  365),
]

def _filter_bar(salespersons):
    name_col, period_col, refresh_col = st.columns([5, 3, 2])
    with name_col:
        selected_persons = st.multiselect(
            "Salesperson",
            options=salespersons,
            default=[],
            placeholder="All salespersons",
            key="dash:persons",
        )
    with period_col:
        period_label = st.selectbox(
            "Period",
            options=[p[0] for p in _PERIOD_OPTIONS],
            index=2,
            key="dash:period",
        )
    with refresh_col:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        refresh = st.button("Refresh", key="dash:refresh", use_container_width=True)

    days = dict(_PERIOD_OPTIONS)[period_label]
    return selected_persons, days, refresh


# ── KPI cards ─────────────────────────────────────────────────────────────────

def _kpi_cards(data):
    total      = data["total_sessions"]
    avg        = data["avg_score"]
    top        = data["top_performer"] or "—"
    pos_rate   = data["positive_rate"]
    acc_rate   = data["acceptance_rate"]
    discussed  = data["total_discussed"]
    accepted   = data["total_accepted"]

    bg_sc, fg_sc = _score_color(avg)
    avg_disp = (_fmt_score(avg) + " / 10") if avg is not None else "—"
    bg_acc = "#E3F5EE" if acc_rate >= 50 else "#FFF3DF"
    fg_acc = "#0B5C41" if acc_rate >= 50 else "#8B4B12"
    bg_pos = "#E3F5EE" if pos_rate >= 60 else "#FFF8EC"
    fg_pos = "#0B5C41" if pos_rate >= 60 else "#8B4B12"

    cards = [
        ("📋", "Sessions Analyzed",        str(total),      "#EAF1FF", "#0B3FCC"),
        ("⭐", "Avg. Overall Score",        avg_disp,        bg_sc,     fg_sc),
        ("🏆", "Top Performer",             escape(top),     "#F0FBF4", "#0B5C41"),
        ("✅", "Positive Outcome Rate",     f"{pos_rate}%",  bg_pos,    fg_pos),
        ("📦", "Product Acceptance Rate",   f"{acc_rate}%\n({accepted}/{discussed})", bg_acc, fg_acc),
    ]

    html = '<div class="bm-dash-kpi-row">'
    for icon, label, value, bg_c, fg_c in cards:
        html += (
            f'<div class="bm-dash-kpi-card" style="background:{bg_c}">'
            f'<div class="bm-dash-kpi-icon">{icon}</div>'
            f'<div><div class="bm-dash-kpi-label">{escape(label)}</div>'
            f'<div class="bm-dash-kpi-value" style="color:{fg_c}">{value}</div></div>'
            f'</div>'
        )
    html += '</div>'
    st.markdown(html, unsafe_allow_html=True)


# ── Visit outcome bar ─────────────────────────────────────────────────────────

def _outcome_bar(outcome_distribution):
    total = sum(outcome_distribution.values())
    if not total:
        st.info("No outcome data yet.")
        return

    segs = legend = ""
    for key, count in sorted(outcome_distribution.items(), key=lambda x: -x[1]):
        pct   = count / total * 100
        color = _outcome_color(key)
        label = _outcome_label(key)
        segs   += f'<span style="flex:{pct:.1f} 1 0;background:{color}" title="{label}: {count}"></span>'
        legend += (
            f'<span class="bm-dash-legend-item">'
            f'<i style="background:{color}"></i>'
            f'{escape(label)} — {count} ({round(pct)}%)'
            f'</span>'
        )

    st.markdown(
        f'<div class="bm-dash-outcome-bar">{segs}</div>'
        f'<div class="bm-dash-legend">{legend}</div>',
        unsafe_allow_html=True,
    )


# ── Score trend ───────────────────────────────────────────────────────────────

def _trend_chart(trend):
    scored = [t for t in trend if t["avg_score"] is not None]
    if not scored:
        st.info("No scored sessions yet.")
        return
    import pandas as pd
    df = pd.DataFrame(scored).set_index("date")[["avg_score"]]
    df.columns = ["Avg Score"]
    st.line_chart(df, use_container_width=True)


# ── Criterion heatmap ─────────────────────────────────────────────────────────

def _criterion_heatmap(leaderboard, criterion_ids):
    if not criterion_ids or not leaderboard:
        st.info("Criterion score data not available yet.")
        return

    crit_labels = [_crit_label(c) for c in criterion_ids]

    # Header
    name_w = 2.5
    crit_w = 1.3
    head_spans = f'<span style="flex:{name_w} 1 0;min-width:0">Salesperson</span>'
    head_spans += "".join(
        f'<span style="flex:{crit_w} 1 0;min-width:0;text-align:center">{escape(l)}</span>'
        for l in crit_labels
    )

    rows_html = []
    for row in leaderboard:
        name   = row["salesperson"]
        cscores = row.get("criterion_scores", {})
        spans  = f'<span style="flex:{name_w} 1 0;min-width:0">{escape(name)}</span>'
        for cid in criterion_ids:
            v = cscores.get(cid)
            bg, fg = _score_color(v)
            cell_txt = _fmt_score(v)
            spans += (
                f'<span style="flex:{crit_w} 1 0;min-width:0;text-align:center">'
                f'<span class="bm-dash-score-pill" style="background:{bg};color:{fg}">{cell_txt}</span>'
                f'</span>'
            )
        rows_html.append(f'<div class="bm-dash-row">{spans}</div>')

    st.markdown(
        f'<div class="bm-dash-table bm-dash-heatmap">'
        f'<div class="bm-dash-row bm-dash-head">{head_spans}</div>'
        f'{"".join(rows_html)}'
        f'</div>',
        unsafe_allow_html=True,
    )


# ── Leaderboard table ─────────────────────────────────────────────────────────

def _leaderboard(rows):
    if not rows:
        st.info("No completed sessions yet.")
        return

    cols = ["Salesperson", "Sessions", "Avg Score", "Acceptance %", "Positive", "Negative", "Avg Duration"]
    ws   = [2.5, 1, 1.2, 1.3, 1, 1, 1.5]

    head = "".join(
        f'<span style="flex:{w} 1 0;min-width:0">{escape(c)}</span>'
        for c, w in zip(cols, ws)
    )

    rows_html = []
    for r in rows:
        bg, fg = _score_color(r["avg_score"])
        score_html = (
            f'<span class="bm-dash-score-pill" style="background:{bg};color:{fg}">'
            f'{_fmt_score(r["avg_score"])}'
            f'</span>'
        )
        acc = r["acceptance_rate"]
        bg_a = "#E3F5EE" if acc >= 50 else "#FFF3DF"
        fg_a = "#0B5C41" if acc >= 50 else "#8B4B12"
        pos = r["positive_outcomes"]
        neg = r["negative_outcomes"]

        cells = [
            escape(r["salesperson"]),
            str(r["sessions"]),
            score_html,
            f'<span class="bm-dash-score-pill" style="background:{bg_a};color:{fg_a}">{acc}%</span>',
            f'<span class="bm-dash-mini-pill green">{pos}</span>' if pos else "—",
            f'<span class="bm-dash-mini-pill red">{neg}</span>' if neg else "—",
            f'{r["avg_duration_min"]} min',
        ]
        spans = "".join(
            f'<span style="flex:{w} 1 0;min-width:0">{v}</span>'
            for v, w in zip(cells, ws)
        )
        rows_html.append(f'<div class="bm-dash-row">{spans}</div>')

    st.markdown(
        f'<div class="bm-dash-table">'
        f'<div class="bm-dash-row bm-dash-head">{head}</div>'
        f'{"".join(rows_html)}'
        f'</div>',
        unsafe_allow_html=True,
    )


# ── Entry point ───────────────────────────────────────────────────────────────

def render():
    title("Dashboards", "Visual overviews of sales performance and team activity.")

    # Initial load to populate salesperson list
    if "dash:salespersons" not in st.session_state:
        try:
            seed = api.get("/dashboard", params={"days": 365})
            st.session_state["dash:salespersons"] = seed.get("salespersons", [])
        except api.APIError:
            st.session_state["dash:salespersons"] = []

    all_persons = st.session_state.get("dash:salespersons", [])
    selected_persons, days, refresh = _filter_bar(all_persons)

    sp_key = ",".join(sorted(selected_persons))
    cache_key = f"dash_data_{days}_{sp_key}"

    if refresh or cache_key not in st.session_state:
        try:
            params = {"days": days}
            if selected_persons:
                params["salesperson"] = ",".join(selected_persons)
            st.session_state[cache_key] = api.get("/dashboard", params=params)
            # Refresh salesperson list too
            st.session_state["dash:salespersons"] = st.session_state[cache_key].get("salespersons", all_persons)
        except api.APIError as err:
            st.error(str(err))
            return

    data = st.session_state.get(cache_key)
    if not data:
        st.info("No dashboard data available.")
        return

    _kpi_cards(data)

    left, right = st.columns([3, 2])
    with left:
        section("Score Trend", "Average analysis score per day over the selected period.")
        _trend_chart(data["trend"])
    with right:
        section("Visit Outcomes", "Distribution of visit outcomes across all analyzed sessions.")
        _outcome_bar(data["outcome_distribution"])

    section("Skill Scores by Salesperson",
            "Average AI-evaluated score per evaluation criterion — green ≥ 7, amber 5–7, red < 5.")
    _criterion_heatmap(data["leaderboard"], data.get("criterion_ids", []))

    section("Salesperson Leaderboard", "Overall performance ranked by average score.")
    _leaderboard(data["leaderboard"])

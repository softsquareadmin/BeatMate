from html import escape

import streamlit as st

from frontend.components.design import section, title
from frontend.services import api


# ── Formatting helpers ────────────────────────────────────────────────────────

def _fmt_mins(seconds):
    if seconds is None:
        return "—"
    return f"{seconds / 60:.1f} min"


def _fmt_mb(b):
    if b is None:
        return "—"
    return f"{b / 1_048_576:.1f} MB"


def _status_pill(status):
    if status == "completed":
        return '<span class="bm-usage-pill bm-usage-pill-ok">Completed</span>'
    if status == "failed":
        return '<span class="bm-usage-pill bm-usage-pill-err">Failed</span>'
    return f'<span class="bm-usage-pill">{escape(status or "—")}</span>'


# ── Quota meter ───────────────────────────────────────────────────────────────

def _quota_meter(quota, consumed, remaining, pct):
    if pct >= 90:
        bar_color, label_color, bg_color = "#B84242", "#B84242", "#FFF0F0"
    elif pct >= 70:
        bar_color, label_color, bg_color = "#9A630C", "#9A630C", "#FFF8EC"
    else:
        bar_color, label_color, bg_color = "#1D5BFF", "#0B2545", "#F0F5FF"

    bar_w = max(0, min(100, pct))
    st.markdown(
        f'<div class="bm-quota-card" style="background:{bg_color}">'
        f'<div class="bm-quota-top">'
        f'<div class="bm-quota-label">'
        f'<span class="bm-quota-value" style="color:{label_color}">{consumed:.1f} min</span>'
        f'<span class="bm-quota-sub">consumed of {quota:.0f} min purchased</span>'
        f'</div>'
        f'<div class="bm-quota-right">'
        f'<span class="bm-quota-rem-value" style="color:{label_color}">{remaining:.1f} min</span>'
        f'<span class="bm-quota-sub">remaining</span>'
        f'</div></div>'
        f'<div class="bm-quota-track">'
        f'<div class="bm-quota-fill" style="width:{bar_w}%;background:{bar_color}"></div>'
        f'</div>'
        f'<div class="bm-quota-pct" style="color:{label_color}">{pct:.1f}% used</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


# ── KPI row ───────────────────────────────────────────────────────────────────

def _svg(name):
    paths = {
        "mic":   '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8"/>',
        "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
        "check": '<path d="m5 12 4 4L19 6"/>',
    }
    return (
        f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{paths[name]}</svg>'
    )


def _kpi_row(data):
    metrics = [
        ("mic",   "Recordings Processed", f'{data["completed_sessions"]} / {data["total_sessions"]}', "blue"),
        ("clock", "Minutes Consumed",     f'{data["consumed_minutes"]:.1f} min', "navy"),
        ("check", "Minutes Remaining",    f'{data["remaining_minutes"]:.1f} min', "blue"),
    ]
    cards = "".join(
        f'<div class="bm-home-stat">'
        f'<span class="bm-home-icon {tone}">{_svg(icon)}</span>'
        f'<div><span>{label}</span><strong>{value}</strong></div></div>'
        for icon, label, value, tone in metrics
    )
    st.markdown(f'<div class="bm-home-summary bm-kpi-3col">{cards}</div>', unsafe_allow_html=True)


# ── Per-upload table ──────────────────────────────────────────────────────────

def _sessions_table(sessions):
    cols = ["Session", "Salesperson", "Store", "Date", "Recording", "File size", "Status"]
    ws   = [4,          2,             2,       2,      2,            2,           2]
    head_spans = "".join(
        f'<span style="flex:{w} 1 0;min-width:0">{escape(c)}</span>'
        for c, w in zip(cols, ws)
    )
    rows_html = []
    for r in sessions:
        date_str = str(r.get("created_at", ""))[:10]
        cells = [
            escape(r.get("session_name") or "—"),
            escape(r.get("salesperson") or "—"),
            escape(r.get("store") or "—"),
            escape(date_str),
            escape(_fmt_mins(r.get("duration_seconds"))),
            escape(_fmt_mb(r.get("size_bytes"))),
            "",  # status pill injected raw
        ]
        spans = []
        for i, (cell, w) in enumerate(zip(cells, ws)):
            inner = _status_pill(r.get("status")) if i == 6 else cell
            spans.append(f'<span style="flex:{w} 1 0;min-width:0">{inner}</span>')
        rows_html.append(f'<div class="bm-usage-row">{"".join(spans)}</div>')

    st.markdown(
        f'<div class="bm-usage-table bm-usage-scroll">'
        f'<div class="bm-usage-row bm-usage-head">{head_spans}</div>'
        f'{"".join(rows_html)}</div>',
        unsafe_allow_html=True,
    )


# ── Daily trend table ─────────────────────────────────────────────────────────

def _daily_table(by_date):
    cols = ["Date", "Sessions", "Minutes processed", "Cumulative (min)"]
    ws   = [2,       1.5,        3,                   3]
    head_spans = "".join(
        f'<span style="flex:{w} 1 0;min-width:0">{escape(c)}</span>'
        for c, w in zip(cols, ws)
    )
    cumulative = 0.0
    rows_html = []
    for r in reversed(by_date):
        mins = (r.get("duration_seconds") or 0) / 60
        cumulative += mins
        rows_html.insert(
            0,
            f'<div class="bm-usage-row">'
            f'<span style="flex:{ws[0]} 1 0;min-width:0">{escape(str(r.get("date", "—")))}</span>'
            f'<span style="flex:{ws[1]} 1 0;min-width:0">{escape(str(r.get("sessions", 0)))}</span>'
            f'<span style="flex:{ws[2]} 1 0;min-width:0">{escape(f"{mins:.1f} min")}</span>'
            f'<span style="flex:{ws[3]} 1 0;min-width:0">{escape(f"{cumulative:.1f} min")}</span>'
            f'</div>',
        )

    st.markdown(
        f'<div class="bm-usage-table">'
        f'<div class="bm-usage-row bm-usage-head">{head_spans}</div>'
        f'{"".join(rows_html)}</div>',
        unsafe_allow_html=True,
    )





# ── Entry point ───────────────────────────────────────────────────────────────

def render():
    title("Usage", "Recording minutes consumed and quota remaining.")

    _, refresh_col = st.columns([10, 2])
    with refresh_col:
        refresh = st.button("Refresh", key="usage:refresh", use_container_width=True)

    cache_key = "usage_data_v2"
    if refresh or cache_key not in st.session_state:
        try:
            st.session_state[cache_key] = api.get("/usage")
        except api.APIError as err:
            st.error(str(err))
            return

    data = st.session_state.get(cache_key)
    if not data:
        st.info("No usage data found.")
        return

    _quota_meter(
        data["quota_minutes"],
        data["consumed_minutes"],
        data["remaining_minutes"],
        data["pct_used"],
    )

    _kpi_row(data)

    section("Per-upload breakdown",
            "Every recording uploaded — duration, file size and processing status.")
    if data["sessions"]:
        _sessions_table(data["sessions"])
    else:
        st.info("No recordings uploaded yet.")

    section("Daily trend",
            "Minutes processed per day (completed sessions only), with running cumulative total.")
    if data["by_date"]:
        _daily_table(data["by_date"])
    else:
        st.info("No daily data yet.")

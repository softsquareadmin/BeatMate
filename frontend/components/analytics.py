"""Responsive analytics primitives. Charts and exports use identical stored data."""

import csv
import io
from html import escape

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from backend.app.services.knowledge import csv_safe

COLORS = {
    "accepted": "#25866A",
    "successful": "#25866A",
    "resolved": "#25866A",
    "matched": "#25866A",
    "rejected": "#C75B5B",
    "unresolved": "#C75B5B",
    "mismatch": "#C75B5B",
    "deferred": "#D79A3B",
    "partially_resolved": "#D79A3B",
    "partial_commitment": "#D79A3B",
    "verbal_order_commitment": "#25866A",
    "unknown": "#A0AABB",
    "not_assessable": "#A0AABB",
}


def insight_card(markup, *, key, title, on_click, args=()):
    """Keep the native review button inside the insight, beside its status."""
    with st.container(key=f"insight_review_{key}"):
        st.markdown(f'<div class="bm-insight-review-content">{markup}</div>', unsafe_allow_html=True)
        st.button(
            "→",
            key=key,
            type="tertiary",
            help=f"Review insight: {title}",
            on_click=on_click,
            args=args,
        )


@st.cache_data(ttl=300, max_entries=128, show_spinner=False)
def cached(path, params, revision, organization):
    if revision.startswith("demo:"):
        from backend.app.services.demo_analytics import request

        return request(path, params)
    from frontend.services import api

    return api.get(path, params=params)


def kpis(metrics, keys):
    cards = []
    for key in keys:
        metric = metrics.get(key)
        if not metric:
            continue
        value = metric["value"]
        display = "N/A" if value is None else f"{value:,.1f}".removesuffix(".0") + metric.get("unit", "")
        denominator = metric.get("denominator")
        sample = (
            f"Assessed sample: {denominator:g}"
            if denominator is not None
            else "Stored conversation intelligence"
        )
        delta = metric.get("delta")
        comparison = (
            f"<span>{delta:+.1f}{' pp' if metric.get('unit') == '%' else ''} vs previous period</span>"
            if delta is not None
            else ""
        )
        cards.append(
            f'<article class="bm-analytics-kpi"><small>{escape(metric["label"])}</small><strong>{escape(display)}</strong><p>{escape(sample)}</p>{comparison}</article>'
        )
    st.markdown('<div class="bm-analytics-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


def chart(fig, key):
    fig.update_layout(
        font={"family": "Inter, sans-serif", "size": 12, "color": "#52607A"},
        paper_bgcolor="white",
        plot_bgcolor="white",
        margin={"l": 8, "r": 8, "t": 16, "b": 12},
        legend={"orientation": "h", "y": -0.25},
        height=380,
        colorway=["#4679C5", "#25866A", "#D79A3B", "#8B76B2", "#C75B5B"],
    )
    fig.update_xaxes(automargin=True)
    fig.update_yaxes(automargin=True)
    st.plotly_chart(
        fig, use_container_width=True, key=key, config={"displayModeBar": False, "responsive": True}
    )


def bars(rows, value, key, name="name"):
    rows = [r for r in rows if r.get(value) is not None][:10]
    if not rows:
        st.info("No assessable records in this period. Try broadening the filters.")
        return
    df = pd.DataFrame(rows).iloc[::-1]
    fig = px.bar(
        df,
        x=value,
        y=name,
        orientation="h",
        hover_data=[c for c in ("sample", "conversations") if c in df and c != value],
    )
    fig.update_traces(marker_color="#4679C5")
    chart(fig, key)


def donut(rows, key):
    if not rows:
        st.info("No outcomes available for this period.")
        return
    fig = go.Figure(
        go.Pie(
            labels=[r["name"] for r in rows],
            values=[r["count"] for r in rows],
            hole=0.7,
            marker_colors=[COLORS.get(r.get("key"), "#4679C5") for r in rows],
            textinfo="percent",
            hovertemplate="%{label}: %{value} (%{percent})<extra></extra>",
        )
    )
    fig.add_annotation(text=str(sum(r["count"] for r in rows)), x=0.5, y=0.5, showarrow=False, font_size=26)
    chart(fig, key)


def stacked_products(rows, key):
    if not rows:
        st.info("No assessable product discussions available.")
        return
    fig = go.Figure()
    for outcome in ("accepted", "rejected", "deferred", "discussed_only", "unknown"):
        fig.add_bar(
            name=outcome.replace("_", " ").title(),
            y=[r["name"] for r in rows[:10]][::-1],
            x=[r[outcome] for r in rows[:10]][::-1],
            orientation="h",
            marker_color=COLORS.get(outcome, "#4679C5"),
        )
    fig.update_layout(barmode="stack")
    chart(fig, key)


def line(rows, x, y, series, key):
    valid = [r for r in rows if r.get(y) is not None]
    if not valid:
        st.info("No assessed observations available for a trend.")
        return
    frame = pd.DataFrame(valid).sort_values(x)
    chart(
        px.line(
            frame,
            x=x,
            y=y,
            color=series,
            markers=True,
            hover_data=[c for c in ("assessed", "discussed", "sample") if c in frame],
        ),
        key,
    )


def heatmap(rows, x, y, value, key, maximum=None):
    valid = [r for r in rows if r.get(value) is not None]
    if not valid:
        st.info("No comparable observations available for this matrix.")
        return
    frame = pd.DataFrame(valid)
    if "rubric" in frame:
        frame[y] = frame[y] + " · " + frame["rubric"]
    frame = frame[
        frame[x].isin(frame[x].drop_duplicates().head(15))
        & frame[y].isin(frame[y].drop_duplicates().head(15))
    ]
    matrix = frame.pivot_table(index=y, columns=x, values=value, aggfunc="mean")
    chart(
        px.imshow(
            matrix,
            zmin=0,
            zmax=maximum,
            color_continuous_scale=["#F6E8DE", "#E7EFF8", "#25866A"],
            aspect="auto",
        ),
        key,
    )
    st.caption(
        "Up to 15 rows and columns. Blank cells are unavailable; use the detail table for values and samples."
    )


def csv_bytes(rows):
    if not rows:
        return b""
    fields = list(dict.fromkeys(k for r in rows for k in r))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    writer.writerows({k: csv_safe(str(v)) if v is not None else "" for k, v in r.items()} for r in rows)
    return buffer.getvalue().encode("utf-8-sig")


def table(rows, key, drill=None):
    if not rows:
        st.info("No matching records in the selected period.")
        return
    query = st.text_input("Search this table", key=key + ":search")
    filtered = [r for r in rows if query.casefold() in " ".join(str(v) for v in r.values()).casefold()]
    maximum_page = max(1, (len(filtered) + 24) // 25)
    if st.session_state.get(key + ":page", 1) > maximum_page:
        st.session_state[key + ":page"] = 1
    page = st.number_input(
        "Table page", min_value=1, max_value=maximum_page, step=1, key=key + ":page"
    )
    shown = filtered[(page - 1) * 25 : page * 25]
    st.dataframe(pd.DataFrame(shown), use_container_width=True, hide_index=True)
    st.caption(f"{len(filtered)} matching rows. Swipe horizontally on narrow screens for all columns.")
    st.download_button(
        "Export filtered CSV",
        csv_bytes(filtered),
        file_name=key.replace(":", "-") + ".csv",
        mime="text/csv",
        key=key + ":csv",
    )
    if drill and shown:
        selected = st.selectbox(
            "Investigate a row",
            range(len(shown)),
            format_func=lambda i: str(shown[i].get("name", shown[i].get("criterion", i + 1))),
            key=key + ":row",
        )
        if st.button("View details", key=key + ":details", use_container_width=True):
            drill(shown[selected])

"""Lazy commercial analytics, including touch-friendly filters and drill-down."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.express as px
import streamlit as st

from backend.app.repositories.common import organization_id
from backend.app.services.analytics import policy
from frontend.components import analytics as ui
from frontend.components.design import section, title
from frontend.services import api

SECTIONS = {
    "Overview": "overview",
    "Salesperson Performance": "salespersons",
    "Product Intelligence": "products",
    "Scheme Intelligence": "schemes",
    "Retailer Intelligence": "retailers",
    "Competitor Intelligence": "competitors",
    "Territory Intelligence": "territories",
    "Sales Opportunities": "opportunities",
}


def period(name, today):
    if name == "Today":
        return today, today
    if name == "Last 7 days":
        return today - timedelta(days=6), today
    if name == "This month":
        return today.replace(day=1), today
    if name == "Previous month":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if name == "This quarter":
        return today.replace(month=((today.month - 1) // 3) * 3 + 1, day=1), today
    return today - timedelta(days=29), today


def reset():
    source = st.session_state.get("analytics:data_source", "Live data")
    for key in list(st.session_state):
        if key.startswith("analytics:"):
            del st.session_state[key]
    st.session_state["analytics:data_source"] = source


def change_source():
    reset()
    for key in list(st.session_state):
        if key.startswith(("product:", "retailer:", "salesperson:", "scheme:", "competitor:", "territory:",
                           "product_", "retailer_", "sales_", "scheme_", "competitor_", "territory_", "overview_")):
            del st.session_state[key]


def filter_bar(revision):
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    if revision.startswith("demo:"):
        from backend.app.services.demo_data import DEMO_END

        today = DEMO_END
    with st.container(key="analytics_filters"):
        primary = st.columns([1.1, 1.1, 1.1, 0.55])
        preset = primary[0].selectbox(
            "Reporting period",
            [
                "Last 30 days",
                "Today",
                "Last 7 days",
                "This month",
                "Previous month",
                "This quarter",
                "Custom date range",
            ],
            key="analytics:period",
            label_visibility="collapsed",
        )
        start, end = period(preset, today)
        if preset == "Custom date range":
            dates = primary[0].date_input("Custom date range", value=(start, end), key="analytics:dates")
            if len(dates) != 2:
                st.info("Select both dates.")
                st.stop()
            start, end = dates
        params = {"start": str(start), "end": str(end)}
        options = ui.cached("/analytics/filters", params, revision, str(organization_id()))

        def selector(name, container, collapsed=False):
            labels = (
                dict(options.get("product", [])) if name == "product" else options.get(name + "_labels", {})
            )
            values = [""] + (list(labels) if name == "product" else options.get(name, []))
            key = "analytics:" + name
            if st.session_state.get(key) not in values:
                st.session_state.pop(key, None)
            params[name] = container.selectbox(
                "Assessment rubric" if name == "rubric" else name.title(),
                values,
                format_func=lambda v: (
                    labels.get(v, v)
                    if v
                    else "All " + {"salesperson": "salespersons", "territory": "territories"}.get(name, name)
                ),
                key=key,
                label_visibility="collapsed" if collapsed else "visible",
            )

        selector("salesperson", primary[1], True)
        selector("territory", primary[2], True)
        with primary[3].popover("Filters", use_container_width=True):
            for name in ("store", "configuration", "product", "outcome", "rubric"):
                selector(name, st)
            st.button("Reset filters", on_click=reset, use_container_width=True)
            if st.button("Refresh analytics", use_container_width=True):
                ui.cached.clear()
                st.rerun()
    return params


def drill(params):
    st.session_state["analytics:drill"] = params
    st.session_state["analytics:load_details"] = True
    st.rerun()


@st.dialog("Stored conversation report", width="large")
def report_dialog(session, run):
    from frontend.views.report import render_report

    if st.session_state.get("analytics:data_source") == "Demo data":
        from backend.app.services.demo_analytics import visit_report

        payload, evidence = visit_report(session, run)
        st.info("Synthetic demo conversation. No audio recording or real transaction exists.")
        render_report(session, run, report_only=True, payload=payload, conversation_package=evidence)
    else:
        render_report(session, run, report_only=True)


def supporting(params, revision, section_name):
    with st.expander(
        "Investigate records and conversations", expanded=bool(st.session_state.get("analytics:drill"))
    ):
        extra = st.session_state.get("analytics:drill", {})
        query = {**params, **extra}
        if extra:
            st.caption("Detail filters: " + ", ".join(f"{k}: {v}" for k, v in extra.items()))
            if st.button("Back to all filtered conversations"):
                st.session_state.pop("analytics:drill", None)
                st.rerun()
        if not st.checkbox("Load supporting records", key="analytics:load_details"):
            return
        from backend.app.services.analytics import SECTION_TOPICS

        kind = st.selectbox(
            "Record type",
            ["conversations"] + SECTION_TOPICS[section_name],
            key="analytics:detail_kind:" + section_name,
        )
        page = st.number_input(
            "Supporting page", min_value=1, step=1, key="analytics:detail_page:" + section_name
        )
        path = "/analytics/sessions" if kind == "conversations" else "/analytics/details/" + kind
        payload = ui.cached(path, {**query, "page": page}, revision, str(organization_id()))
        rows = payload["rows"] if kind == "conversations" else payload
        if not rows:
            st.info("No matching stored records. Change filters or return to page 1.")
            return
        total = payload["total"] if kind == "conversations" else rows[0]["total"]
        st.caption(f"Page {page} · Up to 25 records · {total} matching records")
        if kind == "conversations":
            st.dataframe(
                pd.DataFrame(rows).drop(columns=["total"], errors="ignore"),
                use_container_width=True,
                hide_index=True,
            )
        else:
            for r in rows:
                item = r["item"]
                with st.expander(
                    f"{r['day']} · {r['store']} · {item.get('title') or item.get('product_name') or item.get('scheme_name') or item.get('criterion_id') or kind.replace('_', ' ')}"
                ):
                    for k, v in item.items():
                        if v is not None and v != []:
                            st.write(f"**{k.replace('_', ' ').title()}**")
                            st.write(v)
        flat = [{**{k: v for k, v in r.items() if k != "item"}, **r.get("item", {})} for r in rows]
        st.download_button(
            "Export this record page", ui.csv_bytes(flat), file_name="analytics-records.csv", mime="text/csv"
        )
        selected = st.selectbox(
            "Conversation to open",
            range(len(rows)),
            format_func=lambda i: f"{rows[i]['day']} · {rows[i]['store']} · {rows[i]['salesperson']}",
        )
        if st.button("View stored visit report", type="primary", use_container_width=True):
            report_dialog(rows[selected]["session_id"], rows[selected]["run_id"])


def scatter(rows, x, y, size, key, threshold_x, threshold_y):
    valid = [
        r
        for r in rows
        if r.get(x) is not None and r.get(y) is not None and r.get(size, 0) >= policy()["minimum_sample"]
    ]
    if not valid:
        st.info(
            f"At least {policy()['minimum_sample']} observations per entity are needed for this comparison."
        )
        return
    fig = px.scatter(pd.DataFrame(valid), x=x, y=y, size=size, hover_name="name", size_max=44)
    fig.add_vline(x=threshold_x, line_dash="dot", annotation_text=f"Reference {threshold_x:g}")
    fig.add_hline(y=threshold_y, line_dash="dot", annotation_text=f"Reference {threshold_y:g}%")
    fig.update_yaxes(range=[0, 105])
    ui.chart(fig, key)


def render_section(data, params=None, revision=""):
    if data["section"] == "overview":
        from frontend.components.overview import render as render_overview

        render_overview(data)
        return
    if data["section"] == "salespersons":
        from frontend.components.salesperson import render as render_salesperson

        render_salesperson(data, params or {}, revision)
        return
    if data["section"] == "products":
        from frontend.components.products import render as render_products

        render_products(data, params or {}, revision)
        return
    if data["section"] == "schemes":
        from frontend.components.schemes import render as render_schemes

        render_schemes(data, params or {}, revision)
        return
    if data["section"] == "retailers":
        from frontend.components.retailers import render as render_retailers

        render_retailers(data, params or {}, revision)
        return
    if data["section"] == "competitors":
        from frontend.components.competitors import render as render_competitors

        render_competitors(data, params or {}, revision)
        return
    if data["section"] == "territories":
        from frontend.components.territories import render as render_territories

        render_territories(data, params or {}, revision)
        return
    name, d, m = data["section"], data["datasets"], data["metrics"]
    keys = {
        "overview": ["conversations", "score", "commitment", "acceptance", "scheme_accuracy", "unresolved"],
        "salespersons": ["active", "score", "commitment", "objection_resolution"],
        "products": ["distinct_products", "acceptance", "rejected", "deferred"],
        "schemes": ["communicated", "scheme_accuracy", "scheme_influence", "missed"],
        "retailers": ["stores", "concerns", "switching", "commitment"],
        "competitors": ["brands", "mentions", "unresolved", "objection_resolution"],
        "territories": ["territories", "conversations", "commitment", "acceptance"],
        "opportunities": ["upsell", "cross_sell", "recommendations", "actions"],
    }
    ui.kpis(m, keys[name])
    if not data["coverage"]["conversations"]:
        st.info("No analyzed conversations in this period. Broaden the date range or clear filters.")
        return
    if name == "opportunities":
        section(
            "Observed opportunities",
            "Attempted with no known outcome is excluded from success rates. Recommendations remain separate.",
        )
        a, b = st.columns(2)
        with a:
            ui.bars(d["opportunity_types"], "count", "opportunity_types")
        with b:
            ui.donut(d["opportunity_outcomes"], "opportunity_outcomes")
        section(
            "Extracted follow-ups",
            "Passed dates do not prove actions remain undone; completion is not tracked.",
        )
        ui.bars(d["action_types"], "count", "action_types")
    if data["signals"]:
        section(
            "Management priorities",
            "Rules use minimum samples and the previous equal-length reporting period.",
        )
        for i, signal in enumerate(data["signals"]):
            with st.container(border=True):
                st.write(signal["title"])
                st.write(signal["description"])
                st.caption(
                    f"{signal['count']} observations · {data['period']['start']} – {data['period']['end']}"
                )
                if st.button("View supporting conversations", key=f"signal:{i}"):
                    drill(signal["filters"])


def render():
    from frontend.components.overview import TAB_LABELS

    title("Analytics", "")
    with st.container(key="analytics_page"):
        source = st.radio("Data source", ["Live data", "Demo data"], key="analytics:data_source",
                          horizontal=True, on_change=change_source)
        if source == "Demo data":
            from backend.app.services.demo_analytics import request
            from backend.app.services.demo_data import dataset

            data = dataset()
            revision = request("/analytics/version")["version"]
            st.info(
                f"Naga Foods demo · {len(data['visits'])} scripted visits · {data['start_date']} to {data['end_date']}. "
                "Synthetic business patterns; separate from live records. Demo date filters end on 10 December 2026."
            )
            with st.expander("About this demo"):
                for story in data["stories"]:
                    st.write(story)
                st.caption("Prices and competitor mappings are illustrative. Scripts are in English; no audio was generated.")
        else:
            revision = api.get("/analytics/version")["version"]
        params = filter_bar(revision)
        # Migrate a previously selected full section label without losing filters.
        active = st.session_state.get("analytics:section", "Overview")
        if active not in TAB_LABELS:
            section_id = SECTIONS.get(active, "overview")
            st.session_state["analytics:section"] = next(k for k, v in TAB_LABELS.items() if v == section_id)
        tabs = st.tabs(list(TAB_LABELS), key="analytics:section", on_change="rerun")
        for (_label, name), tab in zip(TAB_LABELS.items(), tabs, strict=True):
            if not tab.open:
                continue
            with tab:
                cache_revision = (
                    revision + ":product-intelligence-v1"
                    if name == "products"
                    else revision + ":scheme-intelligence-v1"
                    if name == "schemes"
                    else revision + ":retailer-intelligence-v1"
                    if name == "retailers"
                    else revision + ":competitor-intelligence-v1"
                    if name == "competitors"
                    else revision + ":territory-intelligence-v1"
                    if name == "territories"
                    else revision
                )
                with st.spinner("Loading business intelligence?"):
                    data = ui.cached("/analytics/" + name, params, cache_revision, str(organization_id()))
                render_section(data, params, cache_revision)
                if name in {
                    "overview",
                    "salespersons",
                    "products",
                    "schemes",
                    "retailers",
                    "competitors",
                    "territories",
                }:
                    continue
                c = data["coverage"]
                st.caption(
                    f"{c['structured_v2']} structured ? {c['legacy']} legacy ? {c['unknown_outcomes']} unknown outcomes"
                )
                supporting(params, revision, name)
                with st.expander("Metric definitions and data availability"):
                    for note in data["notes"]:
                        st.write(note)

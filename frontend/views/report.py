import json
import math
from datetime import datetime

import streamlit as st

from frontend.components.report_design import card, empty, expandable_list, insight, note, pill, table, text
from frontend.services import api
from frontend.views.legacy_report import render_legacy_report


def cached_report(session_id, run_id):
    key = "report_payload:" + run_id
    if key not in st.session_state:
        st.session_state[key] = api.get(f"/sessions/{session_id}/runs/{run_id}/report")
    return st.session_state[key]


def _date(value):
    try:
        return datetime.fromisoformat(value).strftime("%d %b %Y")
    except (ValueError, TypeError):
        return value or "Unknown"


def _duration(value):
    if value is None:
        return "Unknown"
    minutes, seconds = divmod(round(value), 60)
    return f"{minutes}m {seconds:02d}s"


def _actions(items, key):
    def render(item):
        metadata = " · ".join(
            v
            for v in (
                "Owner: " + item["owner"] if item.get("owner") else None,
                "Due: " + item["due_date"] if item.get("due_date") else None,
            )
            if v
        )
        insight(item["title"], item["description"], metadata or None)

    expandable_list(items, key, render, "No commitments or follow-ups identified.")


def _opportunities(items, key, message):
    expandable_list(
        items,
        key,
        lambda item: insight(
            item["product_label"], item["description"], item["type_label"] + " · " + item["status_label"]
        ),
        message,
    )


def _overview(p, key):
    st.subheader("Visit overview")
    left, right = st.columns([1.5, 1])
    with left, card("Executive summary", key + "summary"):
        st.write(p["overview"]["summary"])
        wins, concerns = st.columns(2)
        with wins:
            st.markdown("**Key wins**")
            for value in p["overview"]["key_wins"]:
                insight(value, "")
            if not p["overview"]["key_wins"]:
                empty("No key wins identified.")
        with concerns:
            st.markdown("**Areas of concern**")
            for value in p["overview"]["concerns"]:
                insight(value, "")
            if not p["overview"]["concerns"]:
                empty("No concerns identified.")
    with right, card("Visit at a glance", key + "glance", "Product outcomes"):
        distribution = p["overview"]["distribution"] or {}
        total = sum(distribution.values())
        colors = {
            "accepted": "#32966A",
            "rejected": "#D86464",
            "deferred": "#D49A32",
            "discussed_only": "#6598d6",
            "unknown": "#a4adbb",
        }
        if total:
            segments = "".join(
                f'<span style="width:{100 * count / total}%;background:{colors[outcome]}"></span>'
                for outcome, count in distribution.items()
                if count
            )
            legend = "".join(
                f'<span><i style="background:{colors[outcome]}"></i>{text(outcome.replace("_", " ").capitalize())} {count}</span>'
                for outcome, count in distribution.items()
                if count
            )
            st.markdown(
                f'<div class="bm-report-distribution">{segments}</div><div class="bm-report-legend">{legend}</div>',
                unsafe_allow_html=True,
            )
        else:
            empty("No product outcomes available.")
        note("Outcomes describe the conversation. Verbal commitments do not establish order fulfilment.")
    left, right = st.columns(2)
    with left, card("Top follow-up priorities", key + "priorities"):
        _actions(p["overview"]["follow_up_priorities"], key + "priorities")
    with right, card("Coaching focus", key + "focus", "Lowest assessed criteria"):
        for item in p["overview"]["coaching_focus"]:
            insight(item["name"], item["justification"], f"{item['score']:g}/10")
        if not p["overview"]["coaching_focus"]:
            empty("No criteria could be assessed.")


def _products(p, key):
    st.subheader("Products & order analysis")
    data = p["products_and_orders"]
    with card(
        "Product & order matrix", key + "matrix", "Product outcomes, buying drivers and sales opportunities"
    ):
        outcome = st.selectbox(
            "Filter by outcome",
            ["All", "Accepted", "Rejected", "Deferred", "Discussed only", "Unknown"],
            key=key + "outcome_filter",
        )
        records = [
            row
            for row in data["product_matrix"]
            if outcome == "All" or row["outcome_label"].casefold() == outcome.casefold()
        ]
        if records:
            table(
                ["Product / Pack", "Outcome", "Purchase Driver / Reason"],
                [
                    [
                        f"<strong>{text(row['product_label'])}</strong><small>{text(row['brand'])}</small>",
                        pill(row["outcome"]),
                        f"<strong>{text(row['driver_label'])}</strong><p>{text(row['reason'])}</p>"
                        + (
                            f"<small>{text(row['order_details'])}</small>" if row.get("order_details") else ""
                        ),
                    ]
                    for row in records
                ],
            )
        else:
            empty("No matching product records available.")
        note(
            "Outcomes reflect discussion or commitments. Purchase units and promotional benefits may vary by product."
        )
    left, right = st.columns(2)
    with left, card("Upselling & cross-selling", key + "opportunities"):
        _opportunities(data["sales_opportunities"], key + "opportunities", "No sales attempts identified.")
    with right, card("Purchase barriers", key + "barriers"):
        expandable_list(
            data["purchase_barriers"],
            key + "barriers",
            lambda row: insight(row["product_label"], row["description"], row["outcome"].capitalize()),
            "No purchase barriers identified.",
        )
    with card(
        "Next sales opportunities", key + "next_opportunities", "Suggestions, not purchase commitments"
    ):
        _opportunities(
            data["next_opportunities"], key + "next_opportunities", "No additional opportunities identified."
        )


def _schemes(p, key):
    st.subheader("Schemes & promotion effectiveness")
    metrics, data = p["metrics"], p["schemes"]
    left, right = st.columns(2)
    with left, card("Schemes communicated", key + "scheme_count"):
        st.markdown(
            f"**{metrics['schemes_communicated'] if metrics['schemes_communicated'] is not None else 'Not assessable'}**"
        )
    with right, card("Influenced purchase", key + "scheme_influence"):
        st.markdown(
            f"**{metrics['schemes_influenced_purchase'] if metrics['schemes_influenced_purchase'] is not None else 'Not assessable'}**"
        )
    with card("Schemes discussed", key + "schemes", "Expand an offer to review its terms and outcome"):
        for item in data["schemes_discussed"]:
            with st.expander(item["product_label"] + " · " + item["scheme_name"]):
                st.markdown(
                    pill(item["accuracy"]) + " " + pill(item["influence_label"]), unsafe_allow_html=True
                )
                table(
                    ["Approved terms", "Communicated terms"],
                    [[text(item["approved_terms"]), text(item["communicated_terms"])]],
                )
                insight("Promotional benefit", item["promotional_benefit"])
                insight("Eligibility", item["eligibility_status"].replace("_", " ").capitalize())
                insight("Retailer response & purchase impact", item["retailer_response"])
        if not data["schemes_discussed"]:
            empty("No communicated schemes identified.")
    left, right = st.columns(2)
    with left, card("Promotion compliance", key + "compliance"):
        if metrics["schemes_communicated"] is not None:
            insight("Correctly communicated", f"{metrics['compliance_matched']} assessable scheme(s)")
            insight("Mismatched terms", f"{metrics['compliance_mismatch']} assessable scheme(s)")
            insight("Accuracy not assessable", f"{metrics['compliance_not_assessable']} scheme(s)")
        else:
            empty("Scheme communication could not be assessed.")
        rate = metrics["compliance_percentage"]
        note(
            f"Compliance: {rate:g}% of eligible, assessable schemes."
            if rate is not None
            else "Compliance not assessable: no eligible schemes with sufficient approved terms."
        )
        status = metrics["missed_scheme_status"]
        insight(
            "Missed applicable schemes",
            "No applicable schemes missed within the eligible catalogue scope."
            if status == "none_missed"
            else "Not assessable."
            if status == "not_assessable"
            else f"{len(data['missed_schemes'])} applicable scheme(s) missed.",
        )
        for item in data["missed_schemes"]:
            insight(item["product_label"], item["reason"])
        if status == "not_assessable" or data["scope_note"]:
            note(data["scope_note"] or "Scheme eligibility could not be established.")
    with right, card("Purchase influence", key + "influence"):
        for item in data["schemes_discussed"]:
            insight(item["influence_label"], item["retailer_response"], item["product_label"])
        if not data["schemes_discussed"]:
            empty("No purchase influence identified.")


def _retailer(p, key):
    st.subheader("Retailer insights")
    data = p["retailer"]
    with card("What influences this retailer?", key + "drivers"):
        expandable_list(
            data["purchase_drivers"],
            key + "drivers",
            lambda row: insight(row["title"], row["description"], row["finding_type"].replace("_", " ")),
            "No purchase drivers established.",
        )
    with card("Buying behaviour by product", key + "behaviour"):
        rows = data["buying_behaviour"]
        if rows:
            table(
                ["Product", "Buying behaviour"],
                [
                    [
                        text(row["product_label"]),
                        f"<strong>{text(row['driver_label'])}</strong><p>{text(row['reason'])}</p>",
                    ]
                    for row in rows
                ],
            )
        else:
            empty("No product-level behaviour available.")
    left, right = st.columns(2)
    with left, card("Retailer concerns", key + "retailer_concerns"):
        expandable_list(
            data["concerns"],
            key + "retailer_concerns",
            lambda row: insight(row["title"], row["description"], row["finding_type"].replace("_", " ")),
            "No additional retailer concerns identified.",
        )
    with right, card("Brand switching conditions", key + "switching"):
        expandable_list(
            data["switching_conditions"],
            key + "switching",
            lambda row: insight(row["title"], row["description"], row["finding_type"].replace("_", " ")),
            "No switching conditions established.",
        )


def _competitor_details(row):
    commercial = row["commercial_details"]
    st.subheader(row["competitor_name"] or "Unknown competitor")
    table(
        ["Detail", "Value"],
        [
            [text(name), text(value)]
            for name, value in (
                ("Product / Pack", row["product_label"]),
                ("Identification", row["identification_label"]),
                (
                    "Reported price",
                    f"{commercial['reported_price']:g}" if commercial["reported_price"] is not None else None,
                ),
                ("Price type", row["price_type_label"]),
                ("Currency", commercial["currency"]),
                ("Pricing unit", commercial["pricing_unit"]),
                ("Reported margin", commercial["reported_margin"]),
                ("Promotional offers", commercial["promotions"]),
                ("Related own product", row["own_product_label"]),
                ("Information source", row["information_source_label"]),
            )
        ],
    )
    insight("Retailer preference reasons", "; ".join(row["preference_reasons"]) or None)
    note("Conversation-reported commercial information, not independently verified.")


def _objection_details(row):
    st.subheader(row["product_label"])
    st.markdown(pill(row["resolution"]), unsafe_allow_html=True)
    for heading, field in (
        ("Retailer objection", "objection"),
        ("Salesperson response", "salesperson_response"),
        ("Suggested approach", "recommended_response"),
    ):
        insight(heading, row[field])
    if row["recommended_response"]:
        note("The suggested approach is an AI recommendation, not an actual transcript quote.")


@st.dialog("Competitor intelligence", width="large")
def _competitor_modal(row):
    _competitor_details(row)


@st.dialog("Competitive objection", width="large")
def _objection_modal(row):
    _objection_details(row)


def _select_detail(rows, display, key, id_field, nested, render, modal):
    if not rows:
        empty("No records identified.")
        return
    selected = None
    columns = "columns-" + str(len(display[0]))
    with st.container(key="report_click_table_" + key):
        headers = "".join(f"<span>{text(value)}</span>" for value in display[0])
        st.markdown(f'<div class="bm-report-click-header {columns}">{headers}</div>', unsafe_allow_html=True)
        for row, cells in zip(rows, display, strict=True):
            with st.container(key="report_click_row_" + key + row[id_field]):
                values = "".join(f"<span>{text(value)}</span>" for value in cells.values())
                st.markdown(
                    f'<div class="bm-report-click-cells {columns}">{values}</div>', unsafe_allow_html=True
                )
                if st.button(
                    "View details: " + " · ".join(str(v) for v in cells.values()),
                    key="detail:" + key + row[id_field],
                    use_container_width=True,
                ):
                    selected = row
    if nested:
        if selected:
            st.session_state[key + ":selected"] = selected[id_field]
        row = next((r for r in rows if r[id_field] == st.session_state.get(key + ":selected")), None)
        if row:
            with st.expander("Selected record details", expanded=True):
                render(row)
    elif selected:
        return modal, selected


def _competitors(p, key, nested):
    st.subheader("Competitor & market intelligence")
    data = p["competitors"]
    with card(
        "Competitors identified", key + "competitors", "Select a row to view its detailed intelligence"
    ):
        pending = _select_detail(
            data["competitor_records"],
            [
                {
                    "Competitor Name": row["competitor_name"] or "Unknown",
                    "Product / Pack": row["product_label"],
                }
                for row in data["competitor_records"]
            ],
            key + "competitor_rows",
            "competitor_id",
            nested,
            _competitor_details,
            _competitor_modal,
        )
    with card("Comparable price intelligence", key + "prices", "Amounts are conversation-reported"):
        rows = data["comparable_prices"]
        if rows:
            table(
                ["Own product", "Competitor", "Own price", "Reported competitor price", "Difference"],
                [
                    [
                        text(row["product"]),
                        text(row["competitor"]),
                        text(f"{row['currency']} {row['own_price']:g} / {row['pricing_unit']}")
                        + f"<small>{text(row['price_type'].replace('_', ' '))}</small>",
                        text(f"{row['currency']} {row['competitor_price']:g} / {row['pricing_unit']}"),
                        text(f"{row['currency']} {row['difference']:+g}"),
                    ]
                    for row in rows
                ],
            )
        else:
            empty("No comparable prices available.")
        note(
            "Difference = own price minus reported competitor price. Matching products, packs, currency, pricing units and price types only; ambiguous container sizes are excluded."
        )
    with card(
        "Competitive objections", key + "objections", "Select a row to view response and resolution details"
    ):
        pending = (
            _select_detail(
                data["competitive_objections"],
                [
                    {
                        "Product": row["product_label"],
                        "Competitor": row["competitor_name"],
                        "Objection": row["objection"],
                        "Resolution": row["resolution_label"],
                    }
                    for row in data["competitive_objections"]
                ],
                key + "objection_rows",
                "objection_id",
                nested,
                _objection_details,
                _objection_modal,
            )
            or pending
        )
    return pending


def _performance(p, key):
    st.subheader("Salesperson performance")
    data, coverage = p["performance"], p["performance"]["coverage"]
    left, right = st.columns([1.5, 1])
    with left, card("Overall effectiveness", key + "effectiveness"):
        score = data["overall_score"]
        if score is None:
            empty("Overall score unavailable: no applicable criteria could be assessed.")
        else:
            color = "#32966A" if score >= 70 else "#D49A32" if score >= 40 else "#D86464"
            circumference = 2 * math.pi * 58
            st.markdown(
                f'<div class="bm-report-score"><svg width="132" height="132" viewBox="0 0 132 132" aria-hidden="true"><circle cx="66" cy="66" r="58" fill="none" stroke="#E8EDF5" stroke-width="10"/><circle cx="66" cy="66" r="58" fill="none" stroke="{color}" stroke-width="10" stroke-dasharray="{circumference * score / 100:.3f} {circumference:.3f}" transform="rotate(-90 66 66)"/></svg><div><strong>{score:g}%</strong><small>Weighted score</small></div></div>',
                unsafe_allow_html=True,
            )
        st.caption(
            f"{coverage['assessed_criteria']} of {coverage['total_criteria']} criteria assessed · {coverage['assessed_weight']:g}% weight coverage"
        )
    with right, card("Assessment coverage", key + "assessment"):
        table(
            ["Assessed", "Not applicable", "Not assessable"],
            [
                [
                    text(coverage["assessed_criteria"]),
                    text(coverage["not_applicable"]),
                    text(coverage["not_assessable"]),
                ]
            ],
        )
        note("The backend calculates the weighted result using applicable, assessed criteria only.")
    left, right = st.columns([1.5, 1])
    with (
        left,
        card("Evaluation scorecard", key + "scorecard", "Expand a criterion to read its justification"),
    ):
        expand = st.checkbox("Expand all", key=key + "expand_scores")
        for item in data["evaluations"]:
            score_label = (
                f"{item['score']:g}/10" if item["score"] is not None else item["applicability_label"]
            )
            with st.expander(f"{item['name']} · {item['weight']:g}% weight · {score_label}", expanded=expand):
                if item["score"] is not None:
                    st.progress(item["score"] / 10)
                st.write(item["justification"])
    with right:
        with card("Strengths", key + "strengths"):
            expandable_list(
                data["strengths"],
                key + "strengths",
                lambda row: insight(row["title"], row["description"]),
                "No specific strengths identified.",
            )
        with card("Coaching priorities", key + "improvements"):
            expandable_list(
                data["improvements"],
                key + "improvements",
                lambda row: insight(row["title"], row["description"], row["recommended_approach"]),
                "No coaching priorities identified.",
            )
        with card("Suggested sales response", key + "responses"):
            for response in data["suggested_responses"]:
                st.write(response)
            if not data["suggested_responses"]:
                empty("No specific response suggested.")
            else:
                note("AI-generated coaching suggestions, not transcript quotations.")


def _next_steps(p, key):
    st.subheader("Action items & next visit")
    data = p["next_steps"]
    labels = (
        ("Agreed commitments", "commitments"),
        ("Unresolved issues", "unresolved_issues"),
        ("Next visit opportunities", "recommendations"),
    )
    for column, (title, group) in zip(st.columns(3), labels, strict=True):
        with column, card(title, key + group + "count"):
            count = (
                len(data[group])
                if data["assessment"] in {"assessed", "discussed", "not_discussed"}
                else "Not assessable"
            )
            st.markdown(f"**{count}**")
    left, right = st.columns(2)
    with left, card("Agreed commitments", key + "commitments", "Actual stated follow-up commitments"):
        _actions(data["commitments"], key + "commitments")
    with (
        right,
        card("Unresolved issues", key + "unresolved", "Commercial issues requiring further discussion"),
    ):
        _actions(data["unresolved_issues"], key + "unresolved")
    with card(
        "Next visit opportunities", key + "recommendations", "Suggested actions only — not agreed tasks"
    ):
        _actions(data["recommendations"], key + "recommendations")


def _conversation(session_id, key):
    cache_key = "conversation_payload:" + session_id
    if cache_key not in st.session_state:
        st.session_state[cache_key] = api.get(f"/sessions/{session_id}/conversation")
    package = st.session_state[cache_key]["package"]
    if st.button("Load / refresh audio", key=key + "audio"):
        playback = api.get(f"/sessions/{session_id}/audio")
        st.session_state[key + "playback"] = playback["url"]
    if key + "playback" in st.session_state:
        st.audio(st.session_state[key + "playback"])
    language = st.radio(
        "Transcript language",
        ["Original", "English translation"],
        horizontal=True,
        key=key + "transcript_language",
    )
    speakers = {s["speaker_id"]: s for s in package["speakers"]}
    for segment in package["segments"]:
        speaker = speakers[segment["speaker_id"]]
        st.markdown(
            f'<div class="bm-report-speech"><div><strong>{text(speaker["identified_role"])}</strong><small>~{_duration(segment["start_seconds"])}</small></div><p>{text(segment["original_text"] if language == "Original" else segment["translated_text"])}</p></div>',
            unsafe_allow_html=True,
        )


@st.fragment
def render_report(session_id, run_id, compact=False, report_only=False):
    report = cached_report(session_id, run_id)
    p = report.get("presentation")
    if not p:
        st.error("Restart the updated API and worker to load the report format.")
        return
    if p.get("schema_version") != "2.0":
        st.info(
            "Legacy report: original findings are preserved. Explicit reanalysis can generate the structured report."
        )
        render_legacy_report(report, session_id, run_id, report_only=report_only)
        return
    key = "report:" + run_id + ":"
    metadata, metrics = p["metadata"], p["metrics"]
    with st.container(key="report_view_" + run_id):
        if report_only:
            heading, conversation = st.columns([3, 1.2], vertical_alignment="center")
        else:
            heading, conversation, export_json, export_pdf = st.columns(
                [3, 1.2, 1, 1.4], vertical_alignment="center"
            )
        heading.markdown(
            f'<div class="bm-report-heading"><h2>Store Visit Intelligence</h2><p>{text(metadata["store"])}</p></div>',
            unsafe_allow_html=True,
        )
        if conversation.button("View conversation", key=key + "view_conversation", use_container_width=True):
            st.session_state[key + "conversation_visible"] = not st.session_state.get(
                key + "conversation_visible", False
            )
        if not report_only:
            export_json.download_button(
                "Export JSON",
                json.dumps(report, ensure_ascii=False, indent=2),
                file_name=f"BeatMate-{run_id}.json",
                mime="application/json",
                use_container_width=True,
                key=key + "json",
            )
            pdf_key = key + "pdf_bytes"
            if pdf_key in st.session_state:
                export_pdf.download_button(
                    "Export PDF / Print",
                    st.session_state[pdf_key],
                    file_name=f"BeatMate-{run_id}.pdf",
                    mime="application/pdf",
                    use_container_width=True,
                    key=key + "pdf_download",
                )
            elif export_pdf.button(
                "Export PDF / Print", type="primary", key=key + "prepare_pdf", use_container_width=True
            ):
                st.session_state[pdf_key] = api.get(
                    f"/sessions/{session_id}/runs/{run_id}/export", params={"format": "pdf"}, binary=True
                )
                st.rerun()
        with st.container(border=True, key="card_report_" + run_id + "_metadata"):
            for column, title, value in zip(
                st.columns(4),
                ["Salesperson", "Visit date", "Duration", "Configuration"],
                [
                    metadata["salesperson"],
                    _date(metadata["recording_date"]),
                    _duration(metadata["duration_seconds"]),
                    metadata["configuration_name"],
                ],
                strict=True,
            ):
                column.markdown(
                    f'<div class="bm-report-meta"><small>{title}</small><strong>{text(value)}</strong></div>',
                    unsafe_allow_html=True,
                )
        accepted, discussed = metrics["products_accepted"], metrics["products_discussed"]
        score = metrics["overall_score"]
        kpis = [
            (
                "Visit outcome",
                p["overview"]["outcome_label"],
                "Verbal commitment only"
                if metrics["visit_outcome"] in {"verbal_order_commitment", "partial_commitment"}
                else "Conversation outcome",
            ),
            (
                "Products accepted",
                f"{accepted} of {discussed}" if accepted is not None and discussed is not None else "Unknown",
                "Own-brand product / pack combinations",
            ),
            (
                "Performance score",
                f"{score:g}%" if score is not None else "Unavailable",
                f"{metrics['assessed_criteria']} of {metrics['total_criteria']} criteria assessed",
            ),
        ]
        for i, (column, (title, value, detail)) in enumerate(zip(st.columns(3), kpis, strict=True)):
            with column, st.container(border=True, key="card_report_" + run_id + "_kpi_" + str(i)):
                st.markdown(
                    f'<div class="bm-report-kpi"><small>{title}</small><strong>{text(value)}</strong><p>{text(detail)}</p></div>',
                    unsafe_allow_html=True,
                )
        tabs = p["tabs"]
        with st.container(key="report_tabs_" + run_id):
            selected = st.radio(
                "Report section",
                [t["id"] for t in tabs],
                format_func=lambda value: next(t["title"] for t in tabs if t["id"] == value),
                horizontal=True,
                label_visibility="collapsed",
                key=key + "tab",
            )
        pending = None
        if selected == "competition":
            pending = _competitors(p, key, report_only)
        else:
            {
                "overview": _overview,
                "products": _products,
                "schemes": _schemes,
                "retailer": _retailer,
                "performance": _performance,
                "actions": _next_steps,
            }[selected](p, key)
        if st.session_state.get(key + "conversation_visible"):
            with st.expander("Recording & transcript", expanded=True):
                _conversation(session_id, key)
        # Render dialogs after parent widgets: opening a dialog changes Streamlit's
        # active fragment context, so subsequent parent widgets must already exist.
        if pending:
            modal, row = pending
            modal(row)

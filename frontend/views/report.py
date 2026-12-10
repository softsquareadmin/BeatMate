import json
import math
from datetime import datetime
from pathlib import Path

import streamlit as st

from frontend.components.report_design import (
    bullet,
    card,
    empty,
    expandable_list,
    insight,
    note,
    pill,
    table,
    text,
)
from frontend.services import api
from frontend.views.legacy_report import render_legacy_report


def cached_report(session_id, run_id):
    key = "report_payload:concern_audio_v1:" + run_id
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
    left, right = st.columns([1.5, 1])
    with left, card("Executive summary", key + "summary"):
        st.write(p["overview"]["summary"])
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


def _order_confirmation_contents(rows, key):
    table(
        ["Product / Pack", "Quantity ordered"],
        [
            [
                f"<strong>{text(row['product_label'])}</strong><small>{text(row.get('brand'))}</small>",
                text(row.get("order_details")) if row.get("order_details") else "Not specified",
            ]
            for row in rows
        ],
    )
    confirm, cancel = st.columns(2)
    if confirm.button("Confirm", type="primary", key=key + "confirm_order", use_container_width=True):
        st.session_state.pop(key + "order_preview", None)
        st.rerun()
    if cancel.button("Cancel", key=key + "cancel_order", use_container_width=True):
        st.session_state.pop(key + "order_preview", None)
        st.rerun()


@st.dialog("Confirm order", width="large")
def _order_confirmation(order):
    rows, key = order
    _order_confirmation_contents(rows, key)


def _products(p, key, nested=False):
    controls_css = Path(__file__).resolve().parents[1] / "styles" / "order_controls.css"
    st.markdown("<style>" + controls_css.read_text(encoding="utf-8") + "</style>", unsafe_allow_html=True)
    data = p["products_and_orders"]
    accepted = [row for row in data["product_matrix"] if row["outcome"] == "accepted"]
    open_order = False

    def outcome_filter():
        nonlocal open_order
        with st.container(key="report_order_controls_" + key):
            order, outcome = st.columns([1, 1.1], vertical_alignment="center")
            open_order = order.button(
                "Confirm order",
                key=key + "open_order",
                disabled=not accepted,
                use_container_width=True,
            )
            with outcome:
                return st.selectbox(
                    "Filter by outcome",
                    ["All", "Accepted", "Rejected", "Deferred", "Discussed only", "Unknown"],
                    key=key + "outcome_filter",
                    label_visibility="collapsed",
                )

    with card(
        "Product & order matrix",
        key + "matrix",
        "Product outcomes, buying drivers and sales opportunities",
        header_action=outcome_filter,
    ) as outcome:
        records = [
            row
            for row in data["product_matrix"]
            if outcome == "All" or row["outcome_label"].casefold() == outcome.casefold()
        ]
        if records:
            table(
                ["Product / Pack", "Outcome", "Quantity", "Purchase Driver / Reason"],
                [
                    [
                        f"<strong>{text(row['product_label'])}</strong><small>{text(row['brand'])}</small>",
                        pill(row["outcome"]),
                        text(row.get("order_details")) if row["outcome"] == "accepted" else text(None),
                        text(row["reason"]),
                    ]
                    for row in records
                ],
            )
        else:
            empty("No matching product records available.")
    with card("Upselling & cross-selling", key + "opportunities"):
        _opportunities(data["sales_opportunities"], key + "opportunities", "No sales attempts identified.")
    if nested:
        if open_order:
            st.session_state[key + "order_preview"] = True
        if st.session_state.get(key + "order_preview"):
            with st.expander("Confirm order", expanded=True):
                _order_confirmation_contents(accepted, key)
    elif open_order:
        return _order_confirmation, (accepted, key)


def _schemes(p, key):
    data = p["schemes"]
    with card("Scheme communication", key + "schemes"):
        if "communication_review" not in data:
            st.error("Scheme comparison is unavailable from the running API. Restart BeatMate to load the updated report service.")
            return
        rows = data["communication_review"]
        if rows:
            table(
                ["Configured scheme", "Sales rep explanation", "Explained?"],
                [
                    [
                        f"<strong>{text(row['scheme_name'])}</strong>"
                        f"<small>{text(row['product_label'])}</small>"
                        f"<p>{text(row['configured_terms'])}</p>",
                        (
                            '<span class="bm-report-pill red">Terms mismatch</span><br>'
                            if row.get("accuracy") == "mismatch" else ""
                        ) + text(row['communicated_terms']),
                        pill(row["communication_status"]),
                    ]
                    for row in rows
                ],
                highlight_rows=[index for index, row in enumerate(rows) if row.get("accuracy") == "mismatch"],
            )
        else:
            empty("This analysis was saved without any applicable configured schemes. Schemes added later require a new analysis.")


def _retailer(p, key):
    data = p["retailer"]
    with card("What influences this retailer?", key + "drivers"):
        expandable_list(
            data["purchase_drivers"],
            key + "drivers",
            lambda row: insight(row["title"], row["description"], row["finding_type"].replace("_", " ")),
            "No purchase drivers established.",
        )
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


def _market_details(row):
    st.subheader(row["product_label"])
    for competitor in row["competitor_records"]:
        st.markdown(f"**{text(competitor['competitor_name'] or 'Unidentified competitor')}**")
        _competitor_details(competitor)
    for objection in row["competitive_objections"]:
        _objection_details(objection)
    if row["comparable_prices"]:
        table(
            ["Competitor", "Own price", "Reported competitor price", "Difference"],
            [[text(p["competitor"]), text(f"{p['currency']} {p['own_price']:g} / {p['pricing_unit']}"),
              text(f"{p['currency']} {p['competitor_price']:g} / {p['pricing_unit']}"),
              text(f"{p['currency']} {p['difference']:+g}")] for p in row["comparable_prices"]],
        )


@st.dialog("Competitor & market intelligence", width="large")
def _market_modal(row):
    _market_details(row)


def _select_detail(rows, display, key, id_field, nested, render, modal, row_action=None):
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
                values = "".join(
                    "<span>" + ("" if row_action and heading == "Audio" else text(value)) + "</span>"
                    for heading, value in cells.items()
                )
                st.markdown(
                    f'<div class="bm-report-click-cells {columns}">{values}</div>', unsafe_allow_html=True
                )
                if st.button(
                    "View details: " + " · ".join(str(v) for v in cells.values()),
                    key="detail:" + key + row[id_field],
                    use_container_width=True,
                ):
                    selected = row
                if row_action:
                    with st.container(key="market_audio_action_" + key + row[id_field]):
                        row_action(row)
    if nested:
        if selected:
            st.session_state[key + ":selected"] = selected[id_field]
        row = next((r for r in rows if r[id_field] == st.session_state.get(key + ":selected")), None)
        if row:
            with st.expander("Selected record details", expanded=True):
                render(row)
    elif selected:
        return modal, selected


def _competitors(p, key, nested, session_id=None, run_id=None, audio_available=True):
    data = p["competitors"]
    rows = data.get("market_rows")
    if rows is None:
        from backend.app.services.business_report import competitive_market_rows

        rows = competitive_market_rows(
            p["products_and_orders"]["product_matrix"], data["competitor_records"],
            data["competitive_objections"], data["comparable_prices"],
        )

    def play_concern(row):
        available = bool(session_id and run_id and audio_available and row.get("audio_available"))
        if st.button(
            "Play", icon=":material/play_arrow:", key=key + "concern_play:" + row["row_id"],
            disabled=not available,
            help="Play the original competitor concern" if available else
            row.get("audio_unavailable_reason", "Reprocess the recording to enable concern audio."),
        ):
            st.session_state[key + "concern_audio_selected"] = row["row_id"]
            st.session_state[key + "concern_audio_request"] = st.session_state.get(key + "concern_audio_request", 0) + 1

    with card(
        "Competitor & market intelligence", key + "market",
        "Select a product to view competitor information, full objections and responses",
    ):
        pending = _select_detail(
            rows,
            [
                {
                    "Product / Pack": row["product_label"],
                    "Competitors": row["competitor_names"],
                    "Objection": row["objection_labels"],
                    "Resolution": row["resolution_label"],
                    "Audio": "",
                }
                for row in rows
            ],
            key + "market_rows",
            "row_id",
            nested,
            _market_details,
            _market_modal,
            row_action=play_concern,
        )
    selected_audio = next(
        (row for row in rows if row["row_id"] == st.session_state.get(key + "concern_audio_selected")), None,
    )
    if selected_audio and session_id and run_id and audio_available and selected_audio.get("audio_available"):
        cache_key = key + "concern_clip:" + selected_audio["row_id"]
        try:
            if cache_key not in st.session_state:
                with st.spinner("Preparing concern audio…"):
                    st.session_state[cache_key] = api.get(
                        f"/sessions/{session_id}/runs/{run_id}/concern-audio",
                        params={"row_id": selected_audio["row_id"]}, binary=True,
                    )
            request = st.session_state.get(key + "concern_audio_request", 0)
            with st.container(key="concern_audio_player_" + key + str(request)):
                st.caption(selected_audio["product_label"] + " — original concern audio")
                if len(selected_audio.get("audio_ranges", [])) > 1:
                    st.caption("Relevant excerpts are joined in recording order.")
                st.audio(st.session_state[cache_key], format="audio/wav", autoplay=True)
        except api.APIError as error:
            st.warning(str(error))
    note("Resolution means the objection was settled; a salesperson response alone does not establish resolution.")
    return pending


def _performance(p, key):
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
        st.markdown(
            '<div class="bm-report-score-summary">'
            f"<span>{coverage['assessed_criteria']} of {coverage['total_criteria']} criteria assessed"
            f" · {coverage['assessed_weight']:g}% weight coverage</span>"
            f"<span>Assessed: {coverage['assessed_criteria']}"
            f" · Not applicable: {coverage['not_applicable']}"
            f" · Not assessable: {coverage['not_assessable']}</span></div>",
            unsafe_allow_html=True,
        )
    with right, card("Strengths", key + "strengths"):
        expandable_list(
            data["strengths"],
            key + "strengths",
            lambda row: bullet(row["title"]),
            "No specific strengths identified.",
        )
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
        with card("Coaching priorities", key + "improvements"):
            expandable_list(
                data["improvements"],
                key + "improvements",
                lambda row: bullet(row["recommended_approach"] or row["title"]),
                "No coaching priorities identified.",
            )
        with card("Suggested sales response", key + "responses"):
            for response in data["suggested_responses"]:
                bullet(response)
            if not data["suggested_responses"]:
                empty("No specific response suggested.")
            else:
                st.caption("AI-generated suggestions.")


def _conversation(session_id, key, package=None, audio_available=True):
    cache_key = "conversation_payload:" + session_id
    if package is None and cache_key not in st.session_state:
        st.session_state[cache_key] = api.get(f"/sessions/{session_id}/conversation")
    if package is None:
        package = st.session_state[cache_key]["package"]
    if audio_available and st.button("Load / refresh audio", key=key + "audio"):
        playback = api.get(f"/sessions/{session_id}/audio")
        st.session_state[key + "playback"] = playback["url"]
    if audio_available and key + "playback" in st.session_state:
        st.audio(st.session_state[key + "playback"])
    if not audio_available:
        st.caption("Synthetic script; no audio recording exists.")
    legacy_original = any(s.get("original_text") for s in package["segments"])
    language = "English translation"
    if legacy_original:
        language = st.radio(
            "Transcript language", ["English translation", "Original"],
            horizontal=True, key=key + "transcript_language",
        )
    else:
        st.caption("English transcript. Original wording appears only where interpretation is uncertain.")
    speakers = {s["speaker_id"]: s for s in package["speakers"]}
    for segment in package["segments"]:
        speaker = speakers[segment["speaker_id"]]
        speech = segment["translated_text"]
        if language == "Original":
            speech = segment.get("original_text") or speech
        st.markdown(
            f'<div class="bm-report-speech"><div><strong>{text(speaker["identified_role"])}</strong></div><p>{text(speech)}</p></div>',
            unsafe_allow_html=True,
        )
        excerpt = segment.get("original_excerpt")
        if language != "Original" and excerpt:
            st.caption("Original wording: " + excerpt)
        if segment.get("uncertainty_notes"):
            st.caption("Uncertainty: " + segment["uncertainty_notes"])


@st.dialog("Recording & transcript", width="large")
def _conversation_modal(context):
    session_id, key = context
    _conversation(session_id, key)


@st.fragment
def render_report(session_id, run_id, compact=False, report_only=False, payload=None, conversation_package=None):
    report = payload if payload is not None else cached_report(session_id, run_id)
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
        open_conversation = conversation.button(
            "View conversation", key=key + "view_conversation", use_container_width=True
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
        tabs = [tab for tab in p["tabs"] if tab["id"] != "actions"]
        tab_titles = {tab["id"]: tab["title"] for tab in tabs}
        tab_titles["schemes"] = "Schemes & Offers"
        tab_titles["competition"] = "Competitor & market intelligence"
        if st.session_state.get(key + "tab") == "actions":
            st.session_state[key + "tab"] = tabs[0]["id"]
        with st.container(key="report_tabs_" + run_id):
            selected = st.radio(
                "Report section",
                [t["id"] for t in tabs],
                format_func=tab_titles.__getitem__,
                horizontal=True,
                label_visibility="collapsed",
                key=key + "tab",
            )
        pending = None
        if selected == "competition":
            pending = _competitors(
                p, key, report_only, session_id, run_id, audio_available=not report.get("demo", False),
            )
        elif selected == "products":
            pending = _products(p, key, report_only)
        else:
            {
                "overview": _overview,
                "schemes": _schemes,
                "retailer": _retailer,
                "performance": _performance,
            }[selected](p, key)
        if open_conversation and report_only:
            st.session_state[key + "conversation_visible"] = True
        if report_only and st.session_state.get(key + "conversation_visible"):
            with st.expander("Recording & transcript", expanded=True):
                _conversation(session_id, key, conversation_package, audio_available=not report.get("demo", False))
        elif open_conversation:
            pending = _conversation_modal, (session_id, key)
        # Render dialogs after parent widgets: opening a dialog changes Streamlit's
        # active fragment context, so subsequent parent widgets must already exist.
        if pending:
            modal, row = pending
            modal(row)

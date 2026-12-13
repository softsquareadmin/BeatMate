"""Compact report highlights; all business content is supplied by presentation data."""

from textwrap import shorten

import streamlit as st

from frontend.components.report_design import card, empty, expandable_list, text


def finding(row, kind="opportunity"):
    title = row["product_label"] if kind == "opportunity" else row["title"]
    description = shorten(" ".join(row["description"].split()), width=320, placeholder="…")
    badge = row["classification"] if kind == "opportunity" else row.get("category", "")
    markup = f'<article class="bm-report-highlight {kind} {row.get("tone", "neutral")}">'
    if badge and kind != "trigger":
        markup += f'<span class="bm-report-highlight-tag">{text(badge)}</span>'
    markup += f"<strong>{text(title)}</strong>"
    if kind != "opportunity" and row.get("product_ids"):
        markup += f'<small class="bm-report-highlight-products">{text(row["product_label"])}</small>'
    markup += f"<p>{text(description)}</p>"
    if row.get("quantities"):
        markup += "<p><b>Recorded commitment:</b> " + text(" · ".join(row["quantities"])) + "</p>"
    if row.get("next_action") and row["next_action"] != row["description"]:
        markup += f'<p class="bm-report-highlight-action"><b>{"Recommended action" if kind == "trigger" else "Next action"}:</b> {text(row["next_action"])}</p>'
    if row.get("business_implication"):
        markup += f'<p class="bm-report-highlight-action"><b>Business implication:</b> {text(row["business_implication"])}</p>'
    if row.get("source"):
        markup += f"<small>{text(row['source'])}</small>"
    if row.get("related_section"):
        markup += f"<small>Purchase condition detailed in {text(row['related_section'])}</small>"
    markup += "</article>"
    st.markdown(markup, unsafe_allow_html=True)
    if description != " ".join(row["description"].split()):
        with st.expander("Full finding"):
            st.write(row["description"])


def sales_opportunities(items, key):
    if not items:
        return
    with card(
        "Sales Opportunities Identified",
        key + "opportunities",
        "Significant sales wins and opportunities for conversion",
    ):
        expandable_list(
            items, key + "opportunities", finding, "No meaningful sales opportunities identified."
        )


def next_visit_plan(items, key):
    with card(
        "Next Visit Plan", key + "next_visit_plan", "Priority actions based on this call",
    ):
        if not items:
            empty("This call has no recorded follow-up actions or specific recommendations for the next visit.")
        for index, row in enumerate(items[:3], 1):
            markup = '<article class="bm-report-highlight next-visit">'
            markup += f'<span class="bm-report-highlight-tag">{text(row["category"])}</span>'
            markup += f'<strong>{index}. {text(row["title"])}</strong>'
            if row["product_label"]:
                markup += f'<small class="bm-report-highlight-products">{text(row["product_label"])}</small>'
            markup += f'<p>{text(row["description"])}</p>'
            if row.get("context"):
                markup += f'<p><b>From this call:</b> {text(row["context"])}</p>'
            details = [row["source"]]
            if row.get("owner"):
                details.append("Owner: " + row["owner"])
            if row.get("due_date"):
                details.append("Recorded due date: " + str(row["due_date"]))
            markup += f'<small>{text(" · ".join(details))}</small></article>'
            st.markdown(markup, unsafe_allow_html=True)


def retailer_intelligence(data, key):
    for title, subtitle, field, kind, message in (
        (
            "What Will Make This Retailer Buy?",
            "Key factors that could influence future purchase decisions",
            "buying_triggers",
            "trigger",
            "No supported purchase conditions identified.",
        ),
        (
            "Voice of the Retailer",
            "Commercial feedback directly from the market",
            "voice_of_retailer",
            "feedback",
            "No additional retailer feedback captured.",
        ),
    ):
        with card(title, key + field, subtitle):
            for row in data[field][:3]:
                finding(row, kind)
            if not data[field]:
                empty(message)


def competitive_intelligence(data, key):
    alerts = data.get("intelligence_alerts", [])[:3]
    if not alerts:
        return None
    selected = None

    def render(row):
        nonlocal selected
        with st.container(key="report_alert_" + key + str(alerts.index(row))):
            markup = f'<article class="bm-report-highlight competitive {row["tone"]}">'
            markup += f"<strong>{text(row['title'])}</strong>"
            markup += f'<small class="bm-report-highlight-products">Affected products: {text(row["product_label"])}</small>'
            markup += f"<p>{text(row['description'])}</p>"
            if row["figures"]:
                markup += '<div class="bm-report-commercial-figures">'
                for figure in row["figures"][:2]:
                    price_type = (figure.get("price_type") or "Price type not recorded").replace("_", " ")
                    amount = f"{figure['reported_price']:g}"
                    currency = figure.get("currency") or "Currency not recorded"
                    unit = figure.get("pricing_unit") or "Unit not recorded"
                    markup += f"<div><span>{text(figure['owner'])} · {text(price_type)}</span>"
                    markup += f"<b>{text(currency)} {text(amount)} / {text(unit)}</b>"
                    markup += f"<small>{text(figure['product_label'])}</small></div>"
                markup += "</div>"
                if not row["comparisons"] and len(row["figures"]) > 1:
                    markup += "<small>Different or unverified price bases · No like-for-like difference calculated</small>"
            for observation in row.get("commercial_observations", [])[:2]:
                markup += f"<p><b>{text(observation['title'])}:</b> {text(observation['value'])} · {text(observation['product_label'])}</p>"
            markup += f'<p class="bm-report-highlight-action"><b>Recommended action:</b> {text(row["next_action"])}</p>'
            sources = ", ".join(dict.fromkeys(source.replace("_", " ") for source in row["sources"]))
            markup += (
                f"<small>Conversation-reported commercial information · {text(sources)}</small></article>"
            )
            st.markdown(markup, unsafe_allow_html=True)
            if st.button(
                "→", key=key + "alert_detail:" + str(alerts.index(row)), help="Open full competitive details"
            ):
                selected = row

    with card(
        "Competitive Intelligence Alerts",
        key + "competitive_alerts",
        "Significant competitive challenges identified during this visit",
    ):
        for row in alerts:
            render(row)
    return selected

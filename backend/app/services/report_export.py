"""PDF export of the same deterministic V4 presentation used by the UI."""

import io
from html import escape
from pathlib import Path
from textwrap import shorten

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from backend.app.services.business_report import label
from backend.app.services.report_highlights import enrich_report_sections


def business_pdf(report):
    p = enrich_report_sections(report["presentation"], report.get("analysis", {}))
    metadata, metrics = p["metadata"], p["metrics"]
    stream, story = io.BytesIO(), []
    styles = getSampleStyleSheet()
    # Use the host's Unicode font where available. No download or external service.
    candidates = [
        (Path("C:/Windows/Fonts/segoeui.ttf"), Path("C:/Windows/Fonts/segoeuib.ttf")),
        (
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ),
    ]
    for regular, bold in candidates:
        if regular.exists() and bold.exists():
            if "BeatMate" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("BeatMate", str(regular)))
                pdfmetrics.registerFont(TTFont("BeatMateBold", str(bold)))
                pdfmetrics.registerFontFamily(
                    "BeatMate",
                    normal="BeatMate",
                    bold="BeatMateBold",
                    italic="BeatMate",
                    boldItalic="BeatMateBold",
                )
            for style in styles.byName.values():
                style.fontName = (
                    "BeatMateBold"
                    if style.name in {"Title", "Heading1", "Heading2", "Heading3"}
                    else "BeatMate"
                )
            break
    styles["BodyText"].fontSize, styles["BodyText"].leading = 9, 14
    styles["Title"].textColor = colors.HexColor("#0B2545")
    styles["Heading2"].textColor = colors.HexColor("#0B3FCC")
    styles.add(ParagraphStyle("SmallCell", parent=styles["BodyText"], fontSize=8, leading=12))

    def value(item):
        return "Unknown" if item is None or item == "" else str(item)

    def paragraph(content, style="BodyText"):
        return Paragraph(escape(value(content)).replace("\n", "<br/>"), styles[style])

    def write(content, style="BodyText"):
        story.extend([paragraph(content, style), Spacer(1, 5)])

    def heading(content):
        write(content, "Heading2")

    def table(headers, rows, widths=None, highlight_rows=None):
        if not rows:
            write("No records identified.")
            return
        cells = [[paragraph(cell, "SmallCell") for cell in headers]]
        cells += [[paragraph(cell, "SmallCell") for cell in row] for row in rows]
        grid = LongTable(cells, colWidths=widths, repeatRows=1, hAlign="LEFT")
        grid.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF3FB")),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#DCE3EE")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ]
            )
        )
        if highlight_rows:
            grid.setStyle(TableStyle([
                ("BACKGROUND", (0, index + 1), (-1, index + 1), colors.HexColor("#FFF0EE"))
                for index in highlight_rows
            ]))
        story.extend([grid, Spacer(1, 12)])

    def records(items, fields=("title", "description")):
        if not items:
            write("No records identified.")
        for row in items:
            for field in fields:
                if row.get(field):
                    write(row[field], "Heading3" if field == "title" else "BodyText")

    def highlights(items, product_headings=False):
        for row in items:
            write(row["product_label"] if product_headings else row["title"], "Heading3")
            if product_headings:
                write(row["classification"])
            elif row.get("product_ids"):
                write("Associated products: " + row["product_label"])
            write(row["description"])
            for quantity in row.get("quantities", []):
                write("Recorded commitment: " + quantity)
            if row.get("next_action") and row["next_action"] != row["description"]:
                write("Recommended action: " + row["next_action"])
            if row.get("business_implication"):
                write("Business implication: " + row["business_implication"])
            if row.get("source"):
                write(row["source"], "Italic")

    write("BeatMate · Store Visit Intelligence", "Title")
    write(metadata["store"], "Heading1")
    table(
        ["Salesperson", "Visit date", "Duration", "Configuration"],
        [
            [
                metadata["salesperson"],
                metadata["recording_date"][:10],
                f"{metadata['duration_seconds']:g}s" if metadata["duration_seconds"] is not None else None,
                metadata["configuration_name"],
            ]
        ],
        [100, 95, 75, 225],
    )
    table(
        ["Visit outcome", "Products accepted", "Performance score"],
        [
            [
                p["overview"]["outcome_label"],
                f"{metrics['products_accepted']} of {metrics['products_discussed']}"
                if metrics["products_discussed"] is not None
                else None,
                f"{metrics['overall_score']:g}%" if metrics["overall_score"] is not None else None,
            ]
        ],
        [180, 155, 160],
    )

    for tab in p["tabs"]:
        if tab["id"] == "actions":
            continue
        heading(tab["title"])
        if tab["id"] == "overview":
            overview = p["overview"]
            write(overview["summary"])
            if metrics["products_discussed"] is not None:
                table(
                    ["Product outcome", "Count"],
                    [[label(key), count] for key, count in overview["distribution"].items()],
                    [350, 145],
                )
        elif tab["id"] == "products":
            data = p["products_and_orders"]
            if data["opportunity_highlights"]:
                write("Sales Opportunities Identified", "Heading3")
                highlights(data["opportunity_highlights"], product_headings=True)
            table(
                ["Product / Pack", "Outcome", "Quantity", "Purchase driver / Reason"],
                [
                    [
                        r["product_label"],
                        r["outcome_label"],
                        r.get("order_details") if r["outcome"] == "accepted" else "—",
                        r["reason"] or "—",
                    ]
                    for r in data["product_matrix"]
                ],
                [110, 75, 100, 210],
            )
        elif tab["id"] == "schemes":
            write("Scheme communication", "Heading3")
            table(
                ["Configured scheme", "Sales rep explanation", "Explained?"],
                [
                    [
                        "\n".join((row["scheme_name"], row["product_label"], row["configured_terms"])),
                        ("Terms mismatch\n" if row.get("accuracy") == "mismatch" else "")
                        + (row["communicated_terms"] or "—"),
                        row["communication_status"],
                    ]
                    for row in p["schemes"].get("communication_review", [])
                ],
                [225, 180, 90],
                highlight_rows=[
                    index for index, row in enumerate(p["schemes"].get("communication_review", []))
                    if row.get("accuracy") == "mismatch"
                ],
            )
        elif tab["id"] == "retailer":
            for title, group in (
                ("What Will Make This Retailer Buy?", "buying_triggers"),
                ("Voice of the Retailer", "voice_of_retailer"),
            ):
                write(title, "Heading3")
                highlights(p["retailer"][group][:3])
        elif tab["id"] == "competition":
            from backend.app.services.business_report import competitive_market_rows

            data = p["competitors"]
            if data["intelligence_alerts"]:
                write("Competitive Intelligence Alerts", "Heading3")
                highlights(data["intelligence_alerts"][:3])
                for alert in data["intelligence_alerts"][:3]:
                    for figure in alert["figures"]:
                        write(f"{figure['owner']} · {figure['product_label']}: "
                              f"{figure.get('currency') or 'Currency not recorded'} {figure['reported_price']:g} / "
                              f"{figure.get('pricing_unit') or 'Unit not recorded'} "
                              f"({label(figure.get('price_type'))}; conversation-reported).")
                    for observation in alert.get("commercial_observations", []):
                        write(f"{observation['title']}: {observation['value']} · {observation['product_label']} (conversation-reported).")
            rows = data.get("market_rows")
            if rows is None:
                rows = competitive_market_rows(
                    p["products_and_orders"]["product_matrix"], data["competitor_records"],
                    data["competitive_objections"], data["comparable_prices"],
                )
            table(
                ["Product / Pack", "Competitors", "Objection", "Resolution"],
                [[r["product_label"], r["competitor_names"], r["objection_labels"], r["resolution_label"]]
                 for r in rows],
                [125, 130, 140, 100],
            )
            for row in rows:
                write(row["product_label"], "Heading3")
                for competitor in row["competitor_records"]:
                    write(competitor["competitor_name"] or "Unidentified competitor", "Heading3")
                    for field, val in competitor["commercial_details"].items():
                        if val is not None:
                            write(f"{label(field)}: {val}")
                    write("Preference reasons: " + "; ".join(competitor["preference_reasons"]))
                    write(f"Identification: {competitor['identification_label']}; "
                          f"information source: {competitor['information_source_label']}.")
                records(row["competitive_objections"], (
                    "objection", "salesperson_response", "resolution_label", "recommended_response",
                ))
                for price in row["comparable_prices"]:
                    write(f"{price['competitor']}: {price['currency']} {price['own_price']:g} versus "
                          f"{price['competitor_price']:g} / {price['pricing_unit']}; "
                          f"difference {price['difference']:+g} ({label(price['price_type'])}).")
            write(
                "Commercial information is conversation-reported. Suggested responses are AI recommendations."
            )
        elif tab["id"] == "performance":
            write("Next Visit Plan", "Heading3")
            priorities = p["performance"].get("next_visit_priorities", [])[:3]
            if not priorities:
                write("This call has no recorded follow-up actions or specific recommendations for the next visit.")
            for index, row in enumerate(priorities, 1):
                write(f"{index}. {row['title']}", "Heading3")
                write(row["category"])
                if row["product_label"]:
                    write("Associated products: " + row["product_label"])
                write(row["description"])
                if row.get("context"):
                    write("From this call: " + row["context"])
                details = [row["source"]]
                if row.get("owner"):
                    details.append("Owner: " + row["owner"])
                if row.get("due_date"):
                    details.append("Recorded due date: " + str(row["due_date"]))
                write(" · ".join(details))
            write(
                f"{metrics['assessed_criteria']} of {metrics['total_criteria']} criteria assessed · {metrics['assessed_weight']:g}% weight coverage"
            )
            write(
                f"Not applicable: {metrics['not_applicable']} · Not assessable: {metrics['not_assessable']}"
            )
            table(
                ["Criterion", "Weight", "Score / Status", "Justification"],
                [
                    [
                        r["name"],
                        f"{r['weight']:g}%",
                        f"{r['score']:g}/10" if r["score"] is not None else r["applicability_label"],
                        r["justification"],
                    ]
                    for r in p["performance"]["evaluations"]
                ],
                [130, 45, 80, 240],
            )
            for title, group in (("Strengths", "strengths"), ("Coaching priorities", "improvements")):
                write(title, "Heading3")
                for row in p["performance"][group]:
                    point = row["title"] if group == "strengths" else row.get("recommended_approach") or row["title"]
                    write("• " + shorten(" ".join(str(point).split()), width=180, placeholder="…"))
                if not p["performance"][group]:
                    write("No specific points identified.")
            write("Suggested sales response", "Heading3")
            for response in p["performance"]["suggested_responses"]:
                write("• " + shorten(" ".join(str(response).split()), width=180, placeholder="…"))
            if not p["performance"]["suggested_responses"]:
                write("No specific response suggested.")
            write("Suggested sales responses are AI recommendations, not transcript quotations.")

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#52607A"))
        canvas.drawString(0.7 * inch, 0.35 * inch, "BeatMate | Stored run " + str(report["run"]["id"]))
        canvas.drawRightString(7.6 * inch, 0.35 * inch, str(doc.page))
        canvas.restoreState()

    SimpleDocTemplate(
        stream,
        rightMargin=0.7 * inch,
        leftMargin=0.7 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title="BeatMate Store Visit Intelligence",
        author="BeatMate",
    ).build(story, onFirstPage=footer, onLaterPages=footer)
    return stream.getvalue()

"""PDF export of the same deterministic V4 presentation used by the UI."""

import io
from html import escape
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from backend.app.services.business_report import label


def business_pdf(report):
    p = report["presentation"]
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

    def table(headers, rows, widths=None):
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
        story.extend([grid, Spacer(1, 12)])

    def records(items, fields=("title", "description")):
        if not items:
            write("No records identified.")
        for row in items:
            for field in fields:
                if row.get(field):
                    write(row[field], "Heading3" if field == "title" else "BodyText")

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
        heading(tab["title"])
        if tab["id"] == "overview":
            overview = p["overview"]
            write(overview["summary"])
            for title, group in (("Key wins", "key_wins"), ("Areas of concern", "concerns")):
                write(title, "Heading3")
                for item in overview[group]:
                    write(item)
            if metrics["products_discussed"] is not None:
                table(
                    ["Product outcome", "Count"],
                    [[label(key), count] for key, count in overview["distribution"].items()],
                    [350, 145],
                )
            write("Top follow-up priorities", "Heading3")
            records(overview["follow_up_priorities"])
            write("Coaching focus", "Heading3")
            records(overview["coaching_focus"], ("name", "justification"))
        elif tab["id"] == "products":
            data = p["products_and_orders"]
            table(
                ["Product / Pack", "Outcome", "Purchase driver / Reason"],
                [
                    [
                        r["product_label"],
                        r["outcome_label"],
                        "\n".join(v for v in (r["driver_label"], r["reason"], r["order_details"]) if v),
                    ]
                    for r in data["product_matrix"]
                ],
                [135, 90, 270],
            )
            for title, group in (
                ("Upselling & cross-selling", "sales_opportunities"),
                ("Purchase barriers", "purchase_barriers"),
                ("Recommended opportunities", "next_opportunities"),
            ):
                write(title, "Heading3")
                records(data[group], ("product_label", "type_label", "status_label", "description"))
        elif tab["id"] == "schemes":
            write(
                f"Schemes communicated: {value(metrics['schemes_communicated'])} · Influenced purchase: {value(metrics['schemes_influenced_purchase'])}"
            )
            for row in p["schemes"]["schemes_discussed"]:
                write(row["scheme_name"] + " · " + row["product_label"], "Heading3")
                table(
                    ["Detail", "Value"],
                    [
                        [title, row[field]]
                        for title, field in (
                            ("Communicated terms", "communicated_terms"),
                            ("Approved terms", "approved_terms"),
                            ("Promotional benefit", "promotional_benefit"),
                            ("Eligibility", "eligibility_status"),
                            ("Accuracy", "accuracy_label"),
                            ("Influence", "influence_label"),
                            ("Retailer response", "retailer_response"),
                        )
                    ],
                    [135, 360],
                )
            rate = metrics["compliance_percentage"]
            write(
                f"Promotion compliance: {rate:g}%"
                if rate is not None
                else "Promotion compliance: Not assessable"
            )
            if metrics["schemes_communicated"] is not None:
                write(
                    f"Matched: {metrics['compliance_matched']} · Mismatched: {metrics['compliance_mismatch']} · Not assessable: {metrics['compliance_not_assessable']}"
                )
            write("Missed applicable schemes: " + label(metrics["missed_scheme_status"]))
            records(p["schemes"]["missed_schemes"], ("product_label", "reason"))
            if metrics["missed_scheme_status"] == "not_assessable":
                write(p["schemes"]["scope_note"] or "Scheme eligibility could not be established.")
        elif tab["id"] == "retailer":
            for title, group in (
                ("Primary purchase drivers", "purchase_drivers"),
                ("Retailer concerns", "concerns"),
                ("Brand switching conditions", "switching_conditions"),
            ):
                write(title, "Heading3")
                records(p["retailer"][group], ("title", "description", "finding_type"))
            table(
                ["Product", "Buying behaviour"],
                [
                    [row["product_label"], "\n".join(v for v in (row["driver_label"], row["reason"]) if v)]
                    for row in p["retailer"]["buying_behaviour"]
                ],
                [135, 360],
            )
        elif tab["id"] == "competition":
            for row in p["competitors"]["competitor_records"]:
                write(
                    (row["competitor_name"] or "Unknown competitor") + " · " + row["product_label"],
                    "Heading3",
                )
                commercial = row["commercial_details"]
                table(
                    ["Detail", "Conversation-reported information"],
                    [[label(key), val] for key, val in commercial.items()]
                    + [
                        ["Identification", row["identification_status"]],
                        ["Information source", row["information_source"]],
                        ["Preference reasons", "; ".join(row["preference_reasons"])],
                    ],
                    [150, 345],
                )
            write("Comparable price intelligence", "Heading3")
            table(
                ["Product", "Competitor", "Own price", "Competitor price", "Difference / Basis"],
                [
                    [
                        r["product"],
                        r["competitor"],
                        r["own_price"],
                        r["competitor_price"],
                        f"{r['difference']:+g} {r['currency']} / {r['pricing_unit']} ({label(r['price_type'])})",
                    ]
                    for r in p["competitors"]["comparable_prices"]
                ],
                [100, 90, 65, 75, 165],
            )
            write("Competitive objections", "Heading3")
            records(
                p["competitors"]["competitive_objections"],
                (
                    "product_label",
                    "competitor_name",
                    "objection",
                    "salesperson_response",
                    "resolution_label",
                    "recommended_response",
                ),
            )
            write(
                "Commercial information is conversation-reported. Suggested responses are AI recommendations."
            )
        elif tab["id"] == "performance":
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
                records(
                    p["performance"][group],
                    ("title", "description", "recommended_approach", "suggested_response"),
                )
            write("Suggested sales responses are AI recommendations, not transcript quotations.")
        elif tab["id"] == "actions":
            for title, group in (
                ("Agreed commitments", "commitments"),
                ("Unresolved issues", "unresolved_issues"),
                ("Next visit opportunities · recommendations", "recommendations"),
            ):
                write(title, "Heading3")
                for row in p["next_steps"][group]:
                    write(row["title"], "Heading3")
                    write(row["description"])
                    if row["owner"]:
                        write("Owner: " + row["owner"])
                    if row["due_date"]:
                        write("Due: " + row["due_date"])
                if not p["next_steps"][group]:
                    write("No commitments or follow-ups identified.")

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

import io
import json
from html import escape

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
from sqlalchemy import select

from backend.app.core.errors import AppError
from backend.app.models.entities import AnalysisResult, AnalysisRun, AudioFile, Conversation, EvidenceRow
from backend.app.repositories.common import owned, row_dict
from backend.app.schemas.analysis import AnalysisResponse
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.services.report_presentation import report_presentation


def report_data(db, session_id, run_id):
    session = owned(db, Conversation, session_id)
    run = db.scalar(select(AnalysisRun).where(AnalysisRun.id == run_id, AnalysisRun.session_id == session.id))
    if not run:
        raise AppError("Analysis run not found", 404)
    result = db.get(AnalysisResult, run.id)
    if not result:
        raise AppError("Report is not ready yet", 409)
    # Normalization also removes retired citation fields from historical results.
    schema = BusinessAnalysisResponse if result.response.get("schema_version") == "2.0" else AnalysisResponse
    analysis = schema.model_validate(result.response).model_dump(mode="json")
    run_data = row_dict(run, exclude=("prompt_snapshot", "settings_snapshot", "supplementary_data", "evidence_id", "knowledge_snapshot", "analysis_policy_snapshot"))
    run_data["config_snapshot"] = {k: v for k, v in run.config_snapshot.items() if k != "report"}
    audio = db.scalar(select(AudioFile).where(AudioFile.session_id == session.id))
    presentation = report_presentation(run.config_snapshot, analysis, run.overall_score,
                                       run.analysis_policy_snapshot, run.knowledge_snapshot)
    from backend.app.services.concern_audio import attach_concern_audio

    evidence = db.get(EvidenceRow, run.evidence_id) if run.evidence_id else None
    package = evidence.package if evidence and evidence.session_id == session.id else None
    attach_concern_audio(presentation, package, audio.duration_seconds if audio else None)
    presentation["metadata"] = {
        "store": session.store, "salesperson": session.salesperson,
        "address": session.address,
        "recording_date": session.recording_date.isoformat(),
        "duration_seconds": audio.duration_seconds if audio else None,
        "configuration_name": run.config_snapshot["name"],
    }
    return {
        "session": row_dict(session, exclude=("idempotency_key", "request_fingerprint")),
        "run": run_data,
        "analysis": analysis,
        "presentation": presentation,
    }


def export_json(report):
    return json.dumps(report, default=str, ensure_ascii=False, indent=2).encode("utf-8")


def export_pdf(report):
    if report["presentation"].get("schema_version") == "2.0":
        from backend.app.services.report_export import business_pdf

        return business_pdf(report)
    stream = io.BytesIO()
    styles = getSampleStyleSheet()
    styles["Title"].textColor = colors.HexColor("#082A62")
    styles["Heading2"].textColor = colors.HexColor("#0B3FCC")
    story = []

    def paragraph(text, style="BodyText"):
        story.append(Paragraph(escape(str(text)).replace("\n", "<br/>"), styles[style]))
        story.append(Spacer(1, 6))

    config = report["run"]["config_snapshot"]
    presentation = report["presentation"]
    paragraph("BeatMate", "Title")
    paragraph(report["session"]["name"], "Heading1")
    paragraph(f"{report['session']['salesperson']} · {report['session']['store']} · {report['session']['recording_date']}")
    paragraph(f"Configuration: {config['name']} · Version: {report['run']['configuration_version'] or 'Draft test'}")
    for section in presentation["sections"]:
        paragraph(section["title"], "Heading2")
        if not section["findings"]:
            paragraph("No findings available.")
        for finding in section["findings"]:
            paragraph(finding["title"], "Heading3")
            if finding["kind"]:
                paragraph(finding["kind"], "Italic")
            paragraph(finding["text"])
            for value in finding["values"]:
                paragraph(value)
            for record in finding["records"]:
                paragraph(" · ".join(f"{k}: {v}" for k, v in record.items()))
            if finding["categories"]:
                paragraph("Categories: " + ", ".join(finding["categories"]))
    if presentation["show_scores"]:
        paragraph("Salesperson evaluation", "Heading2")
        score = presentation["overall_score"]
        paragraph(f"Overall weighted score: {score}%" if score is not None else "Overall score unavailable")
        for item in presentation["evaluations"]:
            paragraph(f"{item['Criterion']}: {item['Score / 10'] if item['Score / 10'] is not None else item['Applicability']} / 10")
            if "Justification" in item:
                paragraph(item["Justification"])
    for limitation in presentation["limitations"]:
        paragraph("Limitation: " + limitation)
    SimpleDocTemplate(
        stream, rightMargin=0.7 * inch, leftMargin=0.7 * inch,
        title=report["session"]["name"], author="BeatMate",
    ).build(story)
    return stream.getvalue()

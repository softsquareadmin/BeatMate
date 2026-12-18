"""Optional HTTP analytics surface over the services also used by Streamlit."""

from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.errors import AppError
from backend.app.repositories import analytics as repo
from backend.app.schemas.analytics import AnalyticsFilters, AnalyticsResponse, Section, SessionPage
from backend.app.schemas.configuration import PlatformDataSettings
from backend.app.schemas.knowledge import SchemeSelection
from backend.app.services.analytics import report
from backend.app.services.analytics_operations import operations

app = FastAPI(title="BeatMate Analytics", version="1.0")


@app.middleware("http")
async def upload_limit(request, call_next):
    if int(request.headers.get("content-length", 0)) > 201 * 1024 * 1024:
        return JSONResponse(status_code=413, content={"detail": "Request exceeds upload limit"})
    return await call_next(request)


@app.exception_handler(AppError)
async def application_error(request: Request, error: AppError):
    return JSONResponse(status_code=error.status_code, content={"detail": error.message, "code": error.code})


def filters(request: Request):
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    values = {k: v for k, v in request.query_params.items() if k in AnalyticsFilters.model_fields}
    try:
        return AnalyticsFilters.model_validate({"start": today - timedelta(days=29), "end": today, **values})
    except ValidationError as error:
        raise HTTPException(422, str(error)) from error


DB = Annotated[Session, Depends(get_db)]
Filters = Annotated[AnalyticsFilters, Depends(filters)]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/analytics/version")
def analytics_version(db: DB):
    return {"version": repo.version(db)}


@app.get("/api/analytics/filters")
def analytics_filters(db: DB, query: Filters):
    return repo.options(db, query)


@app.get("/api/analytics/sessions", response_model=SessionPage)
def analytics_sessions(
    db: DB, query: Filters, page: int = Query(1, ge=1), size: int = Query(25, ge=1, le=100)
):
    return repo.sessions(db, query, page, size)


@app.get("/api/analytics/details/{topic}")
def analytics_details(
    topic: str, db: DB, query: Filters, page: int = Query(1, ge=1), size: int = Query(25, ge=1, le=100)
):
    if topic not in repo.TOPICS:
        raise HTTPException(404, "Unknown analytics topic")
    return repo.details(db, query, topic, page, size)


@app.get("/api/analytics/operations")
def analytics_operations(db: DB, query: Filters):
    return operations(db, query)


@app.get("/api/analytics/{section}", response_model=AnalyticsResponse)
def analytics_section(section: Section, db: DB, query: Filters):
    return report(db, query, section)


# Preserve the existing service contracts for HTTP clients without a second
# implementation of recording analysis or report generation.
@app.get("/api/platform/settings")
def platform_settings(db: DB):
    from backend.app.services.sessions import platform_settings

    return platform_settings(db).model_dump(exclude_none=True)


@app.put("/api/platform/data-settings")
def platform_data_settings(payload: PlatformDataSettings, db: DB):
    from backend.app.services.sessions import save_data_settings

    return save_data_settings(db, payload.model_dump())


@app.get("/api/sessions")
def list_sessions(db: DB):
    from sqlalchemy import select

    from backend.app.models.entities import Conversation
    from backend.app.repositories.common import demo_scope, organization_id
    from backend.app.services.sessions import session_payload

    return [
        session_payload(db, s)
        for s in db.scalars(
            select(Conversation)
            .where(
                Conversation.organization_id == organization_id(),
                Conversation.is_test.is_(False), demo_scope(Conversation),
            )
            .limit(100)
        )
    ]


@app.post("/api/sessions", status_code=201)
async def upload_session(request: Request, db: DB):
    from backend.app.services.outlets import outlet_type as normalize_outlet_type
    from backend.app.services.sessions import create_upload

    data = await request.form()
    test = data.get("is_test", "false") == "true"
    recorded = datetime.fromisoformat(data["recording_date"])
    if recorded.tzinfo is None:
        raise HTTPException(422, "Recording date must include a timezone")
    metadata = {
        "configuration_id": UUID(data["configuration_id"]),
        "salesperson": "Test Rep" if test else data.get("salesperson", ""),
        "store": "Test Shop" if test else data.get("store", ""),
        "outlet_type": normalize_outlet_type(data.get("outlet_type")),
        "address": data.get("address", ""),
        "recording_date": recorded,
        "consent": data.get("consent") == "true",
        "is_test": test,
        "name": data.get("name", ""),
        "language": data.get("language", "Auto-detect"),
        "territory": data.get("territory", ""),
        "conversation_type": data.get("conversation_type", "Retail store visit"),
    }
    return create_upload(db, data["file"], metadata, request.headers.get("Idempotency-Key", ""))


@app.get("/api/sessions/{session_id}/audio")
def session_audio(session_id: UUID, db: DB):
    from sqlalchemy import select

    from backend.app.integrations.supabase.storage import Storage
    from backend.app.models.entities import AudioFile, Conversation
    from backend.app.repositories.common import owned

    owned(db, Conversation, session_id)
    audio = db.scalar(select(AudioFile).where(AudioFile.session_id == session_id))
    if not audio:
        raise HTTPException(404, "Recording unavailable")
    return {"url": Storage().signed_url(audio.bucket, audio.object_path)}


@app.get("/api/sessions/{session_id}/conversation")
def session_conversation(session_id: UUID, db: DB):
    from sqlalchemy import select

    from backend.app.models.entities import Conversation, EvidenceRow
    from backend.app.repositories.common import owned

    owned(db, Conversation, session_id)
    evidence = db.scalar(select(EvidenceRow).where(EvidenceRow.session_id == session_id))
    if not evidence:
        raise HTTPException(409, "Conversation is not ready yet")
    return {"schema_version": evidence.schema_version, "package": evidence.package}


@app.get("/api/sessions/{session_id}/runs/{run_id}/report")
def stored_report(session_id: UUID, run_id: UUID, db: DB):
    from backend.app.services.reports import report_data

    return report_data(db, session_id, run_id)


@app.get("/api/sessions/{session_id}/runs/{run_id}/export")
def stored_export(session_id: UUID, run_id: UUID, db: DB, format: str = "json"):
    from backend.app.services.reports import export_json, export_pdf, report_data

    result = report_data(db, session_id, run_id)
    return Response(
        export_pdf(result) if format == "pdf" else export_json(result),
        media_type="application/pdf" if format == "pdf" else "application/json",
    )


@app.post("/api/configurations/validate")
def validate_configuration(payload: dict):
    from backend.app.schemas.configuration import Configuration

    try:
        config = Configuration.model_validate(payload)
    except ValidationError as error:
        raise HTTPException(422, str(error)) from error
    return {"valid": True, "issues": config.publish_issues()}


@app.post("/api/configurations", status_code=201)
def create_configuration(payload: dict, db: DB):
    from backend.app.services.configurations import create
    from backend.app.services.defaults import default_configuration

    return create(db, default_configuration(payload.get("name", "New configuration")))


@app.post("/api/configurations/{config_id}/publish")
def publish_configuration(config_id: UUID, payload: dict, db: DB):
    from backend.app.services.configurations import publish

    return publish(db, config_id, payload["expected_revision"])


@app.get("/api/configurations/{config_id}/versions")
def configuration_versions(config_id: UUID, db: DB):
    from sqlalchemy import select

    from backend.app.models.entities import ConfigurationRow, ConfigVersion
    from backend.app.repositories.common import owned, row_dict

    owned(db, ConfigurationRow, config_id)
    return [
        row_dict(r)
        for r in db.scalars(select(ConfigVersion).where(ConfigVersion.configuration_id == config_id))
    ]


@app.post("/api/knowledge/{kind}", status_code=201)
def add_knowledge(kind: str, payload: dict, db: DB):
    from backend.app.repositories.common import organization_id, row_dict
    from backend.app.services.knowledge import CATALOGUES

    if kind not in CATALOGUES:
        raise HTTPException(404, "Unknown catalogue")
    model, schema = CATALOGUES[kind]
    value = schema.model_validate(payload)
    row = model(organization_id=organization_id(), name=value.name, data=value.model_dump(mode="json"))
    db.add(row)
    db.commit()
    return row_dict(row)


@app.get("/api/knowledge/{kind}/csv/export")
def export_knowledge(kind: str, db: DB):
    from sqlalchemy import select

    from backend.app.repositories.common import organization_id
    from backend.app.services.knowledge import CATALOGUES, csv_export

    if kind not in CATALOGUES:
        raise HTTPException(404, "Unknown catalogue")
    model, schema = CATALOGUES[kind]
    return Response(
        csv_export(db.scalars(select(model).where(model.organization_id == organization_id())), schema),
        media_type="text/csv",
    )


@app.post("/api/knowledge/{kind}/csv/import")
@app.post("/api/knowledge/{kind}/excel/import")
async def import_knowledge(kind: str, file: UploadFile, db: DB, request: Request):
    from backend.app.repositories.common import organization_id
    from backend.app.services.knowledge import CATALOGUES, parse_csv, parse_excel

    if kind not in CATALOGUES:
        raise HTTPException(404, "Unknown catalogue")
    model, schema = CATALOGUES[kind]
    parser = parse_excel if request.url.path.endswith("/excel/import") else parse_csv
    rows = parser(await file.read(5 * 1024 * 1024 + 1), schema)
    for row in rows:
        db.add(model(organization_id=organization_id(), name=row.name, data=row.model_dump(mode="json")))
    db.commit()
    return {"imported": len(rows)}


@app.post("/api/knowledge/schemes/bulk-delete")
def delete_selected_schemes(payload: SchemeSelection, db: DB):
    from backend.app.services.knowledge import delete_schemes

    return delete_schemes(db, payload)


@app.delete("/api/knowledge/{kind}/{record_id}")
def delete_knowledge(kind: str, record_id: UUID, db: DB):
    from backend.app.repositories.common import owned
    from backend.app.services.knowledge import CATALOGUES

    if kind not in CATALOGUES:
        raise HTTPException(404, "Unknown catalogue")
    db.delete(owned(db, CATALOGUES[kind][0], record_id))
    db.commit()
    return {"deleted": True}

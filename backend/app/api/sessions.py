import io
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.errors import AppError
from backend.app.core.settings import get_settings
from backend.app.integrations.supabase.storage import Storage
from backend.app.models.entities import (
    AIUsage,
    AnalysisRun,
    AudioFile,
    Conversation,
    EvidenceRow,
    ProcessingJob,
    ReportExport,
)
from backend.app.repositories.common import organization_id, owned, row_dict
from backend.app.schemas.configuration import StrictModel
from backend.app.services import sessions as service
from backend.app.services.reports import export_json, export_pdf, report_data

router = APIRouter(prefix="/sessions", tags=["Recordings, Processing and Reports"])


class Reanalysis(StrictModel):
    configuration_id: UUID
    request_key: UUID


@router.post("", status_code=201)
def upload(
    configuration_id: Annotated[UUID, Form()],
    salesperson: Annotated[str, Form(min_length=1, max_length=200)],
    store: Annotated[str, Form(min_length=1, max_length=200)],
    recording_date: Annotated[datetime, Form()],
    file: Annotated[UploadFile, File()],
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    consent: Annotated[bool, Form()] = False,
    name: Annotated[str, Form(max_length=300)] = "",
    language: Annotated[str, Form(max_length=100)] = "Auto-detect",
    conversation_type: Annotated[str, Form(max_length=200)] = "Retail store visit",
    territory: Annotated[str, Form(max_length=200)] = "",
    address: Annotated[str, Form(max_length=1000)] = "",
    is_test: Annotated[bool, Form()] = False,
    db: Session = Depends(get_db),
):
    if recording_date.tzinfo is None:
        raise AppError("Recording date must include a timezone")
    return service.create_upload(
        db,
        file,
        {
            "configuration_id": configuration_id,
            "salesperson": "Test Rep" if is_test else salesperson.strip(),
            "store": "Test Shop" if is_test else store.strip(),
            "address": address.strip(),
            "recording_date": recording_date,
            "consent": consent,
            "name": name.strip(),
            "language": language,
            "conversation_type": conversation_type,
            "territory": territory.strip(),
            "is_test": is_test,
        },
        str(idempotency_key),
    )


@router.get("")
def list_sessions(
    q: str = Query("", max_length=300),
    status: str | None = None,
    include_tests: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    query = select(Conversation).where(Conversation.organization_id == organization_id())
    if not include_tests:
        query = query.where(Conversation.is_test.is_(False))
    if q:
        pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(
            or_(
                Conversation.name.ilike(pattern),
                Conversation.salesperson.ilike(pattern),
                Conversation.store.ilike(pattern),
            )
        )
    if status:
        query = query.where(Conversation.status == status)
    return [
        service.session_payload(db, row)
        for row in db.scalars(query.order_by(Conversation.created_at.desc()).offset(offset).limit(limit))
    ]


@router.get("/{session_id}")
def get(session_id: UUID, db: Session = Depends(get_db)):
    session = owned(db, Conversation, session_id)
    payload = service.session_payload(db, session)
    payload["jobs"] = [
        row_dict(j, exclude=("lease_token",))
        for j in db.scalars(
            select(ProcessingJob)
            .where(ProcessingJob.session_id == session.id)
            .order_by(ProcessingJob.created_at.desc())
        )
    ]
    return payload


@router.get("/{session_id}/audio")
def playback(session_id: UUID, db: Session = Depends(get_db)):
    session = owned(db, Conversation, session_id)
    audio = db.scalar(select(AudioFile).where(AudioFile.session_id == session.id))
    if not audio:
        raise AppError("Recording not found", 404)
    with Storage() as storage:
        return {
            "url": storage.signed_url(audio.bucket, audio.object_path),
            "expires_in": get_settings().signed_url_expiry_seconds,
            "start_seconds": 0,
            "mime_type": audio.mime_type,
            "filename": audio.original_filename,
        }


@router.get("/{session_id}/runs")
def runs(session_id: UUID, db: Session = Depends(get_db)):
    owned(db, Conversation, session_id)
    return [
        row_dict(row, exclude=("prompt_snapshot", "knowledge_snapshot", "settings_snapshot", "analysis_policy_snapshot", "supplementary_data"))
        for row in db.scalars(
            select(AnalysisRun)
            .where(AnalysisRun.session_id == session_id)
            .order_by(AnalysisRun.created_at.desc())
        )
    ]


@router.get("/{session_id}/conversation")
def conversation(session_id: UUID, db: Session = Depends(get_db)):
    session = owned(db, Conversation, session_id)
    stored = db.scalar(select(EvidenceRow).where(EvidenceRow.session_id == session.id))
    if not stored:
        raise AppError("Conversation is not ready yet", 409)
    return {"schema_version": stored.schema_version, "package": stored.package}


@router.post("/{session_id}/reanalyze", status_code=201)
def reanalyze(session_id: UUID, payload: Reanalysis, db: Session = Depends(get_db)):
    return service.reanalyze(db, session_id, payload.configuration_id, str(payload.request_key))


@router.post("/{session_id}/runs/{run_id}/retry")
def retry(session_id: UUID, run_id: UUID, db: Session = Depends(get_db)):
    return service.retry(db, session_id, run_id)


@router.get("/{session_id}/runs/{run_id}/report")
def report(session_id: UUID, run_id: UUID, db: Session = Depends(get_db)):
    return report_data(db, session_id, run_id)


@router.get("/{session_id}/usage")
def usage(session_id: UUID, db: Session = Depends(get_db)):
    owned(db, Conversation, session_id)
    return [
        row_dict(row)
        for row in db.scalars(
            select(AIUsage).where(AIUsage.session_id == session_id).order_by(AIUsage.created_at)
        )
    ]


@router.get("/{session_id}/runs/{run_id}/export")
def export(
    session_id: UUID,
    run_id: UUID,
    format: Literal["json", "pdf"] = "json",
    persist: bool = False,
    db: Session = Depends(get_db),
):
    session = owned(db, Conversation, session_id, lock=True)
    if session.status == "deleting":
        raise AppError("Session is being deleted", 409)
    data = report_data(db, session_id, run_id)
    content = export_json(data) if format == "json" else export_pdf(data)
    mime = "application/json" if format == "json" else "application/pdf"
    if persist:
        bucket = get_settings().supabase_report_bucket
        path = f"{organization_id()}/{session_id}/exports/{run_id}/{uuid4()}.{format}"
        with Storage() as storage:
            storage.upload(bucket, path, io.BytesIO(content), len(content), mime)
        db.add(ReportExport(run_id=run_id, bucket=bucket, object_path=path, mime_type=mime))
        db.commit()
    return Response(
        content,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="beatmate-{run_id}.{format}"'},
    )


@router.delete("/{session_id}")
def delete(session_id: UUID, confirm: bool = False, db: Session = Depends(get_db)):
    if not confirm:
        raise AppError("Confirm session deletion explicitly")
    service.delete_session(db, session_id)
    return {"deleted": True}

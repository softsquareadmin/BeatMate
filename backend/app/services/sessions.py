import hashlib
import json
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select, text

from backend.app.ai.prompts.business_analysis import PROMPT_VERSION
from backend.app.core.analysis_policy import analysis_policy
from backend.app.core.errors import AppError
from backend.app.core.settings import get_settings
from backend.app.integrations.supabase.storage import Storage
from backend.app.models.entities import (
    AnalysisRun,
    AudioFile,
    ConfigurationRow,
    ConfigVersion,
    Conversation,
    EvidenceRow,
    GatewayFile,
    PlatformRow,
    ProcessingJob,
    ReportExport,
    utcnow,
)
from backend.app.repositories.common import get_demo_mode, organization_id, owned, row_dict
from backend.app.schemas.configuration import Configuration, PlatformDataSettings, PlatformSettings
from backend.app.services.knowledge import snapshot
from backend.app.services.media import inspect_audio
from backend.app.services.outlets import outlet_type as normalize_outlet_type


def platform_settings(db):
    row = db.get(PlatformRow, organization_id())
    if row:
        return PlatformSettings.model_validate(row.settings)
    settings = get_settings()
    return PlatformSettings(
        audio_model=settings.default_audio_model_alias,
        reasoning_model=settings.default_reasoning_model_alias,
        retention_days=settings.retention_days,
    )


def save_data_settings(db, payload):
    preferences = PlatformDataSettings.model_validate(payload)
    row = db.scalar(select(PlatformRow).where(
        PlatformRow.organization_id == organization_id(),
    ).with_for_update().execution_options(populate_existing=True))
    if row:
        row.settings = {**row.settings, **preferences.model_dump()}
    else:
        settings = platform_settings(db).model_dump(exclude_none=True)
        db.add(PlatformRow(organization_id=organization_id(), settings={**settings, **preferences.model_dump()}))
    db.commit()
    return preferences.model_dump()


def new_run(db, session, configuration_id, allow_draft=False):
    config = owned(db, ConfigurationRow, configuration_id)
    version = None
    if allow_draft:
        definition = config.definition
    else:
        version = db.scalar(
            select(ConfigVersion).where(
                ConfigVersion.configuration_id == config.id, ConfigVersion.version == config.published_version
            )
        )
        if not version:
            raise AppError("Publish the analysis configuration before processing a recording")
        definition = version.definition
    policy = analysis_policy()
    configuration = Configuration.model_validate(definition, context={"backend_policy": policy})
    definition = configuration.model_dump(mode="json")
    issues = configuration.publish_issues()
    if issues:
        raise AppError(" ".join(issues))
    settings = platform_settings(db)
    run = AnalysisRun(
        session_id=session.id,
        configuration_id=config.id,
        configuration_version=version.version if version else None,
        config_snapshot=definition,
        knowledge_snapshot=snapshot(
            db, session.recording_date.astimezone(ZoneInfo("Asia/Kolkata")).date(), session.territory,
            getattr(session, "outlet_type", "retailer"),
        ),
        settings_snapshot=settings.model_dump(exclude_none=True),
        model_alias=settings.reasoning_model,
        analysis_schema_version="2.0",
        analysis_policy_version=policy["version"],
        analysis_policy_snapshot=policy,
        presentation_policy_version=policy["presentation_version"],
        prompt_version=PROMPT_VERSION,
    )
    db.add(run)
    db.flush()
    job = ProcessingJob(session_id=session.id, run_id=run.id, max_attempts=1)
    db.add(job)
    db.flush()
    return run, job


def session_payload(db, session):
    # Select scalar summaries only: list rows must not load prompt/knowledge JSON.
    run = db.execute(
        select(
            AnalysisRun.id, AnalysisRun.status, AnalysisRun.created_at,
            AnalysisRun.overall_score, AnalysisRun.visit_outcome,
            AnalysisRun.products_discussed_count, AnalysisRun.products_accepted_count,
            AnalysisRun.config_snapshot["name"].astext.label("configuration_name"),
        )
        .where(AnalysisRun.session_id == session.id)
        .order_by(AnalysisRun.created_at.desc())
        .limit(1)
    ).mappings().first()
    successful = {key: run[key] for key in ("id", "overall_score", "visit_outcome")} if run and run["status"] == "completed" else db.execute(
        select(AnalysisRun.id, AnalysisRun.overall_score, AnalysisRun.visit_outcome)
        .where(AnalysisRun.session_id == session.id, AnalysisRun.status == "completed")
        .order_by(AnalysisRun.created_at.desc()).limit(1)
    ).mappings().first()
    duration = db.scalar(select(AudioFile.duration_seconds).where(AudioFile.session_id == session.id))
    data = row_dict(session, exclude=("request_fingerprint", "idempotency_key"))
    data["duration_seconds"] = duration
    data["latest_run"] = dict(run) if run else None
    data["latest_successful_run"] = dict(successful) if successful else None
    data["configuration_name"] = run["configuration_name"] if run else None
    return data


def create_upload(db, file, metadata, key):
    metadata = {**metadata, "outlet_type": normalize_outlet_type(metadata.get("outlet_type"))}
    settings = get_settings()
    active_demo_mode = get_demo_mode(db)
    if not metadata["salesperson"].strip() or not metadata["store"].strip():
        raise AppError("Salesperson and store names are required")
    info = inspect_audio(file.file, file.filename or "recording", settings.max_upload_size_mb * 1024 * 1024)
    normalized = {
        **metadata,
        "recording_date": metadata["recording_date"].isoformat(),
        "configuration_id": str(metadata["configuration_id"]),
    }
    fingerprint = hashlib.sha256(
        json.dumps({"metadata": normalized, "checksum": info["checksum"]}, sort_keys=True).encode()
    ).hexdigest()
    # Serialize same-key reservations even before a session row exists.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"{organization_id()}:{key}"}
    )
    existing = db.scalar(
        select(Conversation).where(
            Conversation.organization_id == organization_id(), Conversation.idempotency_key == key
        )
    )
    if existing:
        if existing.is_demo != active_demo_mode:
            raise AppError("This upload key belongs to another data mode. Clear the upload and try again.", 409)
        if existing.request_fingerprint != fingerprint:
            raise AppError(
                "This upload key was already used for a different request. Clear the upload and try again.",
                409,
            )
        return session_payload(db, existing)
    session_id = uuid4()
    session = Conversation(
        id=session_id,
        organization_id=organization_id(),
        idempotency_key=key,
        request_fingerprint=fingerprint,
        name=metadata["name"] or f"{metadata['store']} · {metadata['recording_date'].date()}",
        salesperson=metadata["salesperson"],
        store=metadata["store"],
        outlet_type=metadata["outlet_type"],
        address=metadata.get("address", ""),
        language=metadata["language"],
        conversation_type=metadata["conversation_type"],
        territory=metadata["territory"],
        recording_date=metadata["recording_date"],
        consent=metadata.get("consent", False),
        is_test=metadata["is_test"],
        is_demo=active_demo_mode,
        status="uploading",
    )
    db.add(session)
    db.flush()
    run, job = new_run(db, session, metadata["configuration_id"], allow_draft=session.is_test)
    path = f"{organization_id()}/{session_id}/original/recording{info['suffix']}"
    audio = AudioFile(
        session_id=session_id,
        bucket=settings.supabase_audio_bucket,
        object_path=path,
        original_filename=Path((file.filename or "recording").replace("\\", "/")).name[:300],
        **{k: v for k, v in info.items() if k != "suffix"},
    )
    db.add(audio)
    job.status = "uploading"
    db.commit()  # Persistent reservation also makes failed uploads discoverable for cleanup.
    try:
        with Storage() as storage:
            storage.upload(audio.bucket, audio.object_path, file.file, info["size_bytes"], info["mime_type"])
        session.status = "queued"
        job.status = "queued"
        db.commit()
    except Exception:
        session.status = "failed"
        run.status = "failed"
        run.error = "Recording upload failed. Delete this session and upload again."
        job.status = "failed"
        job.error = run.error
        db.commit()
        raise
    return session_payload(db, session)


def reanalyze(db, session_id, configuration_id, key):
    session = owned(db, Conversation, session_id, lock=True)
    if session.status == "deleting":
        raise AppError("Session is being deleted", 409)
    evidence = db.scalar(select(EvidenceRow).where(EvidenceRow.session_id == session.id))
    if not evidence:
        raise AppError("No processed conversation exists. Retry the original processing job instead.")
    # Return a matching reservation even while it is still queued/running.
    previous = db.scalars(select(AnalysisRun).where(AnalysisRun.session_id == session.id)).all()
    for run in previous:
        if run.settings_snapshot.get("request_key") == key:
            if run.configuration_id != configuration_id:
                raise AppError("This reanalysis key was already used with another configuration.", 409)
            return row_dict(run)
    # Lock on session ensures no concurrent reanalysis jobs for this recording.
    active = db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.session_id == session.id, ProcessingJob.status.in_(["queued", "running"])
        )
    )
    if active:
        raise AppError("This recording already has an active analysis job", 409)
    run, job = new_run(db, session, configuration_id, allow_draft=session.is_test)
    run.evidence_id = evidence.id
    run.settings_snapshot = {**run.settings_snapshot, "request_key": key}
    session.status = "queued"
    db.commit()
    return row_dict(run)


def retry(db, session_id, run_id):
    session = owned(db, Conversation, session_id)
    run = db.scalar(select(AnalysisRun).where(AnalysisRun.id == run_id, AnalysisRun.session_id == session.id))
    job = db.scalar(select(ProcessingJob).where(ProcessingJob.run_id == run_id).with_for_update())
    if not run or not job:
        raise AppError("Analysis run not found", 404)
    # Match worker lock order: job first, then its parent session.
    session = owned(db, Conversation, session_id, lock=True)
    if session.status == "deleting":
        raise AppError("Session is being deleted", 409)
    if run.status == "completed":
        raise AppError("Completed reports are immutable. Create a new analysis run.", 409)
    if job.status != "failed":
        return row_dict(job)
    if job.stage == "queued" and run.error and "upload" in run.error.lower():
        raise AppError("The original upload did not complete. Delete this session and upload again.")
    other = db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.session_id == session.id,
            ProcessingJob.id != job.id,
            ProcessingJob.status.in_(["queued", "running"]),
        )
    )
    if other:
        raise AppError("Another analysis job is active for this recording", 409)
    job.status, job.attempt, job.error, job.available_at = "queued", 0, None, utcnow()
    job.max_attempts = 1
    job.lease_token, job.lease_until = None, None
    run.status, run.error, session.status = "queued", None, "queued"
    db.commit()
    return row_dict(job)


def delete_session(db, session_id):
    session = owned(db, Conversation, session_id, lock=True)
    if session.status == "uploading":
        # Avoid racing the uploader, but allow cleanup of abandoned reservations.
        if (utcnow() - session.created_at).total_seconds() < 3600:
            raise AppError("Recording upload is still in progress. Retry deletion later.", 409)
    active = db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.session_id == session.id, ProcessingJob.status.in_(["queued", "running"])
        )
    )
    if active:
        raise AppError("Wait for active processing to finish before deleting the recording.", 409)
    session.status = "deleting"
    db.commit()
    audio = db.scalar(select(AudioFile).where(AudioFile.session_id == session.id))
    exports = db.scalars(
        select(ReportExport)
        .join(AnalysisRun, ReportExport.run_id == AnalysisRun.id)
        .where(AnalysisRun.session_id == session.id)
    ).all()
    paths = {}
    if audio:
        paths.setdefault(audio.bucket, []).append(audio.object_path)
    for export in exports:
        paths.setdefault(export.bucket, []).append(export.object_path)
    gateway_files = db.scalars(
        select(GatewayFile)
        .join(AnalysisRun, GatewayFile.run_id == AnalysisRun.id)
        .where(AnalysisRun.session_id == session.id, GatewayFile.status != "deleted")
    ).all()
    if gateway_files:
        from backend.app.integrations.litellm.client import llm

        for reference in gateway_files:
            llm.delete_file(reference.file_id)
    # External objects first. If deletion fails, keep rows and paths so a retry can finish safely.
    with Storage() as storage:
        for bucket, objects in paths.items():
            storage.delete(bucket, objects)
    db.delete(session)
    db.commit()

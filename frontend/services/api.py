"""Direct backend service calls — no HTTP server or FastAPI process required."""

import json
import re
from contextlib import contextmanager
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import Date, cast, func, or_, select
from sqlalchemy.orm import Session

from backend.app.core.database import engine
from backend.app.core.errors import AppError
from backend.app.core.settings import get_settings
from backend.app.integrations.litellm.client import llm
from backend.app.integrations.supabase.storage import Storage
from backend.app.models.entities import (
    AIUsage,
    AnalysisRun,
    AudioFile,
    ConfigurationRow,
    Conversation,
    EvidenceRow,
    Organization,
    PlatformRow,
    ProcessingJob,
    ScheduledVisit,
    utcnow,
)
from backend.app.repositories.common import demo_scope, organization_id, owned, row_dict
from backend.app.schemas.configuration import Configuration, ConfigWrite, PlatformSettings
from backend.app.schemas.knowledge import Company, Product, Scheme, SchemeSelection
from backend.app.services import configurations as config_service
from backend.app.services import sessions as session_service
from backend.app.services.defaults import default_configuration
from backend.app.services.knowledge import CATALOGUES, csv_export, delete_schemes, parse_csv, parse_excel
from backend.app.services.outlets import outlet_type as normalize_outlet_type
from backend.app.services.reports import export_json, export_pdf, report_data

APIError = AppError


@contextmanager
def _db():
    with Session(engine(), expire_on_commit=False) as db:
        yield db


def _jsonify(value):
    """Normalize Python objects (datetime, UUID, …) to JSON-compatible types."""
    return json.loads(json.dumps(value, default=str))


class _FileAdapter:
    """Wraps Streamlit's UploadedFile to match the interface backend services expect."""

    def __init__(self, name, file_obj):
        self.filename = name
        self.file = file_obj


def _call(fn):
    try:
        return fn()
    except AppError:
        raise
    except Exception as exc:
        raise AppError(str(exc)) from exc


# ── Public interface (identical to the old HTTP api.py) ──────────────────────

def get(path, params=None, binary=False, **_):
    params = params or {}
    result = _call(lambda: _route_get(path, params, binary))
    return result if binary else _jsonify(result)


def post(path, json=None, data=None, files=None, headers=None, **_):
    result = _call(lambda: _route_post(path, json or {}, data or {}, files or {}, headers or {}))
    return _jsonify(result)


def put(path, json=None, **_):
    result = _call(lambda: _route_put(path, json or {}))
    return _jsonify(result)


def delete(path, params=None, **_):
    result = _call(lambda: _route_delete(path, params or {}))
    return _jsonify(result)


# ── GET routing ───────────────────────────────────────────────────────────────

def _route_get(path, params, binary):
    if path == "/platform/reasoning-test":
        from backend.app.services.reasoning_tests import load_input

        with _db() as db:
            return load_input(db, params.get("session_id", ""))
    if path.startswith("/analytics/"):
        from backend.app.repositories import analytics as analytics_repo
        from backend.app.schemas.analytics import AnalyticsFilters
        from backend.app.services.analytics import SECTION_TOPICS, report
        from backend.app.services.analytics_operations import operations

        with _db() as db:
            if path == "/analytics/version":
                return {"version": analytics_repo.version(db)}
            query = AnalyticsFilters.model_validate({k: v for k, v in params.items() if k in AnalyticsFilters.model_fields})
            section = path.removeprefix("/analytics/")
            if section == "filters":
                return analytics_repo.options(db, query)
            if section == "operations":
                return operations(db, query)
            if section == "sessions":
                return analytics_repo.sessions(db, query, max(1, int(params.get("page", 1))), 25)
            if section.startswith("details/"):
                topic = section.split("/", 1)[1]
                if topic not in analytics_repo.TOPICS:
                    raise AppError("Unknown analytics topic", 404)
                return analytics_repo.details(db, query, topic, max(1, int(params.get("page", 1))), 25)
            if section not in SECTION_TOPICS:
                raise AppError("Unknown analytics section", 404)
            return report(db, query, section).model_dump(mode="json")
    if path == "/visits":
        return _list_visits(params)
    if path == "/sessions":
        return _list_sessions(params)
    if m := re.fullmatch(r"/sessions/([^/]+)/runs/([^/]+)/report", path):
        return _get_report(m[1], m[2])
    if m := re.fullmatch(r"/sessions/([^/]+)/runs/([^/]+)/export", path):
        return _export_report(m[1], m[2], params.get("format", "json"))
    if m := re.fullmatch(r"/sessions/([^/]+)/audio", path):
        return _get_audio(m[1])
    if m := re.fullmatch(r"/sessions/([^/]+)/runs", path):
        return _get_runs(m[1])
    if m := re.fullmatch(r"/sessions/([^/]+)/conversation", path):
        return _get_conversation(m[1])
    if m := re.fullmatch(r"/sessions/([^/]+)/usage", path):
        return _get_usage(m[1])
    if m := re.fullmatch(r"/sessions/([^/]+)", path):
        return _get_session(m[1])
    if path == "/configurations":
        return _list_configurations(params)
    if m := re.fullmatch(r"/configurations/([^/]+)/versions", path):
        return _get_config_versions(m[1])
    if m := re.fullmatch(r"/configurations/([^/]+)", path):
        return _get_configuration(m[1])
    if path == "/knowledge/company":
        return _get_company()
    if m := re.fullmatch(r"/knowledge/([^/]+)/csv/export", path):
        return _export_csv(m[1])
    if m := re.fullmatch(r"/knowledge/([^/]+)", path):
        return _list_records(m[1])
    if path == "/usage":
        return _get_usage_summary(params)
    if path == "/dashboard":
        return _get_dashboard(params)
    if path == "/platform/models":
        if params.get("provider"):
            return llm.catalog.models(params["provider"], refresh=bool(params.get("refresh", False)))
        return llm.discover(bool(params.get("refresh", False)))
    if path == "/platform/providers":
        return llm.catalog.providers()
    if path == "/platform/settings":
        with _db() as db:
            return session_service.platform_settings(db).model_dump(exclude_none=True)
    raise AppError(f"Unknown route: GET {path}", 404)


# ── POST routing ──────────────────────────────────────────────────────────────

def _route_post(path, json, data, files, headers):
    if path == "/platform/reasoning-test/revalidate":
        from backend.app.services.reasoning_tests import load_input, revalidate_result

        with _db() as db:
            context = load_input(db, json.get("session_id", ""), json.get("source_run_id"))
        return revalidate_result(json, context)
    if path == "/platform/reasoning-test/save":
        from backend.app.services.reasoning_tests import save_result

        with _db() as db:
            return save_result(db, json)
    if path == "/platform/reasoning-test":
        from backend.app.services.reasoning_tests import load_input, run_test

        with _db() as db:
            context = load_input(db, json.get("session_id", ""), json.get("source_run_id"))
        if context["evidence_id"] != json.get("evidence_id"):
            raise AppError("The saved evidence changed. Load the conversation again before testing.", 409)
        return run_test(context, json.get("model_alias", ""), reasoning_effort=json.get("reasoning_effort"))
    if path == "/sessions":
        return _upload_session(data, files, headers)
    if m := re.fullmatch(r"/sessions/([^/]+)/runs/([^/]+)/retry", path):
        with _db() as db:
            return session_service.retry(db, UUID(m[1]), UUID(m[2]))
    if m := re.fullmatch(r"/sessions/([^/]+)/reanalyze", path):
        with _db() as db:
            return session_service.reanalyze(db, UUID(m[1]), json["configuration_id"], json["request_key"])
    if path == "/configurations":
        with _db() as db:
            return config_service.create(db, default_configuration(json.get("name", "New configuration")))
    if m := re.fullmatch(r"/configurations/([^/]+)/duplicate", path):
        with _db() as db:
            row = owned(db, ConfigurationRow, UUID(m[1]))
            defn = Configuration.model_validate(json) if json else Configuration.model_validate(row.definition)
            defn.name += " (copy)"
            return config_service.create(db, defn)
    if m := re.fullmatch(r"/configurations/([^/]+)/publish", path):
        with _db() as db:
            return config_service.publish(db, UUID(m[1]), json["expected_revision"])
    if m := re.fullmatch(r"/knowledge/([^/]+)/(csv|excel)/import", path):
        return _import_records(m[1], files, m[2])
    if path == "/knowledge/products":
        with _db() as db:
            return _add_record("products", Product.model_validate(json), db)
    if path == "/knowledge/schemes":
        with _db() as db:
            return _add_record("schemes", Scheme.model_validate(json), db)
    if path == "/knowledge/schemes/bulk-delete":
        selection = SchemeSelection.model_validate(json)
        with _db() as db:
            return delete_schemes(db, selection)
    raise AppError(f"Unknown route: POST {path}", 404)


# ── PUT routing ───────────────────────────────────────────────────────────────

def _route_put(path, json):
    if path == "/knowledge/company":
        return _save_company(json)
    if m := re.fullmatch(r"/knowledge/products/([^/]+)", path):
        with _db() as db:
            return _update_record("products", UUID(m[1]), Product.model_validate(json), db)
    if m := re.fullmatch(r"/knowledge/schemes/([^/]+)", path):
        with _db() as db:
            return _update_record("schemes", UUID(m[1]), Scheme.model_validate(json), db)
    if m := re.fullmatch(r"/configurations/([^/]+)", path):
        with _db() as db:
            return config_service.update(db, UUID(m[1]), ConfigWrite.model_validate(json))
    if path == "/platform/data-settings":
        with _db() as db:
            return session_service.save_data_settings(db, json)
    if path == "/platform/settings":
        return _save_platform_settings(json)
    raise AppError(f"Unknown route: PUT {path}", 404)


# ── DELETE routing ────────────────────────────────────────────────────────────

def _route_delete(path, params):
    if m := re.fullmatch(r"/sessions/([^/]+)", path):
        if not params.get("confirm"):
            raise AppError("Confirm session deletion explicitly")
        with _db() as db:
            session_service.delete_session(db, UUID(m[1]))
        return {"deleted": True}
    if m := re.fullmatch(r"/knowledge/([^/]+)/([^/]+)", path):
        kind, record_id = m[1], UUID(m[2])
        if kind not in CATALOGUES:
            raise AppError("Unknown catalogue", 404)
        model, _ = CATALOGUES[kind]
        with _db() as db:
            db.delete(owned(db, model, record_id, lock=True))
            db.commit()
        return {"deleted": True}
    if m := re.fullmatch(r"/configurations/([^/]+)", path):
        with _db() as db:
            config_service.delete(db, UUID(m[1]))
        return {"deleted": True}
    raise AppError(f"Unknown route: DELETE {path}", 404)


# ── Sessions ──────────────────────────────────────────────────────────────────

def _list_visits(params):
    value = params.get("visit_date")
    try:
        visit_date = date.fromisoformat(value) if isinstance(value, str) else value
    except ValueError:
        raise AppError("visit_date must be a valid date in YYYY-MM-DD format", 422) from None
    if type(visit_date) is not date:
        raise AppError("visit_date is required and must be a date in YYYY-MM-DD format", 422)
    with _db() as db:
        rows = db.scalars(
            select(ScheduledVisit)
            .where(
                ScheduledVisit.organization_id == organization_id(), ScheduledVisit.visit_date == visit_date,
                demo_scope(ScheduledVisit),
            )
            .order_by(ScheduledVisit.visit_time.asc().nulls_last(), ScheduledVisit.created_at, ScheduledVisit.id)
        )
        return [row_dict(row) for row in rows]


def _list_sessions(params):
    q = params.get("q", "")
    status = params.get("status")
    include_tests = params.get("include_tests", False)
    limit = int(params.get("limit", 50))
    offset = int(params.get("offset", 0))
    with _db() as db:
        query = select(Conversation).where(
            Conversation.organization_id == organization_id(), demo_scope(Conversation),
        )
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
            session_service.session_payload(db, row)
            for row in db.scalars(query.order_by(Conversation.created_at.desc()).offset(offset).limit(limit))
        ]


def _get_session(session_id):
    with _db() as db:
        session = owned(db, Conversation, UUID(session_id))
        payload = session_service.session_payload(db, session)
        payload["jobs"] = [
            row_dict(j, exclude=("lease_token",))
            for j in db.scalars(
                select(ProcessingJob)
                .where(ProcessingJob.session_id == session.id)
                .order_by(ProcessingJob.created_at.desc())
            )
        ]
        return payload


def _get_audio(session_id):
    with _db() as db:
        session = owned(db, Conversation, UUID(session_id))
        audio = db.scalar(select(AudioFile).where(AudioFile.session_id == session.id))
        if not audio:
            raise AppError("Recording not found", 404)
        bucket, path = audio.bucket, audio.object_path
    with Storage() as storage:
        return {
            "url": storage.signed_url(bucket, path),
            "expires_in": get_settings().signed_url_expiry_seconds,
            "mime_type": audio.mime_type,
            "filename": audio.original_filename,
        }


def _get_runs(session_id):
    with _db() as db:
        owned(db, Conversation, UUID(session_id))
        return [
            row_dict(
                row,
                exclude=(
                    "prompt_snapshot",
                    "knowledge_snapshot",
                    "settings_snapshot",
                    "analysis_policy_snapshot",
                    "supplementary_data",
                ),
            )
            for row in db.scalars(
                select(AnalysisRun)
                .where(AnalysisRun.session_id == UUID(session_id))
                .order_by(AnalysisRun.created_at.desc())
            )
        ]


def _get_conversation(session_id):
    with _db() as db:
        session = owned(db, Conversation, UUID(session_id))
        stored = db.scalar(select(EvidenceRow).where(EvidenceRow.session_id == session.id))
        if not stored:
            raise AppError("Conversation is not ready yet", 409)
        return {"schema_version": stored.schema_version, "package": stored.package}


def _get_usage(session_id):
    with _db() as db:
        owned(db, Conversation, UUID(session_id))
        return [
            row_dict(row)
            for row in db.scalars(
                select(AIUsage)
                .where(AIUsage.session_id == UUID(session_id))
                .order_by(AIUsage.created_at)
            )
        ]


def _get_report(session_id, run_id):
    with _db() as db:
        return report_data(db, UUID(session_id), UUID(run_id))


def _export_report(session_id, run_id, fmt):
    with _db() as db:
        session = owned(db, Conversation, UUID(session_id), lock=True)
        if session.status == "deleting":
            raise AppError("Session is being deleted", 409)
        data = report_data(db, UUID(session_id), UUID(run_id))
    return export_json(data) if fmt == "json" else export_pdf(data)


def _upload_session(data, files, headers):
    name, file_obj, _ = files["file"]
    adapted = _FileAdapter(name, file_obj)
    key = headers.get("Idempotency-Key", str(uuid4()))
    is_test = data.get("is_test") in (True, "true")
    metadata = {
        "configuration_id": UUID(str(data["configuration_id"])),
        "salesperson": "Test Rep" if is_test else data.get("salesperson", "").strip(),
        "store": "Test Shop" if is_test else data.get("store", "").strip(),
        "outlet_type": normalize_outlet_type(data.get("outlet_type")),
        "address": data.get("address", "").strip(),
        "recording_date": datetime.fromisoformat(data["recording_date"]),
        "consent": data.get("consent", False) in (True, "true"),
        "name": data.get("name", "").strip(),
        "language": data.get("language", "Auto-detect"),
        "conversation_type": data.get("conversation_type", "Retail store visit"),
        "territory": data.get("territory", "").strip(),
        "is_test": is_test,
    }
    if metadata["recording_date"].tzinfo is None:
        raise AppError("Recording date must include a timezone")
    with _db() as db:
        return session_service.create_upload(db, adapted, metadata, key)


# ── Configurations ────────────────────────────────────────────────────────────

def _list_configurations(params):
    with _db() as db:
        query = (
            select(ConfigurationRow)
            .where(ConfigurationRow.organization_id == organization_id())
            .order_by(ConfigurationRow.updated_at.desc())
        )
        if params.get("published_only"):
            query = query.where(ConfigurationRow.published_version > 0)
        return [config_service.configuration_payload(row) for row in db.scalars(query).all()]


def _get_configuration(config_id):
    with _db() as db:
        return config_service.configuration_payload(owned(db, ConfigurationRow, UUID(config_id)))


def _get_config_versions(config_id):
    from backend.app.models.entities import ConfigVersion

    with _db() as db:
        owned(db, ConfigurationRow, UUID(config_id))
        return [
            row_dict(v)
            for v in db.scalars(
                select(ConfigVersion)
                .where(ConfigVersion.configuration_id == UUID(config_id))
                .order_by(ConfigVersion.version.desc())
            )
        ]


# ── Knowledge ─────────────────────────────────────────────────────────────────

def _get_company():
    with _db() as db:
        row = db.get(Organization, organization_id())
        if not row:
            raise AppError("Active organization is missing; run database/seed.sql.", 503)
        return row.profile


def _save_company(payload):
    with _db() as db:
        row = db.get(Organization, organization_id())
        if not row:
            raise AppError("Active organization is missing; run database/seed.sql.", 503)
        row.profile = Company.model_validate(payload).model_dump(mode="json")
        row.updated_at = utcnow()
        db.commit()
        return row.profile


def _list_records(kind):
    if kind not in CATALOGUES:
        raise AppError("Unknown catalogue", 404)
    model, _ = CATALOGUES[kind]
    with _db() as db:
        return [
            row_dict(row)
            for row in db.scalars(
                select(model).where(model.organization_id == organization_id()).order_by(model.name)
            )
        ]


def _add_record(kind, payload, db):
    model, _ = CATALOGUES[kind]
    row = model(organization_id=organization_id(), name=payload.name, data=payload.model_dump(mode="json"))
    db.add(row)
    db.commit()
    return row_dict(row)


def _update_record(kind, record_id, payload, db):
    model, _ = CATALOGUES[kind]
    row = owned(db, model, record_id, lock=True)
    row.name = payload.name
    row.data = payload.model_dump(mode="json")
    db.commit()
    return row_dict(row)


def _export_csv(kind):
    if kind not in CATALOGUES:
        raise AppError("Unknown catalogue", 404)
    model, schema = CATALOGUES[kind]
    with _db() as db:
        rows = db.scalars(
            select(model).where(model.organization_id == organization_id()).order_by(model.name)
        ).all()
        return csv_export(rows, schema)


def _import_records(kind, files, file_format):
    if kind not in CATALOGUES:
        raise AppError("Unknown catalogue", 404)
    model, schema = CATALOGUES[kind]
    file_entry = files["file"]
    content = file_entry[1] if isinstance(file_entry, tuple) else file_entry.read()
    if isinstance(content, str):
        content = content.encode()
    parser = parse_excel if file_format == "excel" else parse_csv
    records = parser(content[: 5 * 1024 * 1024 + 1], schema)
    with _db() as db:
        for record in records:
            db.add(
                model(
                    organization_id=organization_id(),
                    name=record.name,
                    data=record.model_dump(mode="json"),
                )
            )
        db.commit()
    return {"imported": len(records), "mode": "append"}




# ── Platform-wide usage ───────────────────────────────────────────────────────

def _get_usage_summary(params):
    from backend.app.core.settings import Settings

    quota_minutes = Settings().minutes_quota

    with _db() as db:
        org = organization_id()

        # Per-session: recording duration + AI cost (only sessions with audio)
        sessions_rows = db.execute(
            select(
                Conversation.id.label("session_id"),
                Conversation.name.label("session_name"),
                Conversation.salesperson,
                Conversation.store,
                Conversation.created_at,
                Conversation.status,
                AudioFile.duration_seconds,
                AudioFile.size_bytes,
                func.sum(AIUsage.cost).label("ai_cost"),
                func.sum(AIUsage.input_tokens).label("input_tokens"),
                func.sum(AIUsage.output_tokens).label("output_tokens"),
            )
            .join(AudioFile, AudioFile.session_id == Conversation.id)
            .outerjoin(AIUsage, AIUsage.session_id == Conversation.id)
            .where(Conversation.organization_id == org, demo_scope(Conversation))
            .group_by(
                Conversation.id, Conversation.name, Conversation.salesperson,
                Conversation.store, Conversation.created_at, Conversation.status,
                AudioFile.duration_seconds, AudioFile.size_bytes,
            )
            .order_by(Conversation.created_at.desc())
        ).mappings().all()

        # Daily trend: sum of recording minutes per day (completed only)
        by_date = db.execute(
            select(
                cast(Conversation.created_at, Date).label("date"),
                func.count(Conversation.id).label("sessions"),
                func.sum(AudioFile.duration_seconds).label("duration_seconds"),
                func.sum(AIUsage.cost).label("ai_cost"),
            )
            .join(AudioFile, AudioFile.session_id == Conversation.id)
            .outerjoin(AIUsage, AIUsage.session_id == Conversation.id)
            .where(
                Conversation.organization_id == org,
                demo_scope(Conversation),
                Conversation.status == "completed",
            )
            .group_by(cast(Conversation.created_at, Date))
            .order_by(cast(Conversation.created_at, Date).desc())
            .limit(30)
        ).mappings().all()

    sessions = [dict(r) for r in sessions_rows]
    consumed_seconds = sum(
        r["duration_seconds"] for r in sessions if r["status"] == "completed"
    )
    consumed_minutes = consumed_seconds / 60
    remaining_minutes = max(0.0, quota_minutes - consumed_minutes)
    pct_used = min(100.0, consumed_minutes / quota_minutes * 100) if quota_minutes > 0 else 0

    daily_rows = [dict(r) for r in by_date]

    return {
        "quota_minutes": quota_minutes,
        "consumed_minutes": consumed_minutes,
        "remaining_minutes": remaining_minutes,
        "pct_used": pct_used,
        "completed_sessions": sum(1 for r in sessions if r["status"] == "completed"),
        "total_sessions": len(sessions),
        "total_ai_cost": sum(r["ai_cost"] or 0 for r in sessions),
        "sessions": sessions,
        "by_date": daily_rows,
    }
# ── Dashboard ─────────────────────────────────────────────────────────────────

def _get_dashboard(params):
    """Deprecated dashboard route, backed by the shared corrected metrics."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from backend.app.schemas.analytics import AnalyticsFilters
    from backend.app.services.analytics import report
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    query = AnalyticsFilters(start=today-timedelta(days=max(1, min(1095, int(params.get("days", 30))))-1), end=today)
    with _db() as db:
        return report(db, query, "overview").model_dump(mode="json")


# ── Platform ──────────────────────────────────────────────────────────────────

def _save_platform_settings(payload):
    settings = PlatformSettings.model_validate(payload)
    llm.require_model(settings.audio_model, "pass1")
    llm.require_model(settings.reasoning_model, "pass2")
    # Validate credentials without calling inference or persisting secrets.
    llm.options(settings.audio_model)
    llm.options(settings.reasoning_model)
    for stage in ("audio", "reasoning"):
        effort = getattr(settings, "audio_reasoning_effort" if stage == "audio" else "reasoning_effort")
        if effort is not None:
            llm.validate_reasoning_effort(getattr(settings, f"{stage}_model"), effort)
    with _db() as db:
        row = db.scalar(select(PlatformRow).where(
            PlatformRow.organization_id == organization_id(),
        ).with_for_update().execution_options(populate_existing=True))
        if row:
            saved = session_service.platform_settings(db)
            for name in ("demo_mode", "analytics_data_source"):
                if name not in payload:
                    setattr(settings, name, getattr(saved, name))
        if not row:
            row = PlatformRow(organization_id=organization_id(), settings=settings.model_dump(exclude_none=True))
            db.add(row)
        else:
            row.settings = settings.model_dump(exclude_none=True)
        db.commit()
    return settings.model_dump(exclude_none=True)

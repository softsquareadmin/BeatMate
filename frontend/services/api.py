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
    EvaluationRow,
    EvidenceRow,
    Organization,
    PlatformRow,
    ProcessingJob,
    ScheduledVisit,
    utcnow,
)
from backend.app.repositories.common import organization_id, owned, row_dict
from backend.app.schemas.configuration import Configuration, ConfigWrite, PlatformSettings
from backend.app.schemas.knowledge import Company, Product, Scheme
from backend.app.services import configurations as config_service
from backend.app.services import sessions as session_service
from backend.app.services.defaults import default_configuration
from backend.app.services.knowledge import CATALOGUES, csv_export, parse_csv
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
        return llm.discover(bool(params.get("refresh", False)))
    if path == "/platform/settings":
        with _db() as db:
            return session_service.platform_settings(db).model_dump()
    raise AppError(f"Unknown route: GET {path}", 404)


# ── POST routing ──────────────────────────────────────────────────────────────

def _route_post(path, json, data, files, headers):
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
    if m := re.fullmatch(r"/knowledge/([^/]+)/csv/import", path):
        return _import_csv(m[1], files)
    if path == "/knowledge/products":
        with _db() as db:
            return _add_record("products", Product.model_validate(json), db)
    if path == "/knowledge/schemes":
        with _db() as db:
            return _add_record("schemes", Scheme.model_validate(json), db)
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
            .where(ScheduledVisit.organization_id == organization_id(), ScheduledVisit.visit_date == visit_date)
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


def _import_csv(kind, files):
    if kind not in CATALOGUES:
        raise AppError("Unknown catalogue", 404)
    model, schema = CATALOGUES[kind]
    file_entry = files["file"]
    content = file_entry[1] if isinstance(file_entry, tuple) else file_entry.read()
    if isinstance(content, str):
        content = content.encode()
    records = parse_csv(content[: 5 * 1024 * 1024 + 1], schema)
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
    from backend.app.core.settings import get_settings
    get_settings.cache_clear()
    quota_minutes = get_settings().minutes_quota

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
            .where(Conversation.organization_id == org)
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
                Conversation.status == "completed",
            )
            .group_by(cast(Conversation.created_at, Date))
            .order_by(cast(Conversation.created_at, Date).desc())
            .limit(30)
        ).mappings().all()

    from datetime import date as _date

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
    days = int(params.get("days", 365))
    salesperson_filter = params.get("salesperson")  # comma-separated names or None

    with _db() as db:
        org = organization_id()

        from sqlalchemy import and_, text

        # All unique salespersons in this org (for the filter list)
        all_persons = [
            r[0] for r in db.execute(
                select(Conversation.salesperson)
                .where(Conversation.organization_id == org, Conversation.is_test.is_(False))
                .distinct()
                .order_by(Conversation.salesperson)
            ).all()
            if r[0]
        ]

        latest_run_sq = (
            select(
                AnalysisRun.session_id,
                AnalysisRun.id.label("run_id"),
                func.max(AnalysisRun.completed_at).label("max_completed_at"),
            )
            .where(AnalysisRun.status == "completed")
            .group_by(AnalysisRun.session_id, AnalysisRun.id)
            .subquery()
        )

        base_q = (
            select(
                Conversation.id.label("session_id"),
                Conversation.salesperson,
                Conversation.territory,
                cast(Conversation.recording_date, Date).label("rec_date"),
                AnalysisRun.id.label("run_id"),
                AnalysisRun.overall_score,
                AnalysisRun.visit_outcome,
                AnalysisRun.products_discussed_count,
                AnalysisRun.products_accepted_count,
                AudioFile.duration_seconds,
            )
            .join(AudioFile, AudioFile.session_id == Conversation.id)
            .join(latest_run_sq, latest_run_sq.c.session_id == Conversation.id)
            .join(
                AnalysisRun,
                and_(
                    AnalysisRun.session_id == Conversation.id,
                    AnalysisRun.completed_at == latest_run_sq.c.max_completed_at,
                    AnalysisRun.status == "completed",
                ),
            )
            .where(
                Conversation.organization_id == org,
                Conversation.is_test.is_(False),
                Conversation.recording_date >= func.now() - text(f"INTERVAL '{int(days)} days'"),
            )
        )
        if salesperson_filter:
            names = [s.strip() for s in salesperson_filter.split(",") if s.strip()]
            if names:
                from sqlalchemy import tuple_
                base_q = base_q.where(Conversation.salesperson.in_(names))

        rows = db.execute(base_q.order_by(Conversation.recording_date.desc())).mappings().all()
        sessions = [dict(r) for r in rows]

        # Criterion scores per run
        run_ids = [r["run_id"] for r in sessions]
        criterion_rows: list[dict] = []
        if run_ids:
            crit_data = db.execute(
                select(
                    EvaluationRow.run_id,
                    EvaluationRow.criterion_id,
                    EvaluationRow.score,
                    EvaluationRow.weight,
                    EvaluationRow.applicability,
                )
                .where(
                    EvaluationRow.run_id.in_(run_ids),
                    EvaluationRow.applicability == "applicable",
                )
            ).mappings().all()
            # Filter null scores at Python level to avoid SQLAlchemy version quirks
            criterion_rows = [dict(r) for r in crit_data if r["score"] is not None]

    # Map run_id -> salesperson
    run_to_person = {r["run_id"]: (r["salesperson"] or "Unknown") for r in sessions}

    # ── Criterion breakdown: avg per (salesperson, criterion_id) ─────────────
    crit_by_person: dict = {}
    for cr in criterion_rows:
        person = run_to_person.get(cr["run_id"], "Unknown")
        cid = cr["criterion_id"]
        key = (person, cid)
        if key not in crit_by_person:
            crit_by_person[key] = []
        crit_by_person[key].append(cr["score"])

    # Collect all criterion ids (preserve order from first occurrence)
    seen_crit: list = []
    for cr in criterion_rows:
        if cr["criterion_id"] not in seen_crit:
            seen_crit.append(cr["criterion_id"])

    criterion_heatmap: dict = {}
    for (person, cid), scores_list in crit_by_person.items():
        if person not in criterion_heatmap:
            criterion_heatmap[person] = {}
        criterion_heatmap[person][cid] = round(sum(scores_list) / len(scores_list), 1)

    # ── Overall KPIs ──────────────────────────────────────────────────────────
    scores = [r["overall_score"] for r in sessions if r["overall_score"] is not None]
    total = len(sessions)
    avg_score = round(sum(scores) / len(scores), 1) if scores else None

    total_discussed = sum(r["products_discussed_count"] or 0 for r in sessions)
    total_accepted = sum(r["products_accepted_count"] or 0 for r in sessions)
    acceptance_rate = round(total_accepted / total_discussed * 100) if total_discussed else 0

    outcome_counts: dict = {}
    for r in sessions:
        o = r["visit_outcome"] or "unknown"
        outcome_counts[o] = outcome_counts.get(o, 0) + 1

    # ── Per-salesperson aggregation ───────────────────────────────────────────
    by_person: dict = {}
    for r in sessions:
        name = r["salesperson"] or "Unknown"
        if name not in by_person:
            by_person[name] = {
                "salesperson": name,
                "sessions": 0,
                "scores": [],
                "outcomes": {},
                "products_discussed": 0,
                "products_accepted": 0,
                "duration_seconds": 0.0,
            }
        p = by_person[name]
        p["sessions"] += 1
        if r["overall_score"] is not None:
            p["scores"].append(r["overall_score"])
        o = r["visit_outcome"] or "unknown"
        p["outcomes"][o] = p["outcomes"].get(o, 0) + 1
        p["products_discussed"] += r["products_discussed_count"] or 0
        p["products_accepted"] += r["products_accepted_count"] or 0
        p["duration_seconds"] += r["duration_seconds"] or 0.0

    leaderboard = []
    for name, p in by_person.items():
        avg = round(sum(p["scores"]) / len(p["scores"]), 1) if p["scores"] else None
        disc = p["products_discussed"]
        acc = p["products_accepted"]
        leaderboard.append({
            "salesperson": name,
            "sessions": p["sessions"],
            "avg_score": avg,
            "positive_outcomes": p["outcomes"].get("positive_outcome", 0),
            "negative_outcomes": p["outcomes"].get("negative_outcome", 0),
            "neutral_outcomes": p["outcomes"].get("neutral_outcome", 0),
            "products_discussed": disc,
            "products_accepted": acc,
            "acceptance_rate": round(acc / disc * 100) if disc else 0,
            "avg_duration_min": round(p["duration_seconds"] / 60 / p["sessions"], 1) if p["sessions"] else 0.0,
            "criterion_scores": criterion_heatmap.get(name, {}),
        })
    leaderboard.sort(key=lambda x: (x["avg_score"] is None, -(x["avg_score"] or 0)))

    # ── Daily trend ───────────────────────────────────────────────────────────
    daily: dict = {}
    for r in sessions:
        d = str(r["rec_date"])[:10]
        if d not in daily:
            daily[d] = {"date": d, "sessions": 0, "scores": []}
        daily[d]["sessions"] += 1
        if r["overall_score"] is not None:
            daily[d]["scores"].append(r["overall_score"])

    trend = sorted(
        [
            {
                "date": d,
                "sessions": v["sessions"],
                "avg_score": round(sum(v["scores"]) / len(v["scores"]), 1) if v["scores"] else None,
            }
            for d, v in daily.items()
        ],
        key=lambda x: x["date"],
    )

    top = leaderboard[0]["salesperson"] if leaderboard else None
    positive = outcome_counts.get("positive_outcome", 0)
    positive_rate = round(positive / total * 100) if total else 0

    return {
        "total_sessions": total,
        "avg_score": avg_score,
        "top_performer": top,
        "positive_rate": positive_rate,
        "acceptance_rate": acceptance_rate,
        "total_discussed": total_discussed,
        "total_accepted": total_accepted,
        "outcome_distribution": outcome_counts,
        "leaderboard": leaderboard,
        "trend": trend,
        "criterion_ids": seen_crit,
        "salespersons": all_persons,
    }


# ── Platform ──────────────────────────────────────────────────────────────────

def _save_platform_settings(payload):
    settings = PlatformSettings.model_validate(payload)
    llm.require_model(settings.audio_model, "pass1")
    llm.require_model(settings.reasoning_model, "pass2")
    with _db() as db:
        row = db.get(PlatformRow, organization_id())
        if not row:
            row = PlatformRow(organization_id=organization_id(), settings=settings.model_dump())
            db.add(row)
        else:
            row.settings = settings.model_dump()
        db.commit()
    return settings.model_dump()

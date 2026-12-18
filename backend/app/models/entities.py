from datetime import date, datetime, time, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Identity:
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid4, server_default=text("gen_random_uuid()")
    )


class Organization(Identity, Base):
    __tablename__ = "organizations"
    profile: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProductRow(Identity, Base):
    __tablename__ = "products"
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    data: Mapped[dict] = mapped_column(JSONB)


class SchemeRow(Identity, Base):
    __tablename__ = "schemes"
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    data: Mapped[dict] = mapped_column(JSONB)


class ConfigurationRow(Identity, Base):
    __tablename__ = "configurations"
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    definition: Mapped[dict] = mapped_column(JSONB)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    published_version: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConfigVersion(Identity, Base):
    __tablename__ = "configuration_versions"
    __table_args__ = (UniqueConstraint("configuration_id", "version"),)
    configuration_id: Mapped[UUID] = mapped_column(
        ForeignKey("configurations.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict] = mapped_column(JSONB)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlatformRow(Base):
    __tablename__ = "platform_settings"
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    settings: Mapped[dict] = mapped_column(JSONB)


class Conversation(Identity, Base):
    __tablename__ = "sessions"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key"),
        Index("ix_sessions_demo_scope", "organization_id", "is_demo", "created_at"),
    )
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(300))
    salesperson: Mapped[str] = mapped_column(String(200))
    store: Mapped[str] = mapped_column(String(200))
    outlet_type: Mapped[str] = mapped_column(String(20), default="retailer", server_default="retailer")
    address: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    language: Mapped[str] = mapped_column(String(100))
    conversation_type: Mapped[str] = mapped_column(String(200))
    territory: Mapped[str] = mapped_column(String(200), default="")
    recording_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consent: Mapped[bool] = mapped_column(Boolean)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(40), default="uploading", index=True)
    consent_recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ScheduledVisit(Identity, Base):
    __tablename__ = "scheduled_visits"
    __table_args__ = (
        Index("ix_scheduled_visits_demo_scope", "organization_id", "is_demo", "visit_date"),
        CheckConstraint("status IN ('pending', 'completed')", name="scheduled_visits_status_valid"),
        CheckConstraint("session_mode IN ('live', 'recording')", name="scheduled_visits_mode_valid"),
        CheckConstraint("status <> 'completed' OR session_mode IS NOT NULL",
                        name="scheduled_visits_completed_has_mode"),
    )
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    visit_date: Mapped[date] = mapped_column(Date, index=True)
    store: Mapped[str] = mapped_column(String(200))
    address: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    salesperson: Mapped[str] = mapped_column(String(200), default="", server_default="")
    configuration_id: Mapped[UUID | None] = mapped_column(ForeignKey("configurations.id"))
    visit_time: Mapped[time | None] = mapped_column(Time)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    session_mode: Mapped[str | None] = mapped_column(String(20))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, server_default=text("now()"))


class AudioFile(Identity, Base):
    __tablename__ = "audio_files"
    __table_args__ = (
        CheckConstraint("size_bytes > 0 AND duration_seconds > 0", name="valid_audio_metadata"),
    )
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), unique=True)
    bucket: Mapped[str] = mapped_column(String(200))
    object_path: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    duration_seconds: Mapped[float] = mapped_column(Float)
    checksum: Mapped[str] = mapped_column(String(64))
    original_filename: Mapped[str] = mapped_column(String(300))


class EvidenceRow(Identity, Base):
    __tablename__ = "conversation_evidence"
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), unique=True)
    package: Mapped[dict] = mapped_column(JSONB)
    input_snapshot: Mapped[dict] = mapped_column(JSONB)
    model_alias: Mapped[str] = mapped_column(String(200))
    provider_model: Mapped[str | None] = mapped_column(String(300))
    prompt_version: Mapped[str] = mapped_column(String(80))
    schema_version: Mapped[str] = mapped_column(String(20), default="2.0", server_default="2.0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SpeakerRow(Identity, Base):
    __tablename__ = "speakers"
    __table_args__ = (UniqueConstraint("session_id", "speaker_id"),)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    speaker_id: Mapped[str] = mapped_column(String(100))
    data: Mapped[dict] = mapped_column(JSONB)


class TranscriptRow(Identity, Base):
    __tablename__ = "transcript_segments"
    __table_args__ = (
        UniqueConstraint("session_id", "segment_id"),
        CheckConstraint(
            "(start_seconds IS NULL AND end_seconds IS NULL) OR "
            "(start_seconds IS NOT NULL AND end_seconds IS NOT NULL "
            "AND start_seconds >= 0 AND end_seconds > start_seconds)", name="valid_segment_timestamps"
        ),
    )
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    segment_id: Mapped[str] = mapped_column(String(100))
    speaker_id: Mapped[str] = mapped_column(String(100))
    # Original-recording speech boundaries; nullable for untimed historical evidence.
    start_seconds: Mapped[float | None] = mapped_column(Float)
    end_seconds: Mapped[float | None] = mapped_column(Float)
    data: Mapped[dict] = mapped_column(JSONB)


class AnalysisRun(Identity, Base):
    __tablename__ = "analysis_runs"
    __table_args__ = (Index("ix_analysis_runs_visit_outcome", "visit_outcome", postgresql_where=text("status = 'completed'")),)
    __table_args__ = (Index("ix_analysis_runs_visit_outcome", "visit_outcome", postgresql_where=text("status = 'completed'")),)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    configuration_id: Mapped[UUID] = mapped_column(ForeignKey("configurations.id"), index=True)
    configuration_version: Mapped[int | None] = mapped_column(Integer)
    config_snapshot: Mapped[dict] = mapped_column(JSONB)
    knowledge_snapshot: Mapped[dict] = mapped_column(JSONB)
    settings_snapshot: Mapped[dict] = mapped_column(JSONB)
    supplementary_data: Mapped[dict] = mapped_column(JSONB, default=dict)
    prompt_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    evidence_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("conversation_evidence.id", ondelete="SET NULL")
    )
    model_alias: Mapped[str] = mapped_column(String(200))
    provider_model: Mapped[str | None] = mapped_column(String(300))
    prompt_version: Mapped[str] = mapped_column(String(80), default="business-v1")
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True)
    overall_score: Mapped[float | None] = mapped_column(Float)
    analysis_schema_version: Mapped[str | None] = mapped_column(String(20))
    analysis_policy_version: Mapped[int | None] = mapped_column(Integer)
    analysis_policy_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    presentation_policy_version: Mapped[int | None] = mapped_column(Integer)
    visit_outcome: Mapped[str | None] = mapped_column(String(50))
    products_discussed_count: Mapped[int | None] = mapped_column(Integer)
    products_accepted_count: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AnalysisResult(Base):
    __tablename__ = "analysis_results"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), primary_key=True)
    response: Mapped[dict] = mapped_column(JSONB)


class EvaluationRow(Identity, Base):
    __tablename__ = "evaluation_results"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    criterion_id: Mapped[str] = mapped_column(String(100))
    applicability: Mapped[str] = mapped_column(String(40))
    score: Mapped[float | None] = mapped_column(Float)
    weight: Mapped[float] = mapped_column(Float)
    data: Mapped[dict] = mapped_column(JSONB)


class EvidenceReference(Identity, Base):
    __tablename__ = "evidence_references"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    finding_id: Mapped[str] = mapped_column(String(100))
    segment_id: Mapped[str] = mapped_column(String(100))


class ProcessingJob(Identity, Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (
        Index("ix_jobs_claim", "status", "available_at", "lease_until"),
        CheckConstraint("attempt >= 0 AND max_attempts >= 1", name="valid_job_attempts"),
    )
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), unique=True)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True)
    stage: Mapped[str] = mapped_column(String(80), default="queued")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=1)
    lease_token: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AIUsage(Identity, Base):
    __tablename__ = "ai_usage"
    session_id: Mapped[UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(80))
    model_alias: Mapped[str] = mapped_column(String(200))
    provider_model: Mapped[str | None] = mapped_column(String(300))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost: Mapped[float | None] = mapped_column(Float)
    duration_seconds: Mapped[float] = mapped_column(Float)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReportExport(Identity, Base):
    __tablename__ = "report_exports"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    bucket: Mapped[str] = mapped_column(String(200))
    object_path: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GatewayFile(Identity, Base):
    """Provider file cleanup references; retain the original table name for existing databases."""

    __tablename__ = "gateway_files"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(40), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

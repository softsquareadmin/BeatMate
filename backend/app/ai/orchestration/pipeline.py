import json
import time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ai.prompts import audio_understanding, business_analysis
from backend.app.ai.validation.business import DuplicateProductConflict, validate_business
from backend.app.ai.validation.results import validate_evidence
from backend.app.core.analysis_policy import analysis_policy
from backend.app.core.errors import AppError, LeaseLost
from backend.app.integrations.litellm.client import LLMError, llm
from backend.app.integrations.supabase.storage import Storage
from backend.app.models.entities import (
    AIUsage,
    AnalysisResult,
    AnalysisRun,
    AudioFile,
    Conversation,
    EvaluationRow,
    EvidenceRow,
    GatewayFile,
    SpeakerRow,
    TranscriptRow,
    utcnow,
)
from backend.app.repositories.jobs import fenced
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.configuration import Configuration
from backend.app.schemas.evidence import EvidencePackage
from backend.app.services.business_report import business_metrics
from backend.app.services.media import prepare_audio


class Pipeline:
    def __init__(self, engine, job_id, token, llm_client=None, storage_factory=Storage):
        self.engine, self.job_id, self.token = engine, job_id, token
        self.llm = llm_client or llm
        self.storage_factory = storage_factory

    def stage(self, stage):
        with Session(self.engine) as db:
            job = fenced(db, self.job_id, self.token)
            job.stage = stage
            run = db.get(AnalysisRun, job.run_id)
            run.status = stage
            db.get(Conversation, job.session_id).status = stage
            db.commit()

    def save_prompt(self, stage, messages, schema, model, audio):
        from copy import deepcopy

        sanitized = deepcopy(messages)
        for message in sanitized:
            if isinstance(message["content"], list):
                message["content"] = [
                    {"type": "input_audio", "storage_path": audio.object_path, "checksum": audio.checksum}
                    if part.get("type") in {"input_audio", "file"}
                    else part
                    for part in message["content"]
                ]
        with Session(self.engine) as db:
            job = fenced(db, self.job_id, self.token)
            run = db.get(AnalysisRun, job.run_id)
            run.prompt_snapshot = {
                **(run.prompt_snapshot or {}),
                stage: {
                    "messages": sanitized,
                    "schema": schema.model_json_schema(),
                    "max_output_tokens": model["max_output_tokens"],
                },
            }
            db.commit()

    @contextmanager
    def audio_content(self, data, audio_format, model, run_id, alias):
        if len(data) <= model["max_audio_bytes"]:
            yield self.llm.audio_part(data, audio_format)
            return
        if model.get("transport") not in {"provider_files", "managed_files"}:
            raise AppError(
                "Audio exceeds the inline input limit. Enable provider_files for a verified SDK model or use a shorter recording."
            )
        file_id = self.llm.upload_file(alias, data, audio_format)
        reference_id = None
        try:
            with Session(self.engine) as db:
                fenced(db, self.job_id, self.token)
                row = GatewayFile(run_id=run_id, file_id=file_id)
                db.add(row)
                db.flush()
                reference_id = row.id
                db.commit()
            yield self.llm.file_part(file_id)
        finally:
            status = "deleted"
            try:
                self.llm.delete_file(file_id)
            except LLMError:
                status = "pending"
            if reference_id:
                with Session(self.engine) as db:
                    row = db.get(GatewayFile, reference_id)
                    if row:
                        row.status = status
                        db.commit()

    def call(self, alias, stage, messages, schema, model, run_id, session_id, attempt, validator=None):
        started = time.monotonic()
        metrics = {}
        error = None
        try:
            parsed, metrics = self.llm.complete(alias, messages, schema, model["max_output_tokens"])
            if validator:
                parsed = validator(parsed)
            return parsed, metrics
        except Exception as exc:
            error = exc
            metrics = getattr(exc, "metrics", None) or metrics
            if isinstance(exc, AppError) and not isinstance(exc, LLMError):
                metrics["details"] = {**metrics.get("details", {}), "validation_failure": True}
            raise
        finally:
            with Session(self.engine) as db:
                fenced(db, self.job_id, self.token)
                db.add(
                    AIUsage(
                        session_id=session_id,
                        run_id=run_id,
                        stage=stage,
                        model_alias=alias,
                        provider_model=metrics.get("provider_model"),
                        input_tokens=metrics.get("input_tokens"),
                        output_tokens=metrics.get("output_tokens"),
                        cost=metrics.get("cost"),
                        duration_seconds=time.monotonic() - started,
                        retry_count=attempt - 1,
                        status="failed" if error else "completed",
                        error=str(error)[:1000] if error else None,
                        details=metrics.get("details", {}),
                    )
                )
                db.commit()

    def process(self):
        with Session(self.engine, expire_on_commit=False) as db:
            job = fenced(db, self.job_id, self.token)
            run = db.get(AnalysisRun, job.run_id)
            session = db.get(Conversation, job.session_id)
            audio = db.scalar(select(AudioFile).where(AudioFile.session_id == session.id))
            evidence_row = db.scalar(select(EvidenceRow).where(EvidenceRow.session_id == session.id))
            policy = run.analysis_policy_snapshot or analysis_policy()
            config = Configuration.model_validate(run.config_snapshot, context={"backend_policy": policy})
            run.config_snapshot = config.model_dump(mode="json")
            run.analysis_policy_snapshot = policy
            run.analysis_policy_version = policy["version"]
            run.presentation_policy_version = policy["presentation_version"]
            run.analysis_schema_version = "2.0"
            run.prompt_version = business_analysis.PROMPT_VERSION
            metadata = {
                "name": session.name,
                "salesperson": session.salesperson,
                "store": session.store,
                "address": session.address,
                "language_hint": session.language,
                "conversation_type": session.conversation_type,
                "recording_date": session.recording_date.isoformat(),
                "duration_seconds": audio.duration_seconds,
            }
            # Release transaction and row locks before external IO.
            db.commit()
        if not evidence_row:
            self.stage("extracting")
            alias = run.settings_snapshot["audio_model"]
            model = self.llm.require_model(alias, "pass1")
            if audio.duration_seconds > model["max_audio_seconds"]:
                raise AppError(
                    "Recording exceeds this deployment's verified audio duration limit. Upload a shorter recording."
                )
            with self.storage_factory() as storage:
                data = storage.download(audio.bucket, audio.object_path)
            data, audio_format = prepare_audio(data, Path(audio.original_filename).suffix.lower(), model)
            messages = audio_understanding.messages(run.config_snapshot, run.knowledge_snapshot, metadata)
            with self.audio_content(data, audio_format, model, run.id, alias) as part:
                messages[-1]["content"].append(part)
                self.save_prompt("pass1", messages, EvidencePackage, model, audio)
                package, metrics = self.call(
                    alias, "pass1", messages, EvidencePackage, model, run.id, session.id, job.attempt
                )
            del data, messages
            self.stage("validating_evidence")
            validate_evidence(package, audio.duration_seconds, run.config_snapshot["roles"])
            with Session(self.engine) as db:
                fenced(db, self.job_id, self.token)
                evidence_row = EvidenceRow(
                    session_id=session.id,
                    package=package.model_dump(mode="json"),
                    input_snapshot={
                        "configuration": run.config_snapshot,
                        "knowledge": run.knowledge_snapshot,
                        "metadata": metadata,
                    },
                    model_alias=alias,
                    provider_model=metrics.get("provider_model"),
                    prompt_version=audio_understanding.PROMPT_VERSION,
                )
                db.add(evidence_row)
                db.flush()
                evidence_id = evidence_row.id
                for speaker in package.speakers:
                    db.add(
                        SpeakerRow(
                            session_id=session.id, speaker_id=speaker.speaker_id, data=speaker.model_dump()
                        )
                    )
                for segment in package.segments:
                    db.add(
                        TranscriptRow(
                            session_id=session.id,
                            segment_id=segment.segment_id,
                            speaker_id=segment.speaker_id,
                            start_seconds=segment.start_seconds,
                            end_seconds=segment.end_seconds,
                            data=segment.model_dump(),
                        )
                    )
                db.get(AnalysisRun, run.id).evidence_id = evidence_id
                db.commit()
        else:
            package = EvidencePackage.model_validate(evidence_row.package)
            evidence_id = evidence_row.id
        self.stage("analyzing")
        alias = run.settings_snapshot["reasoning_model"]
        model = self.llm.require_model(alias, "pass2")
        messages = business_analysis.messages(
            config.model_dump(mode="json"), package.model_dump(mode="json"), run.knowledge_snapshot, metadata
        )
        self.save_prompt("pass2", messages, BusinessAnalysisResponse, model, audio)
        # A deliberately conservative bound catches large inputs without silent transcript truncation.
        request_size = len(json.dumps({"messages": messages, "schema": BusinessAnalysisResponse.model_json_schema()}).encode())
        if request_size > model["capabilities"]["max_input_tokens"] * 2:
            raise AppError(
                "Evidence exceeds the selected reasoning model's context budget. Choose a larger-context deployment."
            )
        result, metrics = self.analyze_business(
            alias, messages, model, run, session, job.attempt, config, audio,
        )
        self.stage("calculating_scores")
        metrics_summary = business_metrics(result, config)
        score = metrics_summary["overall_score"]
        self.stage("preparing_report")
        with Session(self.engine) as db:
            job = fenced(db, self.job_id, self.token)
            current = db.get(AnalysisRun, run.id)
            current.evidence_id, current.provider_model = evidence_id, metrics.get("provider_model")
            current.visit_outcome = metrics_summary["visit_outcome"]
            current.products_discussed_count = metrics_summary["products_discussed"]
            current.products_accepted_count = metrics_summary["products_accepted"]
            current.overall_score, current.status, current.completed_at, current.error = (
                score,
                "completed",
                utcnow(),
                None,
            )
            db.add(AnalysisResult(run_id=run.id, response=result.model_dump(mode="json")))
            weights = {c.id: c.weight for c in config.criteria}
            for evaluation in result.evaluations:
                db.add(
                    EvaluationRow(
                        run_id=run.id,
                        criterion_id=evaluation.criterion_id,
                        applicability=evaluation.applicability,
                        score=evaluation.score,
                        weight=weights[evaluation.criterion_id],
                        data=evaluation.model_dump(),
                    )
                )
            job.status, job.stage, job.error = "completed", "completed", None
            job.lease_until, job.lease_token = None, None
            db.get(Conversation, session.id).status = "completed"
            db.commit()

    def analyze_business(self, alias, messages, model, run, session, attempt, config, audio):
        def analyze(request, request_attempt):
            return self.call(
                alias, "pass2", request, BusinessAnalysisResponse, model, run.id, session.id, request_attempt,
                validator=lambda result: validate_business(result, config, run.knowledge_snapshot),
            )

        try:
            return analyze(messages, attempt)
        except DuplicateProductConflict as error:
            corrected = [*messages, {
                "role": "user",
                "content": "The previous analysis failed validation: " + error.message
                + " Regenerate the complete analysis from the original conversation above. Return exactly one "
                "record per product/pack, reconcile changing decisions using chronology, and update every related "
                "product reference. Preserve supported details; use unknown/null for unresolved ambiguity. "
                "Return the full structured response, not a patch.",
            }]
            # Only one correction request. Each request keeps its own usage and validation status.
            self.save_prompt("pass2", corrected, BusinessAnalysisResponse, model, audio)
            return analyze(corrected, attempt + 1)

    def fail(self, error):
        if isinstance(error, LeaseLost):
            return
        with Session(self.engine) as db:
            job = fenced(db, self.job_id, self.token)
            retryable = isinstance(error, LLMError) and error.transient and job.attempt < job.max_attempts
            message = (
                error.message
                if isinstance(error, AppError)
                else "Processing failed unexpectedly. Check worker logs and retry this run."
            )
            job.status, job.error = ("queued" if retryable else "failed"), message
            job.available_at = utcnow() + timedelta(seconds=min(60, 5 * 2**job.attempt))
            job.lease_token, job.lease_until = None, None
            run = db.get(AnalysisRun, job.run_id)
            run.status, run.error = job.status, message
            db.get(Conversation, job.session_id).status = job.status
            db.commit()

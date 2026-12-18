"""Temporary pass-2 previews, with explicit saving as an independent session."""

import copy
import io
import json
import time
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select, text

from backend.app.ai.orchestration.corrections import combined_metrics, validate_response
from backend.app.ai.prompts import business_analysis
from backend.app.ai.validation.business import validate_business
from backend.app.core.analysis_policy import analysis_policy
from backend.app.core.errors import AppError
from backend.app.integrations.litellm.client import LLMError, llm
from backend.app.integrations.litellm.response_schema import response_json_schema
from backend.app.integrations.supabase.storage import Storage
from backend.app.models.entities import (
    AIUsage,
    AnalysisResult,
    AnalysisRun,
    AudioFile,
    Conversation,
    EvaluationRow,
    EvidenceRow,
    SpeakerRow,
    TranscriptRow,
    utcnow,
)
from backend.app.repositories.common import organization_id, owned
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.configuration import Configuration
from backend.app.schemas.evidence import EVIDENCE_SCHEMA_VERSION, EvidencePackage
from backend.app.services.business_report import business_metrics
from backend.app.services.report_presentation import report_presentation


def load_input(db, session_id, source_run_id=None):
    try:
        session_id = UUID(str(session_id))
        source_run_id = UUID(str(source_run_id)) if source_run_id else None
    except ValueError:
        raise AppError("Enter a valid session ID (UUID).") from None
    session = owned(db, Conversation, session_id)
    evidence = db.scalar(select(EvidenceRow).where(EvidenceRow.session_id == session.id))
    if not evidence:
        raise AppError("This session has no saved first-pass evidence. No model was called.")
    query = select(AnalysisRun).where(AnalysisRun.session_id == session.id)
    if source_run_id:
        query = query.where(AnalysisRun.id == source_run_id)
    source = db.scalar(query.order_by(AnalysisRun.created_at.desc()).limit(1))
    if not source:
        raise AppError("No analysis context exists for this session.", 404)
    policy = source.analysis_policy_snapshot or analysis_policy()
    config = Configuration.model_validate(source.config_snapshot, context={"backend_policy": policy})
    package = EvidencePackage.model_validate(evidence.package)
    # Reuse the original context; changes in current catalogues/defaults must not
    # change the input between model comparisons.
    metadata = evidence.input_snapshot.get("metadata", {})
    if source.knowledge_snapshot.get("outlet_type"):
        metadata = {**metadata, "outlet_type": source.knowledge_snapshot["outlet_type"]}
    return {
        "session_id": str(session.id),
        "session_name": session.name,
        "source_run_id": str(source.id),
        "evidence_id": str(evidence.id),
        "configuration_id": str(source.configuration_id),
        "configuration_version": source.configuration_version,
        "settings": copy.deepcopy(source.settings_snapshot),
        "config": config.model_dump(mode="json"),
        "policy": policy,
        "knowledge": source.knowledge_snapshot,
        "metadata": metadata,
        "package": package.model_dump(mode="json"),
    }


def run_test(context, model_alias, client=None, reasoning_effort=None):
    client = client or llm
    # Validate evidence before doing anything that could incur model charges.
    package = EvidencePackage.model_validate(context["package"])
    config = Configuration.model_validate(context["config"], context={"backend_policy": context["policy"]})
    model = client.require_model(model_alias, "pass2")
    client.options(model_alias)
    if reasoning_effort is not None:
        client.validate_reasoning_effort(model_alias, reasoning_effort)
    messages = business_analysis.messages(
        config.model_dump(mode="json"), package.model_dump(mode="json"), context["knowledge"], context["metadata"]
    )
    output_schema = response_json_schema(BusinessAnalysisResponse, model.get("model", model_alias))
    request_size = len(json.dumps({"messages": messages, "schema": output_schema}).encode())
    if request_size > model["capabilities"]["max_input_tokens"] * 2:
        raise AppError("Evidence exceeds this model's context budget. Choose a larger-context model.")
    result = {
        "test_id": str(uuid4()),
        "context": copy.deepcopy(context),
        "session_id": context["session_id"],
        "source_run_id": context["source_run_id"],
        "evidence_id": context["evidence_id"],
        "model_alias": model_alias,
        "reasoning_effort": reasoning_effort,
        "prompt_version": business_analysis.PROMPT_VERSION,
        "request": {"messages": copy.deepcopy(messages), "schema": output_schema,
                    "max_output_tokens": model["max_output_tokens"],
                    "reasoning_effort": reasoning_effort or model.get("default_reasoning_effort")},
        "status": "failed",
        "output": None,
        "metrics": {},
        "error": None,
    }
    started = time.monotonic()
    attempt = {"request": result["request"], "output": None, "metrics": {}, "status": "failed", "error": None}
    result["attempts"] = [attempt]
    try:
        options = {"reasoning_effort": reasoning_effort} if reasoning_effort is not None else {}
        output, metrics = client.complete(
            model_alias, messages, BusinessAnalysisResponse, model["max_output_tokens"], **options
        )
        attempt["output"] = output.model_dump(mode="json")
        attempt["metrics"] = copy.deepcopy(metrics)
        try:
            validated = validate_response(output, config, context["knowledge"])
        except AppError as error:
            attempt["status"] = "validation_failed"
            attempt["error"] = error.message
            attempt["metrics"]["details"] = {
                **attempt["metrics"].get("details", {}), "validation_failure": True,
            }
        else:
            result["report"] = preview_report(context, validated)
            result["reference_repairs"] = _reference_repairs(attempt["output"], validated)
            attempt["status"] = "passed"
    except LLMError as error:
        attempt["error"] = error.message
        attempt["metrics"] = copy.deepcopy(error.metrics)
    finally:
        attempt["duration_seconds"] = time.monotonic() - started
    last = result["attempts"][-1]
    result.update(status=last["status"], error=last["error"], output=last["output"])
    result["metrics"] = combined_metrics(result["attempts"])
    result["elapsed_seconds"] = round(time.monotonic() - started, 2)
    return result


def _reference_repairs(raw, validated):
    original = {row["scheme_id"]: row.get("catalogue_scheme_id") for row in raw.get("schemes", [])}
    return [
        {"scheme_id": row.scheme_id, "supplied_id": original[row.scheme_id],
         "catalogue_scheme_id": row.catalogue_scheme_id}
        for row in validated.schemes
        if original[row.scheme_id] != row.catalogue_scheme_id
    ]


def revalidate_result(result, context):
    """Recheck a temporary response locally; retain raw output and all provider usage."""
    if result.get("status") != "validation_failed" or not result.get("output"):
        raise AppError("Only a retained response that failed validation can be revalidated.")
    if any(result.get(key) != context[key] for key in ("session_id", "source_run_id", "evidence_id")):
        raise AppError("The saved evidence changed. Load the conversation again before testing.", 409)
    updated = copy.deepcopy(result)
    updated["context"] = copy.deepcopy(context)
    config = Configuration.model_validate(context["config"], context={"backend_policy": context["policy"]})
    try:
        validated = validate_response(
            BusinessAnalysisResponse.model_validate(updated["output"]), config, context["knowledge"],
        )
    except (AppError, ValidationError) as error:
        updated.update(status="validation_failed", error=str(error))
        updated.pop("report", None)
        updated.pop("reference_repairs", None)
    else:
        updated.update(status="passed", error=None, report=preview_report(context, validated))
        updated["reference_repairs"] = _reference_repairs(updated["output"], validated)
    updated["revalidation"] = {"status": updated["status"], "error": updated["error"], "additional_ai_calls": 0}
    return updated


def preview_report(context, output):
    """Use the same deterministic report builder as saved production reports."""
    config = Configuration.model_validate(context["config"], context={"backend_policy": context["policy"]})
    metrics = business_metrics(output, config)
    presentation = report_presentation(
        context["config"], output.model_dump(mode="json"), metrics["overall_score"],
        context["policy"], context["knowledge"],
    )
    metadata = context["metadata"]
    presentation["metadata"] = {
        "store": metadata.get("store", ""), "salesperson": metadata.get("salesperson", ""),
        "outlet_type": metadata.get("outlet_type", "retailer"),
        "address": metadata.get("address", ""), "recording_date": metadata.get("recording_date"),
        "duration_seconds": metadata.get("duration_seconds"), "configuration_name": config.name,
    }
    return {"presentation": presentation, "analysis": output.model_dump(mode="json")}


def save_result(db, result, storage_factory=Storage):
    """Save once per test, without inference or changing the source session."""
    if result.get("status") != "passed":
        raise AppError("Only a test that passed validation can be saved.")
    context = result["context"]
    test_id = UUID(result["test_id"])
    source = owned(db, Conversation, UUID(context["session_id"]), lock=True)
    # Serialize duplicate saves, including a response lost after a successful commit.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
               {"key": f"{organization_id()}:model-test:{test_id}"})
    existing = db.scalar(select(Conversation).where(
        Conversation.organization_id == organization_id(), Conversation.idempotency_key == f"model-test:{test_id}"
    ))
    if existing:
        if existing.is_demo != source.is_demo:
            raise AppError("This test was already saved in another data mode.", 409)
        run_id = db.scalar(select(AnalysisRun.id).where(AnalysisRun.session_id == existing.id))
        return {"session_id": str(existing.id), "run_id": str(run_id)}
    config = Configuration.model_validate(context["config"], context={"backend_policy": context["policy"]})
    package = EvidencePackage.model_validate(context["package"])
    output = validate_business(BusinessAnalysisResponse.model_validate(result["output"]), config, context["knowledge"])
    metrics = business_metrics(output, config)
    original_evidence = db.scalar(select(EvidenceRow).where(
        EvidenceRow.id == UUID(context["evidence_id"]), EvidenceRow.session_id == source.id
    ))
    source_run = db.scalar(select(AnalysisRun).where(
        AnalysisRun.id == UUID(context["source_run_id"]), AnalysisRun.session_id == source.id
    ))
    audio = db.scalar(select(AudioFile).where(AudioFile.session_id == source.id))
    if not original_evidence or not source_run or not audio:
        raise AppError("The source recording or analysis context is no longer available.", 404)
    new_id, run_id, evidence_id = uuid4(), uuid4(), uuid4()
    session_fields = {name: getattr(source, name) for name in (
        "salesperson", "store", "address", "language", "conversation_type", "territory",
        "recording_date", "consent", "consent_recorded_at",
    )}
    session_fields["outlet_type"] = (
        context["knowledge"].get("outlet_type") or context["metadata"].get("outlet_type")
        or getattr(source, "outlet_type", None) or "retailer"
    )
    db.add(Conversation(
        id=new_id, organization_id=source.organization_id, idempotency_key=f"model-test:{test_id}",
        request_fingerprint=test_id.hex.ljust(64, "0"),
        name=f"{context['session_name'][:200]} · Model test · {result['model_alias']}"[:300],
        status="completed", is_test=False, is_demo=source.is_demo, **session_fields,
    ))
    db.flush()
    db.add(EvidenceRow(
        id=evidence_id, session_id=new_id, package=package.model_dump(mode="json"),
        input_snapshot=copy.deepcopy(original_evidence.input_snapshot), model_alias=original_evidence.model_alias,
        provider_model=original_evidence.provider_model, prompt_version=original_evidence.prompt_version,
        schema_version=EVIDENCE_SCHEMA_VERSION,
    ))
    for speaker in package.speakers:
        db.add(SpeakerRow(session_id=new_id, speaker_id=speaker.speaker_id, data=speaker.model_dump()))
    for segment in package.segments:
        db.add(TranscriptRow(
            session_id=new_id, segment_id=segment.segment_id, speaker_id=segment.speaker_id,
            data=segment.model_dump(),
        ))
    db.flush()
    settings = {**context["settings"], "reasoning_model": result["model_alias"]}
    settings.pop("reasoning_effort", None)
    if result.get("reasoning_effort") is not None:
        settings["reasoning_effort"] = result["reasoning_effort"]
    provenance = {"source_session_id": str(source.id), "source_run_id": str(source_run.id),
                  "source_evidence_id": str(original_evidence.id), "test_id": str(test_id)}
    if result.get("revalidation"):
        provenance["revalidation"] = copy.deepcopy(result["revalidation"])
    if result.get("reference_repairs"):
        provenance["reference_repairs"] = copy.deepcopy(result["reference_repairs"])
    db.add(AnalysisRun(
        id=run_id, session_id=new_id, configuration_id=source_run.configuration_id,
        configuration_version=context["configuration_version"], config_snapshot=copy.deepcopy(context["config"]),
        knowledge_snapshot=copy.deepcopy(context["knowledge"]), settings_snapshot=settings,
        supplementary_data={"model_test": provenance}, evidence_id=evidence_id,
        prompt_snapshot={"pass2": copy.deepcopy(result["request"])},
        model_alias=result["model_alias"], provider_model=result["metrics"].get("provider_model"),
        prompt_version=result["prompt_version"], status="completed", completed_at=utcnow(),
        analysis_schema_version="2.0", analysis_policy_version=context["policy"]["version"],
        analysis_policy_snapshot=copy.deepcopy(context["policy"]),
        presentation_policy_version=context["policy"]["presentation_version"],
        overall_score=metrics["overall_score"], visit_outcome=metrics["visit_outcome"],
        products_discussed_count=metrics["products_discussed"], products_accepted_count=metrics["products_accepted"],
    ))
    db.flush()
    db.add(AnalysisResult(run_id=run_id, response=output.model_dump(mode="json")))
    weights = {c.id: c.weight for c in config.criteria}
    for evaluation in output.evaluations:
        db.add(EvaluationRow(run_id=run_id, criterion_id=evaluation.criterion_id,
                             applicability=evaluation.applicability, score=evaluation.score,
                             weight=weights[evaluation.criterion_id], data=evaluation.model_dump()))
    attempts = result.get("attempts") or [{
        "metrics": result["metrics"], "duration_seconds": result["elapsed_seconds"],
        "status": "passed", "error": None,
    }]
    for index, attempt in enumerate(attempts):
        usage = attempt["metrics"]
        db.add(AIUsage(
            session_id=new_id, run_id=run_id, stage="pass2", model_alias=result["model_alias"],
            provider_model=usage.get("provider_model"), input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"), cost=usage.get("cost"),
            duration_seconds=attempt["duration_seconds"], retry_count=index,
            status="completed" if attempt["status"] == "passed" else "failed", error=attempt.get("error"),
            details={**usage.get("details", {}), "model_test": provenance},
        ))
    # Give the new session its own object so deleting either session cannot
    # delete the other's audio. This I/O happens only on explicit Save session.
    new_path = f"{source.organization_id}/{new_id}/original/recording{Path(audio.original_filename).suffix.lower()}"
    with storage_factory() as storage:
        data = storage.download(audio.bucket, audio.object_path)
        try:
            storage.upload(audio.bucket, new_path, io.BytesIO(data), audio.size_bytes, audio.mime_type)
            db.add(AudioFile(session_id=new_id, bucket=audio.bucket, object_path=new_path,
                             mime_type=audio.mime_type, size_bytes=audio.size_bytes,
                             duration_seconds=audio.duration_seconds, checksum=audio.checksum,
                             original_filename=audio.original_filename))
            db.commit()
        except Exception:
            db.rollback()
            storage.delete(audio.bucket, [new_path])
            raise
    return {"session_id": str(new_id), "run_id": str(run_id)}

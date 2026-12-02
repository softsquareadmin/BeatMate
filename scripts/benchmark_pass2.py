"""Read-only Pass 2 comparison. Never invokes a model or downloads audio.

Use paired persisted runs for measured usage, or --offline-demo for byte sizes only.
"""

import argparse
import json
import sys
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml
from sqlalchemy import select

from backend.app.ai.prompts.business_analysis import messages
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.services.defaults import default_configuration
from reference.benchmarks.business_v3 import messages as legacy_messages

ROOT = Path(__file__).resolve().parents[1]


def byte_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def offline():
    from tests.conftest import evidence

    config = default_configuration().model_dump(mode="json")
    old_policy = yaml.safe_load((ROOT / "reference/benchmarks/analysis_v1.yaml").read_text(encoding="utf-8"))
    old_config = {**config, "modules": old_policy["modules"], "categories": old_policy["categories"]}
    conversation = evidence.__wrapped__().model_dump(mode="json")
    knowledge = {"company": {"report_language": "English"}, "products": [], "schemes": []}
    metadata = {"store": "TEST MODE", "salesperson": "Test Rep"}
    old_messages = legacy_messages(old_config, conversation, knowledge, metadata)
    new_messages = messages(config, conversation, knowledge, metadata)
    old_schema = json.loads(
        (ROOT / "reference/benchmarks/analysis_v1.schema.json").read_text(encoding="utf-8")
    )
    new_schema = BusinessAnalysisResponse.model_json_schema()
    return {
        "mode": "offline_synthetic_same_pass1",
        "audio_processed": False,
        "model_calls": 0,
        "legacy_topics": sum(len(m["topics"]) for m in old_config["modules"]),
        "structured_topics": sum(len(m["topics"]) for m in config["modules"]),
        "legacy": {"prompt_bytes": byte_size(old_messages), "response_schema_bytes": byte_size(old_schema)},
        "structured": {
            "prompt_bytes": byte_size(new_messages),
            "response_schema_bytes": byte_size(new_schema),
        },
        "measured_input_tokens": None,
        "measured_output_tokens": None,
        "measured_cost": None,
        "measured_latency_seconds": None,
        "interpretation": "Byte counts are offline serialization sizes, not provider token counts or cost savings. The typed schema may offset shorter prompts. Commercial extraction quality requires representative paired model runs and human review.",
    }


def persisted(old_id, new_id):
    from sqlalchemy.orm import Session

    from backend.app.core.database import engine
    from backend.app.models.entities import AIUsage, AnalysisResult, AnalysisRun, Conversation
    from backend.app.repositories.common import owned

    with Session(engine()) as db:
        old, new = [db.get(AnalysisRun, UUID(value)) for value in (old_id, new_id)]
        if not old or not new:
            raise ValueError("Both analysis runs must exist")
        owned(db, Conversation, old.session_id)
        owned(db, Conversation, new.session_id)
        if old.session_id != new.session_id or not old.evidence_id or old.evidence_id != new.evidence_id:
            raise ValueError("Paired runs must use the same session and stored Pass 1 response")
        if any(run.status != "completed" for run in (old, new)):
            raise ValueError("Compare completed reports; failed attempts remain included in usage totals")
        results = [db.get(AnalysisResult, run.id).response for run in (old, new)]
        if results[0].get("schema_version") == "2.0" or results[1].get("schema_version") != "2.0":
            raise ValueError("Supply a legacy run followed by a structured 2.0 run")

        def summary(run, result):
            usage = db.scalars(
                select(AIUsage).where(AIUsage.run_id == run.id, AIUsage.stage == "pass2")
            ).all()

            def total(field):
                values = [getattr(item, field) for item in usage]
                return sum(values) if values and all(value is not None for value in values) else None

            return {
                "run_id": str(run.id),
                "model_alias": run.model_alias,
                "provider_model": run.provider_model,
                "prompt_version": run.prompt_version,
                "schema_version": result.get("schema_version", "legacy"),
                "prompt_snapshot_bytes": byte_size(run.prompt_snapshot.get("pass2", {})),
                "result_bytes": byte_size(result),
                "input_tokens": total("input_tokens"),
                "output_tokens": total("output_tokens"),
                "cost": total("cost"),
                "request_duration_seconds": total("duration_seconds"),
                "attempts": len(usage),
                "failed_attempts": sum(item.status == "failed" for item in usage),
                "usage_details": [item.details for item in usage],
            }

        return {
            "mode": "persisted_same_pass1",
            "audio_processed": False,
            "model_calls": 0,
            "legacy": summary(old, results[0]),
            "structured": summary(new, results[1]),
            "interpretation": "Includes all Pass 2 attempts. Model changes, reasoning effort and retries confound cost/latency. Review the commercial-quality checklist before drawing conclusions. No analysis text or recording is exported by this command.",
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline-demo", action="store_true")
    parser.add_argument("--legacy-run")
    parser.add_argument("--structured-run")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.offline_demo:
        result = offline()
    elif args.legacy_run and args.structured_run:
        result = persisted(args.legacy_run, args.structured_run)
    else:
        parser.error("Use --offline-demo or both --legacy-run and --structured-run")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

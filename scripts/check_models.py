"""Explicit live check. --audio sends a real, billable native audio request."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.ai.prompts.audio_understanding import messages
from backend.app.ai.validation.results import validate_evidence
from backend.app.core.settings import get_settings
from backend.app.integrations.litellm.client import LLMClient
from backend.app.schemas.evidence import EvidencePackage
from backend.app.services.defaults import default_configuration
from backend.app.services.media import inspect_audio, prepare_audio


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--audio", type=Path, help="Small spoken recording; enables billable native audio inference"
    )
    parser.add_argument(
        "--provider-file",
        "--managed-file",
        dest="provider_file",
        action="store_true",
        help="Explicitly test SDK provider-file transport",
    )
    args = parser.parse_args()
    llm = LLMClient()
    discovery = llm.discover(refresh=True)
    for model in discovery["models"]:
        print(model["alias"], "audio:", model["audio_eligible"], "reasoning:", model["reasoning_eligible"])
    if not args.audio:
        print("Discovery only. Use --audio PATH to verify native audio, JSON schema and account access.")
        return
    settings = get_settings()
    model = llm.require_model(settings.default_audio_model_alias, "pass1")
    with args.audio.open("rb") as stream:
        info = inspect_audio(stream, args.audio.name, settings.max_upload_size_mb * 1024 * 1024)
    audio, fmt = prepare_audio(args.audio.read_bytes(), args.audio.suffix.lower(), model)
    config = default_configuration().model_dump(mode="json")
    inputs = messages(
        config,
        {"company": {"name": "Integration test"}, "products": []},
        {"duration_seconds": info["duration_seconds"]},
    )
    file_id = None
    try:
        if args.provider_file or model.get("transport") in {"provider_files", "managed_files"}:
            file_id = llm.upload_file(settings.default_audio_model_alias, audio, fmt)
            llm.wait_for_file(file_id)
            inputs[-1]["content"].append(llm.file_part(file_id))
        else:
            inputs[-1]["content"].append(llm.audio_part(audio, fmt))
        package, metrics = llm.complete(
            settings.default_audio_model_alias, inputs, EvidencePackage, model["max_output_tokens"]
        )
    finally:
        if file_id:
            llm.delete_file(file_id)
    validate_evidence(package, info["duration_seconds"], config["roles"])
    print("PASS: native audio + structured response + evidence validation.")
    print("Actual provider model:", metrics["provider_model"])
    print("Segments:", len(package.segments), "Languages:", package.detected_languages)


if __name__ == "__main__":
    main()

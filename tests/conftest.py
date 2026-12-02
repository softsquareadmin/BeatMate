import io
import wave

import pytest

from backend.app.schemas.analysis import AnalysisResponse
from backend.app.schemas.evidence import EvidencePackage
from backend.app.services.defaults import default_configuration
from tests.fixtures.business import business_result


@pytest.fixture
def business_analysis(config):
    return business_result(config)


@pytest.fixture
def config():
    return default_configuration()


@pytest.fixture
def evidence():
    return EvidencePackage.model_validate(
        {
            "detected_languages": ["Tamil", "English"],
            "audio_quality_observations": ["Speech is clear"],
            "speakers": [
                {
                    "speaker_id": "spk1",
                    "identified_role": "Retailer / Shopkeeper",
                    "role_identification_basis": "Requests stock for the store",
                    "attribution_status": "identified",
                },
                {
                    "speaker_id": "spk2",
                    "identified_role": "Sales Representative",
                    "role_identification_basis": "Offers product quantities",
                    "attribution_status": "identified",
                },
            ],
            "segments": [
                {
                    "segment_id": "s1",
                    "speaker_id": "spk1",
                    "start_seconds": 0,
                    "end_seconds": 0.5,
                    "original_text": "ரவை வேண்டும்",
                    "translated_text": "I need rava",
                    "detected_language": "Tamil",
                    "uncertainty_notes": "",
                },
                {
                    "segment_id": "s2",
                    "speaker_id": "spk2",
                    "start_seconds": 0.5,
                    "end_seconds": 1,
                    "original_text": "How many packs?",
                    "translated_text": "How many packs?",
                    "detected_language": "English",
                    "uncertainty_notes": "",
                },
            ],
            "observations": [],
            "complete": True,
            "coverage_end_seconds": 1,
            "limitations": [],
        }
    )


@pytest.fixture
def analysis(config):
    return AnalysisResponse.model_validate(
        {
            "findings": [
                {
                    "finding_id": f"f{i}.{j}",
                    "module_id": module.id,
                    "topic_id": topic.id,
                    "kind": "not_discussed",
                    "text": "Not discussed in this recording",
                    "category_ids": [],
                    "value_text": None,
                    "value_number": None,
                    "value_boolean": None,
                    "records": [],
                }
                for i, module in enumerate(config.modules)
                for j, topic in enumerate(module.topics)
                if topic.enabled
            ],
            "evaluations": [
                {
                    "criterion_id": c.id,
                    "applicability": "not_assessable",
                    "score": None,
                    "justification": "Insufficient evidence to assess",
                }
                for c in config.criteria
            ],
            "limitations": ["TEST MODE: synthetic evidence, no live model request"],
        }
    )


@pytest.fixture
def wav_bytes():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\0\0" * 8000)
    return stream.getvalue()

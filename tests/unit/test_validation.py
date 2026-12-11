import json

import pytest
from pydantic import ValidationError

from backend.app.ai.prompts.business_analysis import messages
from backend.app.ai.validation.results import overall_score, validate_analysis, validate_evidence
from backend.app.core.errors import AppError
from backend.app.schemas.analysis import AnalysisResponse, Evaluation
from backend.app.schemas.configuration import Configuration, Criterion
from backend.app.schemas.evidence import EvidencePackage


def test_mockup_defaults(config):
    assert [c.weight for c in config.criteria] == [15, 15, 15, 10, 15, 10, 10, 10]
    assert len(config.modules) == 7
    assert config.publish_issues() == []
    assert "language" not in config.model_dump()


def test_publish_rejects_bad_weight_total(config):
    config.criteria[0].weight = 14
    assert "100%" in config.publish_issues()[0]


def test_system_categories_cannot_disappear(config):
    config.categories = [c for c in config.categories if c.id != "visit_outcomes"]
    assert any("visit_outcomes" in issue for issue in config.publish_issues())


def test_duplicate_ids_rejected(config):
    payload = config.model_dump()
    payload["roles"][1]["id"] = payload["roles"][0]["id"]
    with pytest.raises(ValidationError, match="unique"):
        Configuration.model_validate(payload)


def test_score_renormalizes_only_assessable_criteria(config):
    evaluations = [
        Evaluation(
            criterion_id=config.criteria[0].id,
            applicability="applicable",
            score=8,
            justification="Asked needs",
            segment_ids=["s2"],
        ),
        Evaluation(
            criterion_id=config.criteria[1].id,
            applicability="applicable",
            score=4,
            justification="Partial explanation",
            segment_ids=["s2"],
        ),
        Evaluation(
            criterion_id=config.criteria[2].id,
            applicability="not_applicable",
            score=None,
            justification="No scheme",
            segment_ids=[],
        ),
    ]
    assert overall_score(evaluations, config.criteria) == 60


def test_no_assessable_score_is_unavailable(analysis, config):
    assert overall_score(analysis.evaluations, config.criteria) is None


@pytest.mark.parametrize("score", [-1, 11, float("nan"), float("inf")])
def test_invalid_scores_rejected(score):
    with pytest.raises(ValidationError):
        Evaluation(
            criterion_id="x",
            applicability="applicable",
            score=score,
            justification="test",
            segment_ids=["s1"],
        )


def test_nonapplicable_cannot_receive_full_marks():
    with pytest.raises(ValidationError):
        Evaluation(
            criterion_id="x", applicability="not_applicable", score=10, justification="Absent", segment_ids=[]
        )


def test_valid_evidence_and_role_order(evidence, config):
    validate_evidence(evidence, config.model_dump()["roles"])
    assert evidence.speakers[0].identified_role == "Retailer / Shopkeeper"


def test_evidence_role_validation(evidence, config):
    evidence.speakers[0].identified_role = "Invented role"
    with pytest.raises(AppError):
        validate_evidence(evidence, config.model_dump()["roles"])


def test_evidence_reads_legacy_timestamps_without_requesting_or_rewriting_them(evidence):
    data = evidence.model_dump()
    data["coverage_end_seconds"] = 999
    data["segments"][0].update(start_seconds=10, end_seconds=20)
    restored = EvidencePackage.model_validate(data)
    assert restored == evidence
    assert data["segments"][0]["start_seconds"] == 10
    assert data["segments"][0]["end_seconds"] == 20
    assert data["coverage_end_seconds"] == 999
    for field in ("start_seconds", "end_seconds", "coverage_end_seconds"):
        assert field not in json.dumps(EvidencePackage.model_json_schema())
        assert field not in json.dumps(restored.model_dump())
    assert EvidencePackage.model_validate(evidence.model_dump()) == evidence


def test_incomplete_transcript_rejected(evidence):
    data = evidence.model_dump()
    data["complete"] = False
    with pytest.raises(ValidationError, match="Incomplete"):
        EvidencePackage.model_validate(data)


def test_english_evidence_keeps_only_uncertain_source_excerpts(evidence, config):
    from backend.app.ai.prompts.business_analysis import messages

    data = evidence.model_dump()
    data["segments"][0].update(original_excerpt="ரவை", uncertainty_notes="Uncertain product name.")
    restored = EvidencePackage.model_validate(data)
    inputs = json.loads(messages(config.model_dump(), restored.model_dump(), {}, {})[1]["content"].split("\n", 1)[1])
    segments = inputs["conversation_evidence"]["segments"]
    assert segments[0]["original_excerpt"] == "ரவை"
    assert segments[0]["uncertainty_notes"] == "Uncertain product name."
    assert "original_excerpt" not in segments[1]
    assert [s["translated_text"] for s in segments] == [s.translated_text for s in evidence.segments]
    assert [s["speaker_id"] for s in segments] == [s.speaker_id for s in evidence.segments]
    assert "original_text" not in json.dumps(inputs)
    schema = EvidencePackage.model_json_schema()["$defs"]["Segment"]
    assert "original_text" not in schema["properties"]
    assert "original_excerpt" in schema["required"]


def test_legacy_bilingual_evidence_is_compacted_without_changing_saved_input(evidence):
    data = evidence.model_dump()
    for segment in data["segments"]:
        segment.pop("original_excerpt")
        segment["original_text"] = "Saved original speech"
    data["segments"][1]["uncertainty_notes"] = "Unclear product wording."
    restored = EvidencePackage.model_validate(data)
    assert restored.segments[0].original_excerpt is None
    assert restored.segments[1].original_excerpt == "Saved original speech"
    assert data["segments"][0]["original_text"] == "Saved original speech"


def test_findings_and_scores_do_not_require_citations(analysis, config):
    # This test exercises the legacy findings contract.
    for module in config.modules:
        for topic in module.topics:
            topic.type = "List of findings"
    analysis.findings[0].kind = "explicit"
    analysis.findings[1].kind = "recommendation"
    analysis.evaluations[0] = Evaluation(
        criterion_id=config.criteria[0].id, applicability="applicable", score=8,
        justification="Asked the retailer about stock requirements.",
    )
    validate_analysis(analysis, config)
    schema = AnalysisResponse.model_json_schema()
    assert "segment_ids" not in json.dumps(schema)
    assert "related_finding_ids" not in json.dumps(schema)


@pytest.mark.parametrize("mutation", ["topic", "criterion", "category", "duplicate_finding"])
def test_incomplete_or_unsupported_results_rejected(analysis, config, mutation):
    if mutation == "topic":
        analysis.findings.pop()
    elif mutation == "criterion":
        analysis.evaluations.pop()
    elif mutation == "category":
        analysis.findings[0].category_ids = ["invented"]
    else:
        analysis.findings[1].finding_id = analysis.findings[0].finding_id
    with pytest.raises(AppError):
        validate_analysis(analysis, config)


def test_hidden_module_still_analyzed(config, evidence):
    config.modules[0].include_in_report = False
    config.modules[1].topics[0].enabled = False
    payload = messages(config.model_dump(), evidence.model_dump(), {"company": {}}, {})
    body = json.loads(payload[1]["content"].split("\n", 1)[1])
    assert body["modules"][0]["id"] == config.modules[0].id
    assert config.modules[1].topics[0].id not in {t["id"] for m in body["modules"] for t in m["topics"]}


def test_module_rename_keeps_results_valid(analysis, config, evidence):
    config.modules[0].name = "My renamed overview"
    validate_analysis(analysis, config)


def test_scope_and_preferences_are_backend_owned(config):
    payload = config.model_dump()
    payload["modules"] = []
    payload["report"] = {"detail": "Brief", "evidence": True, "transcript": True, "scores": False}
    normalized = Configuration.model_validate(payload)
    assert len(normalized.modules) == 7
    assert "report" not in normalized.model_dump()
    payload["modules"] = [{"id": "custom-ui-module", "include_in_report": False}]
    assert Configuration.model_validate(payload).modules == normalized.modules


def test_categories_are_backend_owned(config):
    payload = config.model_dump()
    payload["categories"] = [{"id": "client-group", "name": "Ignored", "values": []}]
    normalized = Configuration.model_validate(payload)
    assert normalized.categories == config.categories
    payload.pop("categories")
    assert Configuration.model_validate(payload).categories == config.categories
    assert normalized.publish_issues() == []


def test_historical_citations_are_ignored(analysis):
    payload = analysis.model_dump()
    payload["findings"][0].update(segment_ids=["old-segment"], related_finding_ids=["old-finding"])
    payload["evaluations"][0]["segment_ids"] = ["old-segment"]
    normalized = AnalysisResponse.model_validate(payload).model_dump()
    assert "segment_ids" not in normalized["findings"][0]
    assert "related_finding_ids" not in normalized["findings"][0]
    assert "segment_ids" not in normalized["evaluations"][0]


def test_criterion_uses_only_evaluation_instructions(config, evidence):
    payload = config.model_dump()
    payload["criteria"][0]["condition"] = "Retired separate condition"
    normalized = Configuration.model_validate(payload)
    assert "condition" not in normalized.criteria[0].model_dump()
    assert "condition" not in Criterion.model_json_schema()["properties"]
    prompt = messages(payload, evidence.model_dump(), {"company": {}}, {})
    inputs = json.loads(prompt[1]["content"].split("\n", 1)[1])
    assert all("condition" not in criterion for criterion in inputs["criteria"])
    assert inputs["criteria"][0]["instructions"] == config.criteria[0].rule

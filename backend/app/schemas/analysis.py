from typing import Literal

from pydantic import Field, model_validator

from backend.app.schemas.configuration import StrictModel

FindingKind = Literal[
    "explicit",
    "observed",
    "inference",
    "unverified_claim",
    "unknown",
    "not_discussed",
    "not_applicable",
    "not_assessable",
    "recommendation",
    "commitment",
]


class Finding(StrictModel):
    finding_id: str
    module_id: str
    topic_id: str
    kind: FindingKind
    text: str = Field(min_length=1)
    category_ids: list[str]
    value_text: str | None
    value_number: float | None
    value_boolean: bool | None
    # Structured records remain extensible without allowing arbitrary schema escape.
    records: list[dict[str, str | float | bool | None]]

    @model_validator(mode="before")
    @classmethod
    def ignore_legacy_references(cls, value):
        if isinstance(value, dict):
            value = dict(value)
            value.pop("segment_ids", None)
            value.pop("related_finding_ids", None)
        return value


class Evaluation(StrictModel):
    criterion_id: str
    applicability: Literal["applicable", "not_applicable", "not_assessable"]
    score: float | None = Field(ge=0, le=10)
    justification: str = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def ignore_legacy_references(cls, value):
        if isinstance(value, dict):
            value = dict(value)
            value.pop("segment_ids", None)
        return value

    @model_validator(mode="after")
    def assessed_score(self):
        if self.applicability == "applicable" and self.score is None:
            raise ValueError("Applicable criteria require a score")
        if self.applicability != "applicable" and self.score is not None:
            raise ValueError("Unassessed criteria must return a null score")
        return self


class AnalysisResponse(StrictModel):
    findings: list[Finding]
    evaluations: list[Evaluation]
    limitations: list[str]

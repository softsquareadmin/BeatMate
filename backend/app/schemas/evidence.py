from typing import Literal

from pydantic import Field, model_validator

from backend.app.schemas.configuration import StrictModel

EVIDENCE_SCHEMA_VERSION = "4.0"


class Speaker(StrictModel):
    speaker_id: str = Field(min_length=1)
    identified_role: str = Field(min_length=1)
    role_identification_basis: str
    attribution_status: Literal["identified", "uncertain", "unknown"]


class Segment(StrictModel):
    segment_id: str = Field(min_length=1)
    speaker_id: str = Field(min_length=1)
    translated_text: str = Field(description="Complete faithful English rendering of this speaker turn.")
    original_excerpt: str | None = Field(
        description="Short original-language quote only for an unclear phrase or uncertain product name; otherwise null."
    )
    detected_language: str
    uncertainty_notes: str
    start_seconds: float | None = Field(default=None, ge=0, description="Speech onset in the original recording; null if uncertain.")
    end_seconds: float | None = Field(default=None, ge=0, description="Speech end in the original recording; null if uncertain.")

    @model_validator(mode="after")
    def timestamp_bounds(self):
        if (self.start_seconds is None) != (self.end_seconds is None):
            raise ValueError("Segment timestamps must both be present or both null")
        if self.start_seconds is not None and self.end_seconds <= self.start_seconds:
            raise ValueError("Segment end must be after its start")
        return self

    @model_validator(mode="before")
    @classmethod
    def read_legacy_segment(cls, value):
        if isinstance(value, dict):
            value = dict(value)
            original = value.pop("original_text", None)
            if "original_excerpt" not in value and original is not None:
                value["original_excerpt"] = original if value.get("uncertainty_notes") else None
            return value
        return value


class AudioObservation(StrictModel):
    description: str
    segment_ids: list[str]
    kind: Literal["overlap", "interruption", "pause", "clarity", "unclear_speech", "factual_evidence"]


class EvidencePackage(StrictModel):
    detected_languages: list[str]
    audio_quality_observations: list[str]
    speakers: list[Speaker] = Field(min_length=1)
    segments: list[Segment] = Field(min_length=1)
    observations: list[AudioObservation]
    complete: bool
    limitations: list[str]

    @model_validator(mode="before")
    @classmethod
    def read_legacy_coverage(cls, value):
        if isinstance(value, dict):
            return {k: v for k, v in value.items() if k != "coverage_end_seconds"}
        return value

    @model_validator(mode="after")
    def references(self):
        speakers = {s.speaker_id for s in self.speakers}
        segments = {s.segment_id for s in self.segments}
        if len(speakers) != len(self.speakers) or len(segments) != len(self.segments):
            raise ValueError("Speaker and segment IDs must be unique")
        if any(s.speaker_id not in speakers for s in self.segments):
            raise ValueError("Transcript references an unknown speaker")
        if any(set(o.segment_ids) - segments for o in self.observations):
            raise ValueError("Audio observation references unknown evidence")
        starts = [s.start_seconds for s in self.segments if s.start_seconds is not None]
        if starts != sorted(starts):
            raise ValueError("Timed segments must follow recording order")
        if not self.complete:
            raise ValueError(
                "Incomplete transcription: use a shorter recording or a deployment with a larger output limit"
            )
        return self

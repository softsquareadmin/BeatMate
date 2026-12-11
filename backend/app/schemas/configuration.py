from decimal import Decimal
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator

from backend.app.core.analysis_policy import analysis_categories, analysis_modules


def stable_id() -> str:
    return str(uuid4())


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Role(StrictModel):
    id: str = Field(default_factory=stable_id)
    name: str = Field(min_length=1, max_length=150)
    rule: str = Field(min_length=1, max_length=4000)


RESPONSE_TYPES = (
    "Text summary",
    "List of findings",
    "Yes / No",
    "Numeric value",
    "Category selection",
    "Structured records",
)


class Topic(StrictModel):
    id: str = Field(default_factory=stable_id)
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    rule: str = Field(default="", max_length=8000)
    type: Literal[
        "Text summary",
        "List of findings",
        "Yes / No",
        "Numeric value",
        "Category selection",
        "Structured records",
    ] = "List of findings"


class Module(StrictModel):
    id: str = Field(default_factory=stable_id)
    name: str = Field(min_length=1, max_length=200)
    objective: str = Field(min_length=1, max_length=8000)
    instructions: str = Field(default="", max_length=12000)
    include_in_report: bool = True
    topics: list[Topic] = Field(default_factory=list, max_length=100)
    custom: bool = False


class RubricBand(StrictModel):
    range: Literal["9–10", "7–8", "4–6", "1–3", "0"]
    description: str = Field(min_length=1, max_length=4000)


class Criterion(StrictModel):
    id: str = Field(default_factory=stable_id)
    name: str = Field(min_length=1, max_length=200)
    weight: float = Field(ge=0, le=100)
    rule: str = Field(min_length=1, max_length=8000)
    rubric: list[RubricBand] = Field(min_length=5, max_length=5)

    @model_validator(mode="before")
    @classmethod
    def ignore_retired_condition(cls, value):
        if isinstance(value, dict):
            value = dict(value)
            value.pop("condition", None)
        return value

    @model_validator(mode="after")
    def all_bands(self):
        if {r.range for r in self.rubric} != {"9–10", "7–8", "4–6", "1–3", "0"}:
            raise ValueError("Rubric must contain each of the five scoring bands exactly once")
        return self


class Category(StrictModel):
    id: str = Field(default_factory=stable_id)
    label: str = Field(min_length=1, max_length=200)
    definition: str = Field(default="", max_length=4000)
    system: bool = False


class CategoryGroup(StrictModel):
    id: str = Field(default_factory=stable_id)
    name: str = Field(min_length=1, max_length=200)
    values: list[Category] = Field(min_length=1, max_length=200)


class Configuration(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=8000)
    type: str = Field(default="Retail store visit", min_length=1, max_length=200)
    objective: str = Field(min_length=1, max_length=12000)
    roles: list[Role] = Field(min_length=1, max_length=30)
    modules: list[Module] = Field(default_factory=analysis_modules, min_length=1, max_length=30)
    criteria: list[Criterion] = Field(default_factory=list, max_length=50)
    categories: list[CategoryGroup] = Field(default_factory=analysis_categories, max_length=50)

    @model_validator(mode="before")
    @classmethod
    def backend_analysis_scope(cls, value, info: ValidationInfo):
        if isinstance(value, dict):
            # Read old saved drafts and snapshots without exposing their former
            # report preferences or accepting caller-selected modules/categories.
            policy = (info.context or {}).get("backend_policy")
            value = {
                **value,
                "modules": policy["modules"] if policy else analysis_modules(),
                "categories": policy["categories"] if policy else analysis_categories(),
            }
            value.pop("report", None)
        return value

    @model_validator(mode="after")
    def unique_ids(self):
        groups = [self.roles, self.modules, self.criteria, self.categories]
        groups += [m.topics for m in self.modules] + [g.values for g in self.categories]
        ids = [item.id for group in groups for item in group]
        if len(ids) != len(set(ids)):
            raise ValueError("All role, module, topic, criterion and category IDs must be unique")
        return self

    def publish_issues(self) -> list[str]:
        issues = []
        if sum(Decimal(str(c.weight)) for c in self.criteria) != Decimal("100"):
            issues.append("Evaluation criterion weights must total 100%.")
        if not any(t.enabled for m in self.modules for t in m.topics):
            issues.append("Enable at least one analysis topic.")
        required = {
            "scheme_outcomes": "unknown",
            "product_outcomes": "unknown",
            "visit_outcomes": "unknown",
        }
        for group, value in required.items():
            found = next((g for g in self.categories if g.id == group), None)
            if not found or not any(v.id == f"{group}.{value}" and v.system for v in found.values):
                issues.append(f"Keep the required {group} / {value} system classification.")
        return issues


class ConfigWrite(StrictModel):
    definition: Configuration
    expected_revision: int = Field(ge=0)


ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]


class PlatformDataSettings(StrictModel):
    demo_mode: bool = True
    analytics_data_source: Literal["Demo data", "Live data"] = "Demo data"


class PlatformSettings(PlatformDataSettings):
    audio_model: str = Field(min_length=1, max_length=200)
    reasoning_model: str = Field(min_length=1, max_length=200)
    audio_reasoning_effort: ReasoningEffort | None = None
    reasoning_effort: ReasoningEffort | None = None
    max_retries: Literal[0] = 0
    retention_days: int = Field(90, ge=1, le=3650)

    @model_validator(mode="before")
    @classmethod
    def ignore_retired_settings(cls, value):
        if isinstance(value, dict):
            value = dict(value)
            value.pop("supplementary_audio_verification", None)
            value.pop("max_retries", None)
        return value

"""Shared, validated analytics contracts; no model inference dependencies."""

from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

Section = Literal[
    "overview",
    "salespersons",
    "products",
    "schemes",
    "retailers",
    "competitors",
    "territories",
    "opportunities",
]


class AnalyticsFilters(BaseModel):
    start: date
    end: date
    salesperson: str = ""
    territory: str = ""
    territory_missing: bool = False
    store: str = ""
    configuration: str = ""
    product: str = ""
    outcome: str = ""
    rubric: str = ""
    competitor: str = ""
    criterion: str = ""
    scheme: str = ""
    concern: str = ""
    scheme_gap: Literal["", "missed", "mismatch"] = ""

    @model_validator(mode="after")
    def valid_period(self):
        if self.end < self.start or (self.end - self.start).days > 1095:
            raise ValueError("Choose an ordered date range of at most three years")
        return self

    def previous(self):
        days = (self.end - self.start).days + 1
        return self.model_copy(
            update={"start": self.start - timedelta(days=days), "end": self.start - timedelta(days=1)}
        )


class Metric(BaseModel):
    label: str
    value: float | None
    numerator: float | None = None
    denominator: float | None = None
    unit: str = ""
    previous: float | None = None
    delta: float | None = None


class Signal(BaseModel):
    rule: str
    metric: str
    title: str
    description: str
    entity: str
    count: int
    current: float | None = None
    previous: float | None = None
    filters: dict[str, str] = Field(default_factory=dict)


class AnalyticsResponse(BaseModel):
    section: Section
    period: dict[str, str]
    metrics: dict[str, Metric]
    datasets: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    signals: list[Signal] = Field(default_factory=list)
    coverage: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class SessionPage(BaseModel):
    total: int
    rows: list[dict[str, Any]]
    page: int
    page_size: int

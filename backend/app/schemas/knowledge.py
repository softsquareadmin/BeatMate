from datetime import date
from uuid import UUID

from pydantic import Field, model_validator

from backend.app.schemas.configuration import StrictModel


class Company(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    industry: str = Field(default="FMCG / Consumer Goods", max_length=200)
    business_type: str = Field(default="", max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=100)
    context: str = Field(default="", max_length=16000)
    report_language: str = Field(default="English", min_length=1, max_length=100)


class Product(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    brand: str = Field(default="", max_length=200)
    sku: str = Field(default="", max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=100)
    packs: list[str] = Field(default_factory=list, max_length=100)
    benefits: str = Field(default="", max_length=12000)


class Scheme(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    product: str = Field(default="", max_length=8000)
    scheme_type: str = Field(default="", max_length=200)
    terms: str = Field(default="", max_length=16000)
    start_date: date | None = None
    end_date: date | None = None
    outlet_type: str = Field(default="", max_length=8000)
    territory: str = Field(default="", max_length=200)
    eligibility: str = Field(default="", max_length=8000)

    @model_validator(mode="after")
    def dates(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("Effective end date must be on or after start date")
        return self


class SchemeSelection(StrictModel):
    ids: list[UUID] = Field(min_length=1, max_length=10000)

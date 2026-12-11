"""Version 2 business intelligence contract. No presentation or calculated metrics."""

from datetime import date
from typing import Literal

from pydantic import Field, field_validator, model_validator

from backend.app.schemas.analysis import Evaluation
from backend.app.schemas.configuration import StrictModel

Assessment = Literal["assessed", "discussed", "not_discussed", "unknown", "not_applicable", "not_assessable"]
ProductOutcome = Literal["accepted", "rejected", "deferred", "discussed_only", "unknown"]
VisitOutcome = Literal[
    "verbal_order_commitment", "partial_commitment", "deferred", "rejected", "no_order_discussed", "unknown"
]
PriceType = Literal["retailer_purchase_price", "mrp", "consumer_price", "wholesale_price", "other", "unknown"]


class VisitSummary(StrictModel):
    outcome: VisitOutcome
    summary: str = Field(min_length=1)
    key_wins: list[str]
    concerns: list[str]


class CommercialDetails(StrictModel):
    reported_price: float | None = Field(ge=0)
    price_type: PriceType | None
    currency: str | None
    pricing_unit: str | None


class ProductIntelligence(StrictModel):
    product_id: str = Field(min_length=1)
    catalogue_product_id: str | None
    product_name: str = Field(min_length=1)
    brand: str | None
    pack_size: str | None
    outcome: ProductOutcome
    order_status: Literal["verbal_commitment", "placed", "fulfilled", "invoiced", "not_committed", "unknown"]
    purchase_driver: Literal[
        "regular_demand", "scheme", "price", "margin", "quality", "customer_demand", "mixed", "unknown"
    ]
    reason: str | None
    order_details: str | None
    purchase_barriers: list[str]
    commercial_details: CommercialDetails


class SalesOpportunity(StrictModel):
    opportunity_id: str = Field(min_length=1)
    product_ids: list[str]
    type: Literal["upsell", "cross_sell", "missed_upsell", "missed_cross_sell"]
    status: Literal["successful", "attempted", "declined", "deferred", "recommended"]
    finding_type: Literal["observed", "recommendation"]
    description: str = Field(min_length=1)


class SchemeIntelligence(StrictModel):
    scheme_id: str = Field(min_length=1)
    catalogue_scheme_id: str | None
    product_ids: list[str]
    scheme_name: str = Field(min_length=1)
    scheme_type: Literal[
        "free_product",
        "bundle",
        "percentage_discount",
        "fixed_discount",
        "quantity_promotion",
        "cashback",
        "other",
        "unknown",
    ]
    communicated_terms: str = Field(min_length=1)
    approved_terms: str | None
    promotional_benefit: str | None
    accuracy: Literal["matched", "mismatch", "not_assessable"]
    eligibility_status: Literal["eligible", "ineligible", "unknown", "not_assessable"]
    purchase_influence: Literal[
        "scheme_driven_conversion",
        "scheme_driven_upsell",
        "regular_purchase",
        "no_influence_established",
        "rejected",
        "unknown",
    ]
    retailer_response: str | None


class MissedScheme(StrictModel):
    missed_scheme_id: str = Field(min_length=1)
    catalogue_scheme_id: str = Field(min_length=1)
    product_ids: list[str]
    eligibility_status: Literal["eligible"]
    reason: str = Field(min_length=1)


class RetailerInsight(StrictModel):
    insight_id: str = Field(min_length=1)
    category: Literal[
        "profitability",
        "price_sensitivity",
        "promotional_influence",
        "customer_demand",
        "inventory",
        "supply",
        "credit_payment",
        "brand_preference",
        "switching_condition",
        "other",
    ]
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    related_product_ids: list[str]
    finding_type: Literal["retailer_statement", "observation", "inference"]


class CompetitorCommercialDetails(CommercialDetails):
    reported_margin: str | None
    promotions: str | None


class CompetitorIntelligence(StrictModel):
    competitor_id: str = Field(min_length=1)
    competitor_name: str | None
    identification_status: Literal["identified", "uncertain"]
    product_name: str | None
    pack_size: str | None
    own_product_id: str | None
    commercial_details: CompetitorCommercialDetails
    preference_reasons: list[str]
    information_source: Literal["retailer_reported", "salesperson_reported", "observed", "unknown"]


class CompetitiveObjection(StrictModel):
    objection_id: str = Field(min_length=1)
    competitor_id: str | None
    product_id: str | None
    objection: str = Field(min_length=1)
    objection_label: str | None = Field(
        default=None, min_length=1,
        description="A model-named objection category of one to three words; no predefined taxonomy.",
    )
    salesperson_response: str | None
    resolution: Literal["resolved", "partially_resolved", "unresolved", "unknown"]
    recommended_response: str | None

    @model_validator(mode="before")
    @classmethod
    def ignore_legacy_audio_references(cls, value):
        if isinstance(value, dict):
            return {k: v for k, v in value.items() if k != "concern_segment_ids"}
        return value

    @field_validator("objection_label")
    @classmethod
    def concise_label(cls, value):
        if value is not None and len(value.split()) > 3:
            raise ValueError("Objection labels must contain at most three words")
        return value


class CoachingItem(StrictModel):
    coaching_id: str = Field(min_length=1)
    criterion_id: str | None
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    recommended_approach: str | None
    suggested_response: str | None


class Coaching(StrictModel):
    strengths: list[CoachingItem]
    improvements: list[CoachingItem]


class ActionItem(StrictModel):
    action_id: str = Field(min_length=1)
    type: Literal["commitment", "unresolved", "recommended_follow_up", "next_visit_opportunity"]
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    owner: str | None
    due_date: date | None
    related_product_ids: list[str]


class Coverage(StrictModel):
    visit_summary: Assessment
    products: Assessment
    sales_opportunities: Assessment
    schemes: Assessment
    missed_schemes: Assessment
    retailer_insights: Assessment
    competitors: Assessment
    competitive_objections: Assessment
    coaching: Assessment
    action_items: Assessment


class BusinessAnalysisResponse(StrictModel):
    schema_version: Literal["2.0"]
    visit_summary: VisitSummary
    products: list[ProductIntelligence]
    sales_opportunities: list[SalesOpportunity]
    schemes: list[SchemeIntelligence]
    missed_schemes: list[MissedScheme]
    retailer_insights: list[RetailerInsight]
    competitors: list[CompetitorIntelligence]
    competitive_objections: list[CompetitiveObjection]
    coaching: Coaching
    action_items: list[ActionItem]
    evaluations: list[Evaluation]
    limitations: list[str]
    coverage: Coverage

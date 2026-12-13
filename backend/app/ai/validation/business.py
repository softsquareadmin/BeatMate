"""Cross-record validation and conservative canonicalization of version 2 output."""

import re
import unicodedata
from decimal import Decimal
from uuid import UUID

from backend.app.core.errors import AppError
from backend.app.schemas.business_analysis import BusinessAnalysisResponse


class DuplicateProductConflict(AppError):
    def __init__(self, first_id, second_id, fields):
        super().__init__(
            f"Duplicate product records {first_id} and {second_id} contain conflicting commercial outcomes "
            f"({', '.join(fields)}). Consolidate the product using the conversation's final supported decision.",
            code="duplicate_product_conflict",
        )


def normalized(value):
    value = unicodedata.normalize("NFKC", value or "").casefold()
    # Keep letters, numbers and combining marks in every script. ASCII-only
    # normalization would collapse distinct Tamil product/brand names to empty.
    return " ".join(
        "".join(char if unicodedata.category(char)[0] in {"L", "N", "M"} else " " for char in value).split()
    )


def pack_key(value):
    text = (value or "").casefold().replace(" ", "")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(kg|g|gm|grams?|ml|l|litres?)", text)
    if not match:
        return text or None
    amount, unit = Decimal(match[1]), match[2]
    if unit == "kg":
        amount, unit = amount * 1000, "g"
    elif unit.startswith("g"):
        unit = "g"
    elif unit.startswith("l"):
        amount, unit = amount * 1000, "ml"
    return str(amount.normalize()) + unit


def repair_truncated_scheme_id(scheme, catalogue):
    """Repair only small UUID deletions corroborated by exact catalogue facts."""
    supplied = scheme.catalogue_scheme_id
    if supplied is None or supplied in catalogue:
        return
    # Never reinterpret a valid but unknown ID or match an uncatalogued offer.
    if not re.fullmatch(r"[0-9a-fA-F]+(?:-[0-9a-fA-F]+){4}", supplied):
        return
    try:
        UUID(supplied)
    except ValueError:
        pass
    else:
        return
    name = normalized(scheme.scheme_name)
    matches = [row for row in catalogue.values() if name and normalized(row.get("name")) == name]
    if len(matches) != 1:
        return
    candidate = matches[0]
    terms = normalized(candidate.get("terms"))
    if not terms or normalized(scheme.approved_terms) != terms:
        return
    target = str(candidate["id"])
    try:
        if str(UUID(target)) != target.lower():
            return
    except ValueError:
        return
    if not 1 <= len(target) - len(supplied) <= 2:
        return
    for short, full in zip(supplied.lower().split("-"), target.lower().split("-"), strict=True):
        remaining = iter(full)
        if not all(char in remaining for char in short):
            return
    scheme.catalogue_scheme_id = target


def validate_business(result, config, knowledge):
    groups = (
        (result.products, "product_id"),
        (result.sales_opportunities, "opportunity_id"),
        (result.schemes, "scheme_id"),
        (result.missed_schemes, "missed_scheme_id"),
        (result.retailer_insights, "insight_id"),
        (result.competitors, "competitor_id"),
        (result.competitive_objections, "objection_id"),
        (result.action_items, "action_id"),
        (result.coaching.strengths + result.coaching.improvements, "coaching_id"),
    )
    ids = [getattr(row, field) for rows, field in groups for row in rows]
    if any(not value.strip() for value in ids):
        raise AppError("Business record IDs must not be blank")
    if len(ids) != len(set(ids)):
        raise AppError("Business records must have unique IDs across this analysis run")
    criteria = {c.id for c in config.criteria}
    received = [e.criterion_id for e in result.evaluations]
    if set(received) != criteria or len(received) != len(criteria):
        raise AppError("Analysis must evaluate every configured criterion exactly once")
    products = {p.product_id for p in result.products}
    competitors = {c.competitor_id for c in result.competitors}
    catalogue_products = {str(p["id"]): p for p in knowledge.get("products", []) if p.get("id")}
    catalogue_schemes = {str(s["id"]): s for s in knowledge.get("schemes", []) if s.get("id")}

    def references(values, allowed, label):
        if any(value not in allowed for value in values if value is not None):
            raise AppError("Analysis references an unknown " + label)

    for product in result.products:
        references([product.catalogue_product_id], catalogue_products, "catalogue product")
        if product.outcome == "accepted" and product.order_status == "not_committed":
            raise AppError("Accepted product contradicts a not-committed order status")
    for row in result.sales_opportunities + result.schemes + result.missed_schemes:
        references(row.product_ids, products, "product")
    for row in result.retailer_insights + result.action_items:
        references(row.related_product_ids, products, "product")
    for row in result.competitors:
        references([row.own_product_id], products, "own product")
        if row.identification_status == "identified" and not (row.competitor_name or "").strip():
            raise AppError("Identified competitors require a name")
    for row in result.competitive_objections:
        references([row.product_id], products, "product")
        references([row.competitor_id], competitors, "competitor")
    for row in result.coaching.strengths + result.coaching.improvements:
        references([row.criterion_id], criteria, "evaluation criterion")
    for row in result.sales_opportunities:
        if (row.finding_type == "recommendation") != (row.status == "recommended"):
            raise AppError("Recommended opportunities cannot be reported as observed sales attempts")
    for scheme in result.schemes:
        repair_truncated_scheme_id(scheme, catalogue_schemes)
        if scheme.catalogue_scheme_id is not None and scheme.catalogue_scheme_id not in catalogue_schemes:
            raise AppError(
                f"Analysis references an unknown catalogue scheme: {scheme.scheme_name} "
                f"({scheme.scheme_id}, catalogue_scheme_id={scheme.catalogue_scheme_id})"
            )
        approved = catalogue_schemes.get(scheme.catalogue_scheme_id, {}).get("terms")
        if not approved and scheme.accuracy != "not_assessable":
            raise AppError("Scheme accuracy cannot be assessed without approved catalogue terms")
        # Catalogue facts are authoritative; never persist AI-rewritten approved terms.
        scheme.approved_terms = approved or None
    for missed in result.missed_schemes:
        references([missed.catalogue_scheme_id], catalogue_schemes, "applicable catalogue scheme")
        if missed.catalogue_scheme_id in {s.catalogue_scheme_id for s in result.schemes}:
            raise AppError("A communicated promotion cannot also be classified as missed")
    collections = {
        name: getattr(result, name)
        for name in (
            "products",
            "sales_opportunities",
            "schemes",
            "missed_schemes",
            "retailer_insights",
            "competitors",
            "competitive_objections",
            "action_items",
        )
    }
    collections["coaching"] = result.coaching.strengths + result.coaching.improvements
    for name, records in collections.items():
        if records and getattr(result.coverage, name) in {"not_discussed", "not_applicable"}:
            raise AppError("Coverage contradicts the extracted " + name)
    if not catalogue_schemes and not result.missed_schemes:
        result.coverage.missed_schemes = "not_assessable"
    result = deduplicate_products(result)
    for rows, key in (
        (
            result.competitors,
            lambda row: (
                normalized(row.competitor_name),
                normalized(row.product_name),
                pack_key(row.pack_size),
            ),
        ),
        (
            result.schemes,
            lambda row: (
                row.catalogue_scheme_id or normalized(row.scheme_name),
                tuple(sorted(row.product_ids)),
                normalized(row.communicated_terms),
            ),
        ),
        (result.missed_schemes, lambda row: row.catalogue_scheme_id),
    ):
        identities = [key(row) for row in rows]
        if len(identities) != len(set(identities)):
            raise AppError("Duplicate business entities must be consolidated into a single record")
    return result


def deduplicate_products(result):
    canonical, aliases = {}, {}
    for product in result.products:
        identity = product.catalogue_product_id or (
            normalized(product.brand),
            normalized(product.product_name),
        )
        key = (identity, pack_key(product.pack_size))
        if key not in canonical:
            canonical[key] = product
            continue
        previous = canonical[key]
        conflicts = [
            field for field in ("outcome", "order_status", "purchase_driver", "order_details", "commercial_details")
            if getattr(previous, field) != getattr(product, field)
        ]
        if conflicts:
            raise DuplicateProductConflict(previous.product_id, product.product_id, conflicts)
        previous.purchase_barriers = list(
            dict.fromkeys(previous.purchase_barriers + product.purchase_barriers)
        )
        previous.reason = "; ".join(dict.fromkeys(r for r in (previous.reason, product.reason) if r)) or None
        aliases[product.product_id] = previous.product_id
    result.products = list(canonical.values())
    for row in result.sales_opportunities + result.schemes + result.missed_schemes:
        row.product_ids = list(dict.fromkeys(aliases.get(pid, pid) for pid in row.product_ids))
    for row in result.retailer_insights + result.action_items:
        row.related_product_ids = list(
            dict.fromkeys(aliases.get(pid, pid) for pid in row.related_product_ids)
        )
    for row in result.competitors:
        row.own_product_id = aliases.get(row.own_product_id, row.own_product_id)
    for row in result.competitive_objections:
        row.product_id = aliases.get(row.product_id, row.product_id)
    return BusinessAnalysisResponse.model_validate(result.model_dump())

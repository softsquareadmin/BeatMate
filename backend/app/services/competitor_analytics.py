"""Conversation-derived competitor panels; no inference or external requests."""

import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from backend.app.services import analytics as a
from backend.app.services.business_report import comparable_prices

PREFERENCES = {
    "price": "Lower purchase price",
    "profitability": "Retailer profitability",
    "promotion": "Promotional benefits",
    "demand": "Customer demand",
    "quality": "Product quality",
    "availability": "Product availability",
    "brand": "Brand preference",
    "credit": "Credit & payment terms",
    "unclassified": "Unclassified reasons",
}


def preference_category(value):
    """Literal, single-category matches only. Preserve ambiguous original text."""
    text = a.normalize(value)
    if re.search(r"\b(not|no|without|isn't|isnt|less|worse)\b", text):
        return "unclassified"
    rules = {
        "price": r"\b(cheaper|lower (?:reported |purchase |buying )*price|low purchase price)\b",
        "profitability": r"\b(margin|margins|profitability|profit)\b",
        "promotion": r"\b(promotion|promotions|promotional|scheme|schemes|cashback|free gift)\b",
        "demand": r"\b(customer demand|consumer demand|customers ask|customers prefer)\b",
        "quality": r"\bquality\b",
        "availability": r"\b(availability|available|reliable supply|regular delivery|in stock)\b",
        "brand": r"\b(brand loyalty|brand preference|established brand|familiar brand)\b",
        "credit": r"\b(credit|payment terms|payment period)\b",
    }
    matches = [key for key, pattern in rules.items() if re.search(pattern, text)]
    return matches[0] if len(matches) == 1 else "unclassified"


def unique(rows, field):
    return list(
        {
            (r["run_id"], r["item"].get(field) or json.dumps(r["item"], sort_keys=True)): r for r in rows
        }.values()
    )


def assessed(row, topic):
    # Older synthetic callers may omit coverage; stored rows always include it.
    return "coverage" not in row or (row.get("coverage") or {}).get(topic) in a.ASSESSABLE


def panels(filters, conversations, topics, previous_conversations=(), previous=None):
    previous = previous or {}
    minimum = a.policy()["minimum_sample"]
    products = unique(topics.get("products", []), "product_id")
    records = unique(topics.get("competitors", []), "competitor_id")
    identified = [
        r
        for r in records
        if r["item"].get("identification_status") == "identified"
        and a.normalize(r["item"].get("competitor_name")) not in {"", "unknown", "n/a", "not specified"}
        and assessed(r, "competitors")
    ]
    objections = [
        r
        for r in unique(topics.get("competitive_objections", []), "objection_id")
        if assessed(r, "competitive_objections")
    ]
    own = {(r["run_id"], r["item"]["product_id"]): r for r in products}
    by_id = {(r["run_id"], r["item"]["competitor_id"]): r for r in identified}
    by_brand = a.group(identified, lambda r: a.competitor_key(r["item"]["competitor_name"]))
    sample = sum(r.get("competitor_assessable", 0) for r in conversations)
    old_sample = sum(r.get("competitor_assessable", 0) for r in previous_conversations)
    old_identified = [
        r
        for r in previous.get("competitors", [])
        if r["item"].get("identification_status") == "identified"
        and a.normalize(r["item"].get("competitor_name")) not in {"", "unknown", "n/a", "not specified"}
        and assessed(r, "competitors")
    ]
    old_brands = a.group(old_identified, lambda r: a.competitor_key(r["item"]["competitor_name"]))
    comparable = sample >= minimum and old_sample >= minimum
    known = [
        r
        for r in objections
        if r["item"].get("resolution") in {"resolved", "partially_resolved", "unresolved"}
    ]
    available = bool(sample or identified)
    objection_available = bool(objections or sum(r.get("objection_assessable", 0) for r in conversations))
    metrics = {
        "brands": a.count("Competitor Brands Identified", len(by_brand) if available else None),
        "mentions": a.count(
            "Conversations Mentioning Competitors",
            len({r["session_id"] for r in identified}) if available else None,
        ),
        "unresolved": a.count(
            "Unresolved Competitive Objections",
            sum(r["item"].get("resolution") == "unresolved" for r in objections)
            if objection_available
            else None,
        ),
        "objection_resolution": a.rate(
            "Objection Resolution Rate", sum(r["item"]["resolution"] == "resolved" for r in known), len(known)
        ),
    }
    prior_known = [
        r
        for r in unique(previous.get("competitive_objections", []), "objection_id")
        if assessed(r, "competitive_objections")
        and r["item"].get("resolution") in {"resolved", "partially_resolved", "unresolved"}
    ]
    prior_values = {
        "brands": len(old_brands) if old_sample or old_identified else None,
        "mentions": len({r["session_id"] for r in old_identified}) if old_sample or old_identified else None,
        "unresolved": sum(r["item"]["resolution"] == "unresolved" for r in prior_known)
        if previous.get("competitive_objections")
        or sum(r.get("objection_assessable", 0) for r in previous_conversations)
        else None,
        "objection_resolution": a.ratio(
            sum(r["item"]["resolution"] == "resolved" for r in prior_known), len(prior_known)
        ),
    }
    for key, metric in metrics.items():
        enough = (
            comparable
            if key in {"brands", "mentions"}
            else (
                len(known) >= minimum and len(prior_known) >= minimum
                if key == "objection_resolution"
                else sum(r.get("objection_assessable", 0) for r in conversations) >= minimum
                and sum(r.get("objection_assessable", 0) for r in previous_conversations) >= minimum
            )
        )
        metric.previous = prior_values[key]
        metric.delta = (
            round(metric.value - metric.previous, 2)
            if enough and metric.value is not None and metric.previous is not None
            else None
        )

    radar, associations, pref, names = [], defaultdict(set), defaultdict(set), {}
    examples, sources = defaultdict(set), defaultdict(Counter)
    for brand, rows in by_brand.items():
        # Alias groups display the canonical spelling; other distinct names stay separate.
        names[brand] = next(
            (
                r["item"]["competitor_name"].strip()
                for r in rows
                if a.normalize(r["item"]["competitor_name"]) == brand
            ),
            brand.title(),
        )
        ids = {r["session_id"] for r in rows}
        linked_products = {}
        for r in rows:
            p = own.get((r["run_id"], r["item"].get("own_product_id")))
            if p:
                linked_products[p["product_key"]] = product_name(p)
                associations[p["product_key"], brand].add(r["session_id"])
            for reason in r["item"].get("preference_reasons", []):
                category = preference_category(reason)
                for scope in ("", brand):
                    pref[scope, category].add(r["session_id"])
                    examples[scope, category].add(reason)
                    sources[scope, category][r["item"].get("information_source", "unknown")] += 1
        old_count = len({r["session_id"] for r in old_brands.get(brand, [])})
        radar.append(
            {
                "key": brand,
                "name": names[brand],
                "conversations": len(ids),
                "prevalence": a.ratio(len(ids), sample),
                "sample": sample,
                "products": list(linked_products.values()),
                "retailer_conversations": len(
                    {
                        r["session_id"]
                        for r in rows
                        if a.normalize(r.get("store")) not in {"", "unknown", "n/a", "not specified"}
                    }
                ),
                "previous": old_count if comparable else None,
                "delta": len(ids) - old_count if comparable else None,
                "prevalence_delta": round(a.ratio(len(ids), sample) - a.ratio(old_count, old_sample), 2)
                if comparable
                else None,
            }
        )
    radar.sort(key=lambda r: (-r["conversations"], r["name"]))
    product_names = {r["product_key"]: product_name(r) for r in products}
    product_samples = defaultdict(set)
    for p in products:
        if assessed(p, "competitors"):
            product_samples[p["product_key"]].add(p["session_id"])
    matrix = [
        {
            "product_key": product,
            "product": title,
            "competitor_key": brand,
            "competitor": names[brand],
            "count": len(associations[product, brand]) if product_samples[product] else None,
            "sample": len(product_samples[product]),
        }
        for product, title in product_names.items()
        for brand in [r["key"] for r in radar]
    ]
    preferences = [
        {
            "competitor_key": scope,
            "key": category,
            "name": PREFERENCES[category],
            "count": len(ids),
            "examples": sorted(examples[scope, category]),
            "sources": dict(sources[scope, category]),
        }
        for (scope, category), ids in pref.items()
    ]
    preferences.sort(key=lambda r: (-r["count"], r["name"]))
    outcomes = []
    for brand in [""] + list(names):
        rows = (
            objections
            if not brand
            else [
                r
                for r in objections
                if (linked := by_id.get((r["run_id"], r["item"].get("competitor_id"))))
                and a.competitor_key(linked["item"]["competitor_name"]) == brand
            ]
        )
        for status in ("resolved", "partially_resolved", "unresolved", "unknown"):
            outcomes.append(
                {
                    "competitor_key": brand,
                    "key": status,
                    "name": a.label(status),
                    "count": sum((r["item"].get("resolution") or "unknown") == status for r in rows),
                }
            )

    days = (filters.end - filters.start).days + 1
    interval = "day" if days <= 45 else "week" if days <= 180 else "month"

    def bucket(row):
        day = date.fromisoformat(str(row["day"]))
        return str(
            day
            if interval == "day"
            else day - timedelta(days=day.weekday())
            if interval == "week"
            else day.replace(day=1)
        )

    periods = a.group(conversations, bucket)
    # An unobserved period is a gap, rather than a zero or an interpolated line.
    cursor = filters.start
    while cursor <= filters.end:
        periods.setdefault(bucket({"day": cursor}), [])
        cursor += timedelta(days=1)
    trends = []
    for brand, rows in by_brand.items():
        for day, period in sorted(periods.items()):
            count = len({r["session_id"] for r in rows if bucket(r) == day})
            assessed_sample = sum(r.get("competitor_assessable", 0) for r in period)
            trends.append(
                {
                    "competitor_key": brand,
                    "date": day,
                    "count": count if assessed_sample >= minimum else None,
                    "sample": assessed_sample,
                }
            )
    territories = [
        {"competitor_key": brand, "name": territory, "count": len({r["session_id"] for r in rows})}
        for brand, brand_rows in by_brand.items()
        for territory, rows in a.group(brand_rows, lambda r: r["territory"]).items()
    ]

    prices = []
    for r in identified:
        p = own.get((r["run_id"], r["item"].get("own_product_id")))
        if not p:
            continue
        for comparison in comparable_prices([p["item"]], [r["item"]], {}):
            prices.append(
                {
                    **comparison,
                    "competitor_key": a.competitor_key(r["item"]["competitor_name"]),
                    "product_key": p["product_key"],
                    "competitor_product": r["item"].get("product_name"),
                    "pack_size": p["item"].get("pack_size"),
                    "competitor_pack_size": r["item"].get("pack_size"),
                    "date": str(r["day"]),
                    "territory": r["territory"],
                }
            )

    actions = []
    unresolved = [r for r in objections if r["item"].get("resolution") == "unresolved"]
    if len({r["session_id"] for r in unresolved}) >= minimum:
        actions.append(
            {
                "title": "Competitive objections need follow-through",
                "description": f"{len(unresolved)} unresolved objections across {len({r['session_id'] for r in unresolved})} conversations; these are not confirmed lost sales.",
                "recommendation": "Review the original concerns and coach targeted responses before the next visit.",
                "action": "Improve",
                "competitor": "",
                "mode": "objections",
            }
        )
    for row in radar:
        if row["conversations"] < minimum:
            continue
        if comparable and row["previous"] == 0:
            actions.append(
                {
                    "title": f"{row['name']} appeared in this period",
                    "description": f"Mentioned in {row['conversations']} conversations; absent from the previous period's assessed records. This does not establish a newly launched brand.",
                    "recommendation": "Investigate the reported products and commercial terms.",
                    "action": "Investigate",
                    "competitor": row["key"],
                    "mode": "profile",
                }
            )
        elif (
            comparable
            and row["previous"] >= minimum
            and row["prevalence_delta"] >= a.policy()["competitor_growth_points"]
        ):
            actions.append(
                {
                    "title": f"{row['name']} is mentioned more often",
                    "description": f"Mention prevalence rose {row['prevalence_delta']:g} percentage points across comparable assessed periods.",
                    "recommendation": "Review affected products and retailer preference reasons.",
                    "action": "Prioritize",
                    "competitor": row["key"],
                    "mode": "profile",
                }
            )
    for r in preferences:
        if (
            not r["competitor_key"]
            or r["count"] < minimum
            or r["key"] not in {"price", "profitability", "promotion"}
        ):
            continue
        actions.append(
            {
                "title": f"{names[r['competitor_key']]}: {r['name'].lower()}",
                "description": f"Reported in {r['count']} distinct conversations about this competitor.",
                "recommendation": "Review approved pricing and value positioning."
                if r["key"] != "promotion"
                else "Review the reported competitor offers and approved trade promotions; reported preference is not proven purchase influence.",
                "action": "Address",
                "competitor": r["competitor_key"],
                "mode": "preferences",
            }
        )
    if radar and radar[0]["conversations"] >= minimum:
        top = radar[0]
        actions.append(
            {
                "title": f"Monitor {top['name']}'s conversation presence",
                "description": f"Mentioned in {top['conversations']} distinct conversations. Mention frequency is not market share.",
                "recommendation": "Review the associated own products, territories and original retailer reports.",
                "action": "Monitor",
                "competitor": top["key"],
                "mode": "profile",
            }
        )
    return {
        "competitor_radar": radar,
        "competitive_matrix": matrix,
        "competitor_preferences": preferences,
        "competitor_outcomes": outcomes,
        "competitor_trends": trends,
        "competitor_territories": territories,
        "competitor_prices": prices,
        "competitor_actions": actions[:3],
        "competitor_recommendations": actions,
        "competitor_context": [
            {
                "minimum_sample": minimum,
                "interval": interval,
                "sample": sample,
                "uncertain_records": sum(
                    r["item"].get("identification_status") != "identified" for r in records
                ),
                "unattributed_objections": sum(
                    (r["run_id"], r["item"].get("competitor_id")) not in by_id for r in objections
                ),
            }
        ],
    }, metrics


def product_name(row):
    p = row["item"]
    return (
        " ".join(filter(None, [p.get("brand"), p.get("product_name"), p.get("pack_size")]))
        or "Unknown product"
    )

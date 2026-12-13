"""Sample-aware regional comparisons over stored conversation analysis."""

from collections import defaultdict

from backend.app.services import analytics as a
from backend.app.services.competitor_analytics import assessed, product_name, unique

UNKNOWN = {
    "",
    "unknown",
    "n/a",
    "na",
    "none",
    "null",
    "not specified",
    "not available",
    "unspecified",
    "unassigned",
    "-",
}
CONCERNS = {
    "pricing": "Pricing pressure",
    "profitability": "Retailer profitability",
    "inventory": "Existing inventory",
    "demand": "Customer demand",
    "promotion": "Promotional interest",
    "supply": "Supply & availability",
    "credit": "Credit & payment",
    "brand": "Brand preference",
    "switching": "Switching conditions",
    "other": "Other concerns",
    "unclassified": "Unclassified barriers",
}
CATEGORIES = {
    "price_sensitivity": "pricing",
    "competitor_pricing": "pricing",
    "profitability": "profitability",
    "inventory": "inventory",
    "customer_demand": "demand",
    "promotional_influence": "promotion",
    "promotion": "promotion",
    "supply": "supply",
    "credit_payment": "credit",
    "brand_preference": "brand",
    "switching_condition": "switching",
    "other": "other",
}
CONCERN_ACTIONS = {
    "pricing": "Review recorded price comparisons using comparable packs and approved commercial terms.",
    "profitability": "Review retailer margin concerns against approved commercial terms.",
    "inventory": "Review recorded stock positions before proposing replenishment quantities.",
    "demand": "Review retailer-stated customer needs and use them to guide the next product proposal.",
    "promotion": "Review promotional preferences and scheme evidence. Promotional interest alone does not prove purchase influence.",
    "supply": "Review recorded delivery and availability concerns and plan the relevant follow-up.",
    "credit": "Review recorded credit and payment concerns against approved terms.",
    "brand": "Review stated brand preferences and their reasons before adjusting the product proposal.",
    "switching": "Review retailer-stated switching conditions against approved offers; stated conditions are not confirmed conversions.",
}


def identity(value):
    # Only placeholders are grouped. Text variants of actual places remain distinct.
    return "" if a.normalize(value) in UNKNOWN else value.strip()


def combined_assessed(row):
    return assessed(row, "products") and assessed(row, "retailer_insights")


def known_products(rows):
    return sum(
        r["item"].get("outcome") in {"accepted", "rejected", "deferred", "discussed_only"} for r in rows
    )


def panels(conversations, topics, previous_conversations=(), previous=None):
    previous = previous or {}
    minimum = a.policy()["minimum_sample"]
    cleaned = {**topics, "products": unique(topics.get("products", []), "product_id")}
    cleaned["retailer_insights"] = unique(topics.get("retailer_insights", []), "insight_id")
    grouped = a.group(conversations, lambda r: identity(r.get("territory")))
    names = {k for k in grouped if k}
    metrics = {
        k: v
        for k, v in a.totals(conversations, cleaned).items()
        if k in {"conversations", "commitment", "acceptance"}
    }
    metrics["territories"] = a.count("Territories Covered", len(names))
    metrics["conversations"].label = "Conversations Analyzed"
    metrics["commitment"].label = "Purchase Commitment Rate"
    metrics["acceptance"].label = "Product Acceptance Rate"
    old_cleaned = {**previous, "products": unique(previous.get("products", []), "product_id")}
    prior = a.totals(previous_conversations, old_cleaned)
    current_known, previous_known = (
        known_products(cleaned["products"]),
        known_products(old_cleaned["products"]),
    )
    if not current_known:
        metrics["acceptance"].value = None
    if not previous_known:
        prior["acceptance"].value = None
    prior["territories"] = a.count(
        "Territories Covered",
        len({identity(r.get("territory")) for r in previous_conversations if identity(r.get("territory"))}),
    )
    for key, metric in metrics.items():
        old = prior[key]
        current_sample = (
            metric.denominator
            if metric.denominator is not None
            else sum(r["n"] for r in conversations if key != "territories" or identity(r.get("territory")))
        )
        previous_sample = (
            old.denominator
            if old.denominator is not None
            else sum(
                r["n"] for r in previous_conversations if key != "territories" or identity(r.get("territory"))
            )
        )
        metric.previous = old.value
        if key == "acceptance":
            current_sample, previous_sample = current_known, previous_known
        metric.delta = (
            round(metric.value - old.value, 2)
            if metric.value is not None
            and old.value is not None
            and current_sample >= minimum
            and previous_sample >= minimum
            else None
        )

    mixed = len({r["rubric"] for r in conversations if r["scored"]}) > 1
    performance, cells, concerns, actions = [], [], [], []
    product_labels = {r["product_key"]: product_name(r) for r in cleaned["products"]}
    product_activity = {
        key: len(rows) for key, rows in a.group(cleaned["products"], lambda r: r["product_key"]).items()
    }
    for territory, visits in grouped.items():
        subset = {
            key: [r for r in rows if identity(r.get("territory")) == territory]
            for key, rows in cleaned.items()
        }
        m = a.totals(visits, subset)
        n = int(m["conversations"].value)
        sample = sum(r.get("commercial_assessable", 0) for r in visits)
        product_known = known_products(subset["products"])
        row = {
            "key": territory,
            "name": territory or "Unassigned",
            "identified": bool(territory),
            "conversations": n,
            "commitment": m["commitment"].value,
            "commitment_sample": m["commitment"].denominator,
            "acceptance": m["acceptance"].value if product_known else None,
            "product_sample": m["acceptance"].denominator,
            "product_known": product_known,
            "score": None if mixed else m["score"].value,
            "score_sample": m["score"].denominator,
            "eligible": bool(territory) and n >= minimum and (m["commitment"].denominator or 0) >= minimum,
            "concern_sample": sample,
        }
        performance.append(row)
        by_product = a.group(subset["products"], lambda r: r["product_key"])
        for key, name in product_labels.items():
            products = by_product.get(key, [])
            accepted = sum(r["item"].get("outcome") == "accepted" for r in products)
            known = known_products(products)
            cells.append(
                {
                    "territory": territory,
                    "territory_name": row["name"],
                    "identified": bool(territory),
                    "product_key": key,
                    "product": name,
                    "discussions": len(products),
                    "accepted": accepted,
                    "rejected": sum(r["item"].get("outcome") == "rejected" for r in products),
                    "deferred": sum(r["item"].get("outcome") == "deferred" for r in products),
                    "known": known,
                    "unknown": len(products) - known,
                    "acceptance": a.ratio(accepted, len(products)) if known >= minimum else None,
                    "observed_acceptance": a.ratio(accepted, len(products)) if known else None,
                    "eligible_territory": bool(territory) and n >= minimum,
                    "total_product_discussions": product_activity[key],
                }
            )
        counts, insight_ids, barrier_ids = defaultdict(set), defaultdict(set), defaultdict(set)
        source_counts = defaultdict(lambda: defaultdict(set))
        for finding in subset["retailer_insights"]:
            if not combined_assessed(finding):
                continue
            category = CATEGORIES.get(finding["item"].get("category"), "other")
            counts[category].add(finding["session_id"])
            insight_ids[category].add(finding["session_id"])
            source_counts[category][finding["item"].get("finding_type", "unknown")].add(finding["session_id"])
        for p in subset["products"]:
            if p["item"].get("outcome") not in {"rejected", "deferred"} or not combined_assessed(p):
                continue
            for barrier in p["item"].get("purchase_barriers", []):
                category = CATEGORIES.get(a.reason_category(barrier), "unclassified")
                counts[category].add(p["session_id"])
                barrier_ids[category].add(p["session_id"])
        for category, ids in counts.items():
            concerns.append(
                {
                    "territory": territory,
                    "territory_name": row["name"],
                    "identified": bool(territory),
                    "key": category,
                    "name": CONCERNS[category],
                    "count": len(ids),
                    "sample": sample,
                    "prevalence": a.ratio(len(ids), sample) if sample >= minimum else None,
                    "insight_conversations": len(insight_ids[category]),
                    "barrier_conversations": len(barrier_ids[category]),
                    "sources": {k: len(v) for k, v in source_counts[category].items()},
                }
            )
        if not territory or n < minimum:
            continue
        acceptance, product_sample = m["acceptance"].value, m["acceptance"].denominator or 0
        if (
            product_known >= minimum
            and product_known == product_sample
            and acceptance <= a.policy()["low_acceptance_percent"]
        ):
            actions.append(
                {
                    "territory": territory,
                    "title": f"Review product acceptance in {territory}",
                    "description": f"{acceptance:g}% acceptance across {product_sample:g} discussed product records in {n} conversations.",
                    "recommendation": "Review rejected and deferred products and their recorded purchase barriers.",
                    "action": "Prioritize",
                    "mode": "products",
                    "priority": 0,
                    "category": "acceptance",
                    "signal_rate": 100 - acceptance,
                    "sample": product_sample,
                }
            )
        for category in ("pricing", "inventory"):
            count = len(barrier_ids[category])
            if sample >= minimum and count >= minimum:
                actions.append(
                    {
                        "territory": territory,
                        "title": f"{CONCERNS[category]} barriers in {territory}",
                        "description": f"Rejected or deferred products cite this barrier in {count} of {sample} jointly assessable conversations ({a.ratio(count, sample):g}%).",
                        "recommendation": "Review approved commercial positioning and the original retailer objections."
                        if category == "pricing"
                        else "Review recorded stock constraints and adjust replenishment discussions and visit planning.",
                        "action": "Address",
                        "mode": "barriers",
                        "priority": 1,
                        "category": category,
                        "signal_rate": a.ratio(count, sample),
                        "sample": sample,
                    }
                )
        if (
            product_known >= minimum
            and product_known == product_sample
            and acceptance >= a.policy()["product_high_performing_percent"]
        ):
            actions.append(
                {
                    "territory": territory,
                    "title": f"Strong observed product acceptance in {territory}",
                    "description": f"{acceptance:g}% acceptance across {product_sample:g} discussed product records in {n} conversations.",
                    "recommendation": "Review accepted products and successful selling approaches for possible reuse; acceptance does not establish verified sales.",
                    "action": "Maintain",
                    "mode": "products",
                    "priority": 2,
                    "category": "acceptance",
                    "signal_rate": acceptance,
                    "sample": product_sample,
                }
            )
        recurring = sorted(
            ((key, len(ids)) for key, ids in insight_ids.items() if len(ids) >= minimum),
            key=lambda r: (-r[1], r[0]),
        )
        if sample >= minimum:
            for category, count in recurring:
                actions.append(
                    {
                        "territory": territory,
                        "title": f"{CONCERNS[category]} is recurring in {territory}",
                        "description": f"Captured in retailer findings from {count} of {sample} jointly assessable conversations ({a.ratio(count, sample):g}%).",
                        "recommendation": CONCERN_ACTIONS.get(
                            category, "Review original retailer findings before the next commercial discussion."
                        ),
                        "action": "Monitor",
                        "mode": "concerns",
                        "priority": 3,
                        "category": category,
                        "signal_rate": a.ratio(count, sample),
                        "sample": sample,
                    }
                )

    performance.sort(
        key=lambda r: (
            not r["eligible"],
            -(r["commitment"] or 0),
            -(r["acceptance"] if r["product_known"] >= minimum and r["acceptance"] is not None else -1),
            -r["conversations"],
            r["name"],
        )
    )
    eligible = [r for r in performance if r["eligible"]]
    actions.sort(key=lambda r: (r["priority"], -r["signal_rate"], -r["sample"], r["territory"], r["title"]))
    # Show different issues, choosing the strongest supported finding for each.
    selected, seen = [], set()
    for item in actions:
        if item["category"] not in seen:
            selected.append(item)
            seen.add(item["category"])
            if len(selected) == 3:
                break
    return {
        "territory_performance": performance,
        "territory_ranked": eligible if len(eligible) >= 2 else [],
        "territory_acceptance_matrix": cells,
        "regional_concerns": concerns,
        "territory_actions": selected,
        "territory_recommendations": actions,
        "territory_context": [
            {
                "minimum_sample": minimum,
                "unassigned_conversations": sum(r["n"] for r in grouped.get("", [])),
                "identified_territories": len(names),
                "rankable_territories": len(eligible),
                "matrix_territories": sum(
                    bool(r["key"]) and r["conversations"] >= minimum for r in performance
                ),
                "mixed_rubrics": mixed,
                "text_variants": len(names) - len({a.normalize(name) for name in names}),
            }
        ],
    }, metrics

"""Deterministic commercial metrics over stored results. Never invokes inference."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import yaml

from backend.app.core.analysis_policy import analysis_categories
from backend.app.repositories import analytics as repo
from backend.app.schemas.analytics import AnalyticsResponse, Metric, Signal

ASSESSABLE = {"assessed", "discussed", "not_discussed"}
COMMITMENTS = {"verbal_order_commitment", "partial_commitment"}


@lru_cache
def policy():
    return yaml.safe_load((Path(__file__).resolve().parents[3] / "config/analytics.yaml").read_text())


def normalize(value):
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


def competitor_key(value):
    value = normalize(value)
    return policy()["competitor_aliases"].get(value, value)


def label(value):
    return (value or "Unknown").replace("_", " ").capitalize()


def ratio(numerator, denominator):
    return round(100 * numerator / denominator, 2) if denominator else None


def average(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 2) if values else None


def rate(title, numerator, denominator):
    return Metric(
        label=title,
        value=ratio(numerator, denominator),
        numerator=numerator,
        denominator=denominator,
        unit="%",
    )


def count(title, value):
    return Metric(label=title, value=value)


def group(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return groups


def totals(conversations, topics):
    n = sum(r["n"] for r in conversations)
    scored = sum(r["scored"] for r in conversations)
    rubrics = {r["rubric"] for r in conversations if r["scored"]}
    products = topics.get("products", [])
    schemes = topics.get("schemes", [])
    eligible = [
        r["item"]
        for r in schemes
        if r["item"].get("eligibility_status") == "eligible"
        and r["item"].get("accuracy") in {"matched", "mismatch"}
    ]
    influenced = [r["item"] for r in schemes if r["item"].get("purchase_influence") not in {None, "unknown"}]
    objections = [
        r["item"]
        for r in topics.get("competitive_objections", [])
        if r["item"].get("resolution") not in {None, "unknown"}
    ]
    metrics = {
        "conversations": count("Conversations analyzed", n),
        "score": Metric(
            label="Average performance",
            value=round(sum(r["score_sum"] or 0 for r in conversations) / scored, 2)
            if scored and len(rubrics) == 1
            else None,
            denominator=scored,
            unit="/100",
        ),
        "commitment": rate(
            "Purchase commitment",
            sum(r["committed"] for r in conversations),
            sum(r["known"] for r in conversations),
        ),
        "acceptance": rate(
            "Product acceptance", sum(r["item"].get("outcome") == "accepted" for r in products), len(products)
        ),
        "scheme_accuracy": rate(
            "Scheme communication accuracy", sum(s["accuracy"] == "matched" for s in eligible), len(eligible)
        ),
        "scheme_influence": rate(
            "Scheme influence",
            sum(
                s.get("purchase_influence") in {"scheme_driven_conversion", "scheme_driven_upsell"}
                for s in influenced
            ),
            len(influenced),
        ),
        "objection_resolution": rate(
            "Objection resolution", sum(o["resolution"] == "resolved" for o in objections), len(objections)
        ),
        "unresolved": count(
            "Unresolved competitive objections",
            sum(r["item"].get("resolution") == "unresolved" for r in topics.get("competitive_objections", []))
            if topics.get("competitive_objections")
            or sum(r.get("objection_assessable", 0) for r in conversations)
            else None,
        ),
    }
    return metrics


def product_table(rows):
    result = []
    for key, records in group(rows, lambda r: r["product_key"]).items():
        outcomes = Counter(r["item"].get("outcome", "unknown") for r in records)
        drivers = Counter(r["item"].get("purchase_driver", "unknown") for r in records)
        item = records[0]["item"]
        name = " ".join(filter(None, [item.get("brand"), item.get("product_name"), item.get("pack_size")]))
        result.append(
            {
                "key": key,
                "name": name,
                "discussed": len(records),
                **{o: outcomes[o] for o in ("accepted", "rejected", "deferred", "discussed_only", "unknown")},
                "acceptance": ratio(outcomes["accepted"], len(records)),
                "primary_driver": label(drivers.most_common(1)[0][0]),
            }
        )
    return sorted(result, key=lambda r: (-r["discussed"], r["name"]))


def distribution(rows, field):
    counts = Counter(r["item"].get(field) or "unknown" for r in rows)
    return [{"name": label(k), "key": k, "count": v} for k, v in counts.most_common()]


def reason_category(value):
    """Conservative literal buckets, never semantic or model classification."""
    value = normalize(value)
    rules = [
        ("competitor_pricing", ("competitor price", "competitor pricing", "lower price")),
        ("profitability", ("margin", "profit")),
        ("inventory", ("stock", "inventory")),
        ("customer_demand", ("demand",)),
        ("supply", ("availability", "supply", "delivery")),
        ("credit_payment", ("credit", "payment")),
        ("promotion", ("scheme", "promotion")),
        ("quality", ("quality",)),
    ]
    matches = {key for key, words in rules if any(w in value for w in words)}
    return next(iter(matches)) if len(matches) == 1 else "unclassified"


def reasons(rows, field):
    counts = Counter()
    for r in rows:
        for value in r["item"].get(field, []):
            counts[reason_category(value)] += 1
    return [{"name": label(k), "count": v} for k, v in counts.most_common()]


def skills(rows):
    data = []

    def identity(row):
        definition = row.get("definition", {})
        signature = hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()[:10]
        return row["salesperson"], row["item"]["criterion_id"], signature

    for (person, cid, signature), records in group(rows, identity).items():
        scores = [
            r["item"].get("score")
            for r in records
            if r["item"].get("applicability") == "applicable" and r["item"].get("score") is not None
        ]
        definition = records[0].get("definition", {})
        data.append(
            {
                "salesperson": person,
                "criterion": definition.get("name", cid),
                "criterion_id": cid,
                "rubric": signature,
                "score": average(scores),
                "assessments": len(scores),
            }
        )
    return data


def performance_table(conversations, topics, dimension):
    result = []
    for key, records in group(conversations, lambda r: r[dimension]).items():
        subset = {name: [r for r in rows if r[dimension] == key] for name, rows in topics.items()}
        metrics = totals(records, subset)
        result.append(
            {
                "key": key,
                "name": records[0].get("store", key) if dimension == "store_key" else key,
                **{k: m.value for k, m in metrics.items()},
                "scored": metrics["score"].denominator,
                "eligible_for_ranking": metrics["conversations"].value >= policy()["minimum_sample"],
                "last_conversation": str(max(r["day"] for r in records)),
            }
        )
    return sorted(result, key=lambda r: (not r["eligible_for_ranking"], -(r["score"] or 0), r["name"]))


def competitor_table(rows, conversations):
    identified = [
        r
        for r in rows
        if r["item"].get("identification_status") == "identified" and r["item"].get("competitor_name")
    ]
    total = sum(r["n"] for r in conversations if r["v2"])
    result = []
    for key, records in group(identified, lambda r: competitor_key(r["item"]["competitor_name"])).items():
        n = len({r["session_id"] for r in records})
        result.append(
            {
                "key": key,
                "name": records[0]["item"]["competitor_name"],
                "conversations": n,
                "prevalence": ratio(n, total),
                "sample": total,
            }
        )
    return sorted(result, key=lambda r: -r["conversations"])


def scheme_table(rows):
    data = []
    for key, records in group(
        rows,
        lambda r: (
            r["item"].get("catalogue_scheme_id") or "unmatched:" + normalize(r["item"].get("scheme_name"))
        ),
    ).items():
        m = totals([], {"schemes": records})
        influences = Counter(r["item"].get("purchase_influence") for r in records)
        data.append(
            {
                "key": key,
                "name": records[0]["item"].get("scheme_name", "Unmatched scheme"),
                "discussions": len(records),
                "accuracy": m["scheme_accuracy"].value,
                "assessed": m["scheme_accuracy"].denominator,
                "influence": m["scheme_influence"].value,
                "influence_sample": m["scheme_influence"].denominator,
                "conversions": influences["scheme_driven_conversion"],
                "upsells": influences["scheme_driven_upsell"],
            }
        )
    return sorted(data, key=lambda r: -r["discussions"])


def retailer_categories(rows, conversations):
    sample = sum(r["retailer_assessable"] for r in conversations)
    labels = {
        value["id"].removeprefix("retailer_insights."): value["label"]
        for category in analysis_categories()
        if category["id"] == "retailer_insights"
        for value in category["values"]
    }
    return sorted(
        [
            {
                "key": key,
                "name": labels.get(key, label(key)),
                "conversations": len({r["session_id"] for r in records}),
                "prevalence": ratio(len({r["session_id"] for r in records}), sample),
                "sample": sample,
            }
            for key, records in group(rows, lambda r: r["item"].get("category", "other")).items()
        ],
        key=lambda r: -r["conversations"],
    )


def signals(current, previous, metrics, previous_metrics, conversations, previous_conversations):
    rules = policy()
    minimum = rules["minimum_sample"]
    result = []
    old_products = {r["key"]: r for r in product_table(previous.get("products", []))}
    for row in product_table(current.get("products", [])):
        if row["discussed"] < minimum:
            continue
        old = old_products.get(row["key"])
        if (
            old
            and old["discussed"] >= minimum
            and old["acceptance"] - row["acceptance"] >= rules["acceptance_decline_points"]
        ):
            result.append(
                Signal(
                    rule="acceptance_decline",
                    metric="acceptance",
                    title=f"Acceptance declined: {row['name']}",
                    description=f"Down {old['acceptance'] - row['acceptance']:.1f} percentage points against the previous equivalent period.",
                    entity=row["name"],
                    count=row["discussed"],
                    current=row["acceptance"],
                    previous=old["acceptance"],
                    filters={"product": row["key"]},
                )
            )
        elif row["acceptance"] < rules["low_acceptance_percent"]:
            result.append(
                Signal(
                    rule="low_acceptance",
                    metric="acceptance",
                    title=f"Review product traction: {row['name']}",
                    description=f"{row['acceptance']:.1f}% acceptance across {row['discussed']} product discussions.",
                    entity=row["name"],
                    count=row["discussed"],
                    current=row["acceptance"],
                    filters={"product": row["key"]},
                )
            )
    prior_competitors = {
        r["key"]: r for r in competitor_table(previous.get("competitors", []), previous_conversations)
    }
    for row in competitor_table(current.get("competitors", []), conversations):
        old = prior_competitors.get(row["key"])
        if (
            row["conversations"] >= minimum
            and not old
            and sum(r["n"] for r in previous_conversations if r["v2"]) >= minimum
        ):
            result.append(
                Signal(
                    rule="newly_observed",
                    metric="competitor_mentions",
                    title=f"Newly observed in this comparison: {row['name']}",
                    description="Not observed in the previous period's retained V2 conversations; this does not imply a newly launched competitor.",
                    entity=row["name"],
                    count=row["conversations"],
                    current=row["prevalence"],
                    filters={"competitor": row["key"]},
                )
            )
        elif (
            old
            and row["conversations"] >= minimum
            and old["conversations"] >= minimum
            and row["prevalence"] - old["prevalence"] >= rules["competitor_growth_points"]
        ):
            result.append(
                Signal(
                    rule="competitor_growth",
                    metric="competitor_mentions",
                    title=f"More conversations mention {row['name']}",
                    description="Mention prevalence increased against the previous equivalent period.",
                    entity=row["name"],
                    count=row["conversations"],
                    current=row["prevalence"],
                    previous=old["prevalence"],
                    filters={"competitor": row["key"]},
                )
            )
    for row in sorted(
        skills(current.get("evaluations", [])), key=lambda r: r["score"] if r["score"] is not None else 11
    ):
        if row["assessments"] >= minimum and row["score"] < rules["weak_skill_score"]:
            result.append(
                Signal(
                    rule="weak_skill",
                    metric="criterion_score",
                    title=f"Coaching focus: {row['criterion']}",
                    description=f"{row['salesperson']} averaged {row['score']:.1f}/10 over {row['assessments']} assessments.",
                    entity=row["salesperson"],
                    count=row["assessments"],
                    current=row["score"],
                    filters={"salesperson": row["salesperson"], "criterion": row["criterion_id"]},
                )
            )
    for row in retailer_categories(current.get("retailer_insights", []), conversations):
        if row["conversations"] >= minimum and row["key"] in {
            "supply",
            "inventory",
            "credit_payment",
            "price_sensitivity",
        }:
            result.append(
                Signal(
                    rule="repeated_concern",
                    metric="retailer_concern_prevalence",
                    title=f"Repeated retailer concern: {row['name']}",
                    description=f"Reported in {row['conversations']} conversations; inspect the original statements before deciding on an intervention.",
                    entity=row["name"],
                    count=row["conversations"],
                    current=row["prevalence"],
                    filters={"concern": row["key"]},
                )
            )
    now, before = metrics["scheme_accuracy"], previous_metrics["scheme_accuracy"]
    if (
        (now.denominator or 0) >= minimum
        and (before.denominator or 0) >= minimum
        and before.value - now.value >= rules["acceptance_decline_points"]
    ):
        result.append(
            Signal(
                rule="scheme_accuracy_decline",
                metric="scheme_accuracy",
                title="Promotion communication accuracy declined",
                description=f"Down {before.value - now.value:.1f} percentage points against the previous equivalent period.",
                entity="Schemes",
                count=int(now.denominator),
                current=now.value,
                previous=before.value,
            )
        )
    return result[: rules["maximum_signals"]]


SECTION_TOPICS = {
    "overview": [
        "products",
        "schemes",
        "retailer_insights",
        "competitors",
        "competitive_objections",
        "evaluations",
    ],
    "salespersons": [
        "products",
        "schemes",
        "competitive_objections",
        "evaluations",
        "coaching",
        "strengths",
        "sales_opportunities",
    ],
    "products": ["products"],
    "schemes": ["schemes", "missed_schemes"],
    "retailers": ["products", "retailer_insights", "action_items", "competitors", "schemes"],
    "competitors": ["products", "competitors", "competitive_objections", "retailer_insights"],
    "territories": ["products", "schemes", "retailer_insights", "competitors"],
    "opportunities": ["products", "sales_opportunities", "missed_schemes", "action_items"],
}


def product_outcome_rankings(products, outcome):
    """Rank observed outcomes by count; rates retain all product discussions."""
    return sorted(
        [
            {"key": row["key"], "name": row["name"], "count": row[outcome],
             "discussed": row["discussed"], "rate": ratio(row[outcome], row["discussed"]),
             "sufficient": row["sufficient"]}
            for row in products if row[outcome] > 0
        ],
        key=lambda row: (-row["count"], -row["rate"], row["name"], row["key"]),
    )[:6]


def product_outcome_heatmap_cells(records, ranked, outcome):
    """Product-by-territory rates; an absent discussion stays unavailable, not zero."""
    territories = sorted({row.get("territory") or "Unknown" for row in records})
    grouped = group(records, lambda row: (row["product_key"], row.get("territory") or "Unknown"))
    totals = {key: Counter(row["item"].get("outcome", "unknown") for row in rows)
              for key, rows in group(records, lambda row: row["product_key"]).items()}
    return [
        {"key": product["key"], "name": product["name"], "territory": territory,
         "count": counts[outcome], "overall_count": totals[product["key"]][outcome], "overall_rank": rank,
         "discussed": len(observed),
         "rate": ratio(counts[outcome], len(observed)),
         "outcomes": {name: counts[name] for name in ("accepted", "rejected", "deferred", "discussed_only", "unknown")},
         "sufficient": product["sufficient"]}
        for rank, product in enumerate(ranked, 1) for territory in territories
        for observed in [grouped.get((product["key"], territory), [])]
        for counts in [Counter(row["item"].get("outcome", "unknown") for row in observed)]
    ]


def overview_panels(conversations, topics):
    """Small executive datasets, preserving session grain and rubric compatibility."""
    products = topics.get("products", [])
    product_rows = product_table(products)
    denominator = sum(r["product_assessable"] for r in conversations)
    by_key = group(products, lambda r: r["product_key"])
    for row in product_rows:
        row["conversations"] = len({r["session_id"] for r in by_key[row["key"]]})
        row["frequency"] = ratio(row["conversations"], denominator)
        row["sample"] = denominator
        row["sufficient"] = row["conversations"] >= policy()["minimum_sample"]
    own = {(r["session_id"], r["item"]["product_id"]): r for r in products}
    names = {r["key"]: r["name"] for r in product_rows}
    threats, competitor_names = defaultdict(set), {}
    for row in topics.get("competitors", []):
        item = row["item"]
        product = own.get((row["session_id"], item.get("own_product_id")))
        if product and item.get("identification_status") == "identified" and item.get("competitor_name"):
            competitor = competitor_key(item["competitor_name"])
            competitor_names.setdefault(competitor, item["competitor_name"])
            threats[(product["product_key"], competitor)].add(row["session_id"])
    threat_rows = [
        {
            "product_key": p,
            "product": names[p],
            "competitor_key": c,
            "competitor": competitor_names[c],
            "count": len(sessions),
        }
        for (p, c), sessions in threats.items()
    ]
    cohorts = defaultdict(list)
    for row in topics.get("evaluations", []):
        if row["item"].get("applicability") == "applicable" and row["item"].get("score") is not None:
            signature = json.dumps(row.get("definition", {}), sort_keys=True)
            cohorts[(row["item"]["criterion_id"], signature)].append(row)
    candidates = defaultdict(list)
    for (criterion, _signature), rows in cohorts.items():
        candidates[criterion].append(
            {
                "criterion_id": criterion,
                "name": rows[0].get("definition", {}).get("name", label(criterion)),
                "score": average([r["item"]["score"] for r in rows]),
                "assessments": len(rows),
            }
        )
    profile = []
    for rows in candidates.values():
        selected = max(rows, key=lambda r: r["assessments"])
        profile.append({**selected, "multiple_definitions": len(rows) > 1})
    return {
        "product_matrix": product_rows,
        "most_accepted_products": product_outcome_rankings(product_rows, "accepted"),
        "most_rejected_products": product_outcome_rankings(product_rows, "rejected"),
        "threat_matrix": threat_rows,
        "skill_profile": sorted(profile, key=lambda r: -r["score"]),
    }


def salesperson_panels(filters, conversations, topics):
    """Compact team views; ranking and each matrix use compatible scoring cohorts."""
    minimum = policy()["minimum_sample"]
    scored_rubrics = {r["rubric"] for r in conversations if r["scored"]}
    table = performance_table(conversations, topics, "salesperson")
    for row in table:
        row["eligible_for_ranking"] = (
            len(scored_rubrics) == 1
            and row["name"] != "Unknown"
            and row["score"] is not None
            and row["scored"] >= minimum
        )
    eligible = sorted([r for r in table if r["eligible_for_ranking"]], key=lambda r: (-r["score"], r["name"]))
    ranked = [{**r, "rank": index + 1} for index, r in enumerate(eligible)]
    days = (filters.end - filters.start).days + 1
    interval = "day" if days <= 45 else "week" if days <= 180 else "month"

    def bucket(row):
        day = row["day"]
        if interval == "week":
            from datetime import timedelta

            return day - timedelta(days=day.weekday())
        return day.replace(day=1) if interval == "month" else day

    trend = []
    for day, records in sorted(group(conversations, bucket).items()):
        m = totals(records, {})["score"]
        trend.append(
            {
                "date": str(day),
                "score": m.value if len(scored_rubrics) == 1 and (m.denominator or 0) >= minimum else None,
                "assessed": m.denominator,
                "interval": interval,
            }
        )
    weights = Counter()
    for row in conversations:
        weights[row["rubric"]] += row["scored"]
    cohort = weights.most_common(1)[0][0] if weights else ""
    cohort_conversations = [r for r in conversations if r["rubric"] == cohort]
    cohort_table = performance_table(cohort_conversations, {}, "salesperson")
    people = sorted(
        [
            r
            for r in cohort_table
            if r["name"] != "Unknown" and r["score"] is not None and r["scored"] >= minimum
        ],
        key=lambda r: (-r["score"], r["name"]),
    )
    assessments = [r for r in topics.get("evaluations", []) if r["rubric"] == cohort]
    criterion_rows = group(assessments, lambda r: r["item"]["criterion_id"])
    cells, coaching = [], []
    for criterion, rows in criterion_rows.items():
        definition = rows[0].get("definition", {})
        title = definition.get("name", label(criterion))
        for person in people:
            scores = [
                r["item"]["score"]
                for r in rows
                if r["salesperson"] == person["name"]
                and r["item"].get("applicability") == "applicable"
                and r["item"].get("score") is not None
            ]
            cells.append(
                {
                    "salesperson": person["name"],
                    "criterion": title,
                    "criterion_id": criterion,
                    "score": average(scores),
                    "assessments": len(scores),
                    "rubric": cohort,
                }
            )
        applicable = [
            r
            for r in rows
            if r["item"].get("applicability") == "applicable" and r["item"].get("score") is not None
        ]
        score = average([r["item"]["score"] for r in applicable])
        if len(applicable) < minimum or score is None or score >= policy()["skill_strong_score"]:
            continue
        recommendations = [
            r["item"]
            for r in topics.get("coaching", [])
            if r["rubric"] == cohort and r["item"].get("criterion_id") == criterion
        ]
        recommendation = next(
            (
                item.get("recommended_approach") or item.get("description")
                for item in recommendations
                if item.get("recommended_approach") or item.get("description")
            ),
            None,
        )
        weakest = min(applicable, key=lambda r: r["item"]["score"])
        coaching.append(
            {
                "criterion": title,
                "criterion_id": criterion,
                "rubric": cohort,
                "score": score,
                "assessments": len(applicable),
                "explanation": weakest["item"].get("justification", ""),
                "recommendation": recommendation or "Review the stored assessments for this skill.",
                "priority": "Priority" if score < policy()["skill_satisfactory_score"] else "Focus",
            }
        )
    return {
        "leaderboard": ranked,
        "team_trend": trend,
        "skill_matrix": cells,
        "skill_people": [{"name": r["name"]} for r in people],
        "coaching_priorities": sorted(coaching, key=lambda r: (r["score"], -r["assessments"]))[:3],
        "performance_context": [
            {
                "mixed_rubrics": len(scored_rubrics) > 1,
                "matrix_rubric": cohort,
                "minimum_sample": minimum,
                "interval": interval,
            }
        ],
    }


def product_panels(conversations, rows):
    """Product-level commitments, conservative barriers and sample-gated actions."""
    settings = policy()
    minimum = settings["minimum_sample"]
    threshold = settings.get("product_high_performing_percent", 80)
    frequency_threshold = settings.get("product_matrix_frequency_percent", 50)
    products = overview_panels(conversations, {"products": rows})["product_matrix"]
    barriers, insights = [], []
    for product in products:
        product["sufficient"] = product["sufficient"] and product["discussed"] - product["unknown"] >= minimum
        records = [r for r in rows if r["product_key"] == product["key"]]
        counts = Counter()
        for record in records:
            if record["item"].get("outcome") not in {"rejected", "deferred"}:
                continue
            # Count each category once per canonical product record. Descriptions
            # remain in the original result, available through the detail service.
            categories = {reason_category(text) for text in record["item"].get("purchase_barriers", [])}
            counts.update(categories)
        for category, n in counts.most_common():
            barriers.append(
                {
                    "product_key": product["key"],
                    "product": product["name"],
                    "category": category,
                    "name": label(category),
                    "count": n,
                }
            )
        product["classification"] = None
        if not product["sufficient"] or product["frequency"] is None:
            continue
        high_frequency = product["frequency"] >= frequency_threshold
        high_acceptance = product["acceptance"] >= threshold
        kind = (
            "strong"
            if high_frequency and high_acceptance
            else "expand"
            if high_acceptance
            else "conversion"
            if high_frequency
            else "low"
        )
        product["classification"] = kind
        titles = {
            "strong": "is a strong performer",
            "expand": "has an opportunity for wider reach",
            "conversion": "has a conversion opportunity",
            "low": "needs further investigation",
        }
        actions = {
            "strong": ("Maintain", "Maintain product promotion efforts and monitor continued acceptance."),
            "expand": ("Expand", "Explore product promotion in additional relevant stores."),
            "conversion": ("Prioritize", "Review commercial positioning and the recorded purchase barriers."),
            "low": ("Investigate", "Review product fit and retailer demand before increasing promotion."),
        }
        action, recommendation = actions[kind]
        barrier_note = ""
        if counts:
            top, n = counts.most_common(1)[0]
            barrier_note = (
                f" Most recorded barrier: {label(top).lower()} ({n} product records)."
                if top != "unclassified"
                else " Some barrier descriptions remain unclassified."
            )
        insights.append(
            {
                "product_key": product["key"],
                "product": product["name"],
                "type": kind,
                "action": action,
                "title": f"{product['name']} {titles[kind]}",
                "description": f"{product['frequency']:.1f}% discussion frequency and {product['acceptance']:.1f}% acceptance across {product['conversations']} conversations."
                + barrier_note,
                "recommendation": recommendation,
                "sample": product["conversations"],
            }
        )
    products.sort(key=lambda r: (-r["conversations"], -r["discussed"], r["name"]))
    insights.sort(
        key=lambda r: (
            {"conversion": 0, "expand": 1, "strong": 2, "low": 3}[r["type"]],
            -r["sample"],
            r["product"],
        )
    )
    assessable = sum(r["product_assessable"] for r in conversations)
    return {
        "product_opportunities": products,
        "product_barriers": barriers,
        "product_actions": insights[:3],
        "product_recommendations": insights,
        "product_policy": [
            {
                "minimum_sample": minimum,
                "acceptance_threshold": threshold,
                "frequency_threshold": frequency_threshold,
                "assessable_conversations": assessable,
            }
        ],
    }, {
        "distinct_products": count("Products Discussed", len(products) if assessable else None),
        "acceptance": rate(
            "Product Acceptance Rate",
            sum(r["accepted"] for r in products),
            sum(r["discussed"] for r in products),
        ),
        "purchase_commitments": rate(
            "Purchase Commitment Rate",
            sum(r["item"].get("order_status") == "verbal_commitment" for r in rows) if assessable else 0,
            len(rows) if assessable else 0,
        ),
        "high_performing": count(
            "High Performing Products",
            sum(p["sufficient"] and p["acceptance"] >= threshold for p in products) if assessable else None,
        ),
    }


def scheme_panels(filters, conversations, topics):
    """Promotional measures and signals from stored, explicitly assessed records."""
    minimum = policy()["minimum_sample"]
    high = policy().get("scheme_high_influence_percent", 80)
    low = policy().get("scheme_low_influence_percent", 40)

    def unique(rows, field):
        return list({(r["run_id"], r["item"][field]): r for r in rows}.values())

    rows = unique(topics.get("schemes", []), "scheme_id")
    missed = unique(topics.get("missed_schemes", []), "missed_scheme_id")
    missed = [
        r
        for r in missed
        if r["item"].get("eligibility_status") == "eligible" and r["item"].get("catalogue_scheme_id")
    ]

    def key(row):
        return row["item"].get("catalogue_scheme_id") or "unmatched:" + normalize(
            row["item"].get("scheme_name")
        )

    metrics = totals(conversations, {"schemes": rows})
    available = bool(rows) or sum(r.get("scheme_assessable", 0) for r in conversations) > 0
    influenced = sum(
        r["item"].get("purchase_influence") in {"scheme_driven_conversion", "scheme_driven_upsell"}
        for r in rows
    )
    result_metrics = {
        "schemes_discussed": count("Schemes Discussed", len(rows) if available else None),
        "scheme_accuracy": metrics["scheme_accuracy"].model_copy(
            update={"label": "Scheme Communication Accuracy"}
        ),
        "influenced": count("Scheme-Influenced Purchases", influenced if available else None),
        "scheme_influence": metrics["scheme_influence"].model_copy(update={"label": "Scheme Influence Rate"}),
    }
    table = scheme_table(rows)
    by_key = group(rows, key)
    for record in table:
        members = by_key[record["key"]]
        counts = Counter(r["item"].get("purchase_influence", "unknown") for r in members)
        known = [r for r in members if r["item"].get("purchase_influence") not in {None, "unknown"}]
        record.update(
            conversations=len({r["session_id"] for r in known}),
            regular=counts["regular_purchase"],
            rejected=counts["rejected"],
            unknown=counts["unknown"],
            unmatched=not members[0]["item"].get("catalogue_scheme_id"),
        )
        record["sufficient"] = record["influence_sample"] >= minimum and record["conversations"] >= minimum
    ranked = sorted(
        [r for r in table if r["sufficient"] and r["influence"] is not None],
        key=lambda r: (-r["influence"], -r["influence_sample"], r["name"]),
    )
    mismatch = [
        r
        for r in rows
        if r["item"].get("accuracy") == "mismatch" and r["item"].get("eligibility_status") == "eligible"
    ]
    gaps = []
    if missed:
        gaps.append({"key": "missed", "name": "Eligible scheme not communicated", "count": len(missed)})
    if mismatch:
        gaps.append({"key": "mismatch", "name": "Communicated terms mismatch", "count": len(mismatch)})
    gaps.sort(key=lambda r: -r["count"])
    days = (filters.end - filters.start).days + 1
    interval = "day" if days <= 45 else "week" if days <= 180 else "month"

    def period(row):
        from datetime import timedelta

        day = row["day"]
        return (
            day
            if interval == "day"
            else day - timedelta(days=day.weekday())
            if interval == "week"
            else day.replace(day=1)
        )

    trend = []
    for day, members in sorted(group(rows, period).items()):
        metric = totals([], {"schemes": members})["scheme_influence"]
        known = {
            r["session_id"] for r in members if r["item"].get("purchase_influence") not in {None, "unknown"}
        }
        trend.append(
            {
                "date": str(day),
                "rate": metric.value
                if (metric.denominator or 0) >= minimum and len(known) >= minimum
                else None,
                "assessed": metric.denominator,
                "influenced": metric.numerator,
                "interval": interval,
            }
        )
    actions = []
    for row in ranked:
        if row["influence"] >= high:
            action, title, recommendation = (
                "Maintain",
                "has strong reported influence",
                "Maintain promotion awareness and monitor retailer responses.",
            )
        elif row["influence"] < low:
            action, title, recommendation = (
                "Improve",
                "needs attention",
                "Review promotional attractiveness and the stored retailer feedback.",
            )
        else:
            continue
        actions.append(
            {
                "scheme": row["key"],
                "scheme_name": row["name"],
                "gap": "",
                "action": action,
                "title": f"{row['name']} {title}",
                "description": f"{row['influence']:.1f}% influence across {int(row['influence_sample'])} assessed scheme records in {row['conversations']} conversations.",
                "recommendation": recommendation,
                "count": row["influence_sample"],
                "influence": row["influence"],
                "conversations": row["conversations"],
            }
        )
    if len(missed) >= minimum and len({r["session_id"] for r in missed}) >= minimum:
        actions.insert(
            0,
            {
                "scheme": "",
                "scheme_name": "Promotional communication",
                "gap": "missed",
                "action": "Prioritize",
                "title": "Eligible promotional opportunities were missed",
                "description": f"{len(missed)} confirmed eligible scheme records were not communicated.",
                "recommendation": "Reinforce awareness of applicable promotions among salespersons.",
                "count": len(missed),
            },
        )
    if len(mismatch) >= minimum and len({r["session_id"] for r in mismatch}) >= minimum:
        actions.insert(
            0,
            {
                "scheme": "",
                "scheme_name": "Promotional communication",
                "gap": "mismatch",
                "action": "Focus",
                "title": "Scheme communication needs review",
                "description": f"{len(mismatch)} eligible, assessable records contain a communicated-terms mismatch.",
                "recommendation": "Review the approved terms alongside the communicated wording.",
                "count": len(mismatch),
            },
        )

    low_performers = sorted(
        [row for row in actions if row["action"] == "Improve"],
        key=lambda row: (row["influence"], -row["count"], row["scheme_name"]),
    )

    def comparison(dimension):
        output = []
        for value, members in group(rows, lambda r: r[dimension]).items():
            m = totals([], {"schemes": members})
            output.append(
                {
                    "name": value,
                    "discussions": len(members),
                    "influenced": int(m["scheme_influence"].numerator),
                    "influence": m["scheme_influence"].value,
                    "influence_sample": m["scheme_influence"].denominator,
                    "accuracy": m["scheme_accuracy"].value,
                    "accuracy_sample": m["scheme_accuracy"].denominator,
                }
            )
        return output

    choices = {r["key"]: r["name"] for r in table}
    for row in missed:
        choices.setdefault(
            key(row), row.get("catalogue_scheme_name") or "Approved promotion (not communicated)"
        )
    return {
        "scheme_performance": table,
        "scheme_ranked": ranked,
        "scheme_trend": trend,
        "communication_gaps": gaps,
        "scheme_actions": (low_performers or actions)[:3],
        "scheme_recommendations": actions,
        "scheme_people": comparison("salesperson"),
        "scheme_territories": comparison("territory"),
        "scheme_choices": [{"key": k, "name": v} for k, v in choices.items()],
        "scheme_policy": [
            {"minimum_sample": minimum, "high_influence": high, "low_influence": low, "interval": interval}
        ],
        "scheme_influence_details": distribution(rows, "purchase_influence"),
        "scheme_accuracy_details": distribution(rows, "accuracy"),
    }, result_metrics


def retailer_territory_rankings(conversations, products):
    """Compare store outcomes within each territory, with disjoint top/bottom groups."""
    from backend.app.services.competitor_analytics import unique
    from backend.app.services.territory_analytics import identity

    minimum = policy()["minimum_sample"]
    product_groups = group(unique(products, "product_id"), lambda row: (identity(row["territory"]), row["store_key"]))
    stores = group(
        [row for row in conversations if identity(row["territory"])],
        lambda row: (identity(row["territory"]), row["store_key"]),
    )
    territories = defaultdict(list)
    for (territory, store), visits in stores.items():
        members = product_groups.get((territory, store), [])
        metrics = totals(visits, {"products": members})
        known_product_visits = {
            row["session_id"] for row in members
            if row["item"].get("outcome") in {"accepted", "rejected", "deferred", "discussed_only"}
        }
        territories[territory].append({
            "key": store,
            "name": visits[0]["store"],
            "address": visits[0].get("address", ""),
            "territory": territory,
            "conversations": sum(row["n"] for row in visits),
            "commitment": metrics["commitment"].value,
            "commitment_sample": metrics["commitment"].denominator,
            "acceptance": metrics["acceptance"].value,
            "acceptance_sample": metrics["acceptance"].denominator,
            "acceptance_conversations": len(known_product_visits),
        })
    output = []
    for territory, rows in sorted(territories.items()):
        for metric in ("commitment", "acceptance"):
            ranked = sorted(
                [row for row in rows if row[metric] is not None
                 and (row[f"{metric}_sample"] or 0) >= minimum
                 and (metric != "acceptance" or row["acceptance_conversations"] >= minimum)],
                key=lambda row: (-row[metric], -row[f"{metric}_sample"], row["name"], row["address"], row["key"]),
            )
            ranked = [{**row, "rank": index + 1} for index, row in enumerate(ranked)]
            top_count = min(2, (len(ranked) + 1) // 2)
            remaining = ranked[top_count:]
            output.append({
                "territory": territory,
                "metric": metric,
                "eligible": len(ranked),
                "excluded": len(rows) - len(ranked),
                "top": ranked[:top_count],
                "bottom": remaining[-2:][::-1],
                "all_tied": len(ranked) > 1 and ranked[0][metric] == ranked[-1][metric],
            })
    return output


def retailer_panels(filters, conversations, topics):
    """Voice-of-retailer measures with explicit record types and store identity."""
    minimum = policy()["minimum_sample"]
    records = list(
        {(r["run_id"], r["item"]["insight_id"]): r for r in topics.get("retailer_insights", [])}.values()
    )
    stated_switches = [
        r
        for r in records
        if r["item"].get("category") == "switching_condition"
        and r["item"].get("finding_type") == "retailer_statement"
    ]
    identified = [
        r for r in conversations if normalize(r["store"]) not in {"", "unknown", "n/a", "not specified"}
    ]
    identities = {r["store_key"] for r in identified}
    sample = sum(r["retailer_assessable"] for r in conversations)
    available = bool(records) or sample > 0
    metrics = {
        "retailers_engaged": count("Retailers Engaged", len(identities)),
        "retailer_records": count("Retailer Insights Identified", len(records) if available else None),
        "switching_opportunities": count(
            "Brand Switching Opportunities", len(stated_switches) if available else None
        ),
        "commitment": totals(conversations, {})["commitment"].model_copy(
            update={"label": "Purchase Commitment Rate"}
        ),
    }
    categories = retailer_categories(records, conversations)
    for row in categories:
        members = [r for r in records if r["item"].get("category") == row["key"]]
        row["statements"] = sum(r["item"].get("finding_type") == "retailer_statement" for r in members)
        row["observations"] = sum(r["item"].get("finding_type") == "observation" for r in members)
        row["inferences"] = sum(r["item"].get("finding_type") == "inference" for r in members)
    days = (filters.end - filters.start).days + 1
    interval = "day" if days <= 45 else "week" if days <= 180 else "month"

    def bucket(row):
        from datetime import timedelta

        day = row["day"]
        return (
            day
            if interval == "day"
            else day - timedelta(days=day.weekday())
            if interval == "week"
            else day.replace(day=1)
        )

    record_groups = group(records, bucket)
    trends = []
    for day, convs in sorted(group(conversations, bucket).items()):
        n = sum(r["retailer_assessable"] for r in convs)
        for category in categories:
            numerator = len(
                {
                    r["session_id"]
                    for r in record_groups.get(day, [])
                    if r["item"].get("category") == category["key"]
                }
            )
            trends.append(
                {
                    "date": str(day),
                    "category": category["key"],
                    "name": category["name"],
                    "count": numerator,
                    "sample": n,
                    "prevalence": ratio(numerator, n) if n >= minimum else None,
                    "interval": interval,
                }
            )
    performance = []
    for identity, convs in group(identified, lambda r: r["store_key"]).items():
        products = [r for r in topics.get("products", []) if r["store_key"] == identity]
        values = totals(convs, {"products": products})
        territories = sorted({r["territory"] for r in convs if r["territory"] != "Unknown"})
        performance.append(
            {
                "key": identity,
                "name": convs[0]["store"],
                "address": convs[0].get("address", ""),
                "territories": territories,
                "conversations": sum(r["n"] for r in convs),
                "commitment": values["commitment"].value,
                "commitment_sample": values["commitment"].denominator,
                "acceptance": values["acceptance"].value,
                "acceptance_sample": values["acceptance"].denominator,
                "last_visit": str(max(r["day"] for r in convs)),
            }
        )
    performance.sort(key=lambda r: (-r["conversations"], r["name"], r["address"]))

    actions = []
    switches = {r["session_id"] for r in stated_switches}
    if len(switches) >= minimum:
        actions.append(
            {
                "category": "switching_condition",
                "action": "Investigate",
                "title": "Retailer-stated switching conditions identified",
                "description": f"{len(stated_switches)} stated conditions across {len(switches)} conversations. These are not confirmed conversions.",
                "recommendation": "Review stated conditions against approved commercial offers before following up.",
                "sample": len(switches),
                "source": "retailer_statement",
            }
        )
    influenced = {
        r["session_id"]
        for r in topics.get("schemes", [])
        if r["item"].get("purchase_influence") in {"scheme_driven_conversion", "scheme_driven_upsell"}
    }
    inventory_barriers = {
        r["session_id"]
        for r in topics.get("products", [])
        if r["item"].get("outcome") in {"rejected", "deferred"}
        and any(reason_category(text) == "inventory" for text in r["item"].get("purchase_barriers", []))
    }
    if len(inventory_barriers) >= minimum:
        actions.append(
            {
                "category": "inventory",
                "action": "Address",
                "title": "Inventory-related purchase barriers recur",
                "description": f"{len(inventory_barriers)} conversations contain inventory-related barriers for rejected or deferred products.",
                "recommendation": "Review stock conditions and replenishment needs before adjusting visit priorities.",
                "sample": len(inventory_barriers),
                "source": "product_barriers",
            }
        )
    if len(influenced) >= minimum:
        actions.append(
            {
                "category": "promotional_influence",
                "action": "Leverage",
                "title": "Promotions had reported purchase influence",
                "description": f"{len(influenced)} conversations contain explicitly scheme-driven conversions or upselling findings.",
                "recommendation": "Reinforce relevant approved promotional communication and review retailer responses.",
                "sample": len(influenced),
                "source": "scheme_analysis",
            }
        )
    recommendations = {
        "profitability": "Review retailer margin concerns against approved commercial terms.",
        "price_sensitivity": "Review the original pricing statements before adjusting commercial positioning.",
        "promotional_influence": "Explore relevant approved offers; interest alone does not prove purchase influence.",
        "customer_demand": "Review reported customer preferences before the next visit.",
        "supply": "Review recorded supply concerns and arrange an appropriate follow-up.",
        "credit_payment": "Review the stated payment and credit concerns against approved terms.",
        "brand_preference": "Review recorded brand preferences and the reasons given.",
        "inventory": "Review original stock-related findings before adjusting visit priorities.",
    }
    covered = {r["category"] for r in actions}
    for row in categories:
        if row["conversations"] < minimum or row["key"] in covered or row["key"] not in recommendations:
            continue
        actions.append(
            {
                "category": row["key"],
                "action": "Monitor",
                "title": f"{row['name']} is a recurring retailer topic",
                "description": f"Captured in {row['conversations']} distinct conversations, including statements and supported interpretations.",
                "recommendation": recommendations[row["key"]],
                "sample": row["conversations"],
                "source": "retailer_insights",
            }
        )
    return {
        "retailer_priorities": categories,
        "retailer_trends": trends,
        "retailer_performance": performance,
        "retailer_territory_rankings": retailer_territory_rankings(identified, topics.get("products", [])),
        "retailer_actions": actions[:3],
        "retailer_recommendations": actions,
        "retailer_context": [
            {
                "minimum_sample": minimum,
                "interval": interval,
                "assessable_conversations": sample,
                "unidentified_conversations": sum(
                    r["n"] for r in conversations if r["store_key"] not in identities
                ),
                "missing_address_profiles": sum(not r["address"] for r in performance),
            }
        ],
    }, metrics


def build(section, filters, conversations, topics, previous_conversations=None, previous=None):
    previous_conversations, previous = previous_conversations or [], previous or {}
    metrics = totals(conversations, topics)
    old_metrics = totals(previous_conversations, previous)
    comparable = {r["rubric"] for r in conversations + previous_conversations if r["scored"]}
    for key, metric in metrics.items():
        old = old_metrics[key]
        metric.previous = (
            old.value if previous_conversations and (key != "score" or len(comparable) == 1) else None
        )
        metric.delta = (
            round(metric.value - metric.previous, 2)
            if metric.value is not None and metric.previous is not None
            else None
        )
    datasets = {}
    if section == "overview":
        minimum = policy()["minimum_sample"]
        for key, metric in metrics.items():
            current_sample = (
                metric.denominator if metric.denominator is not None else metrics["conversations"].value
            )
            prior_sample = (
                old_metrics[key].denominator
                if old_metrics[key].denominator is not None
                else old_metrics["conversations"].value
            )
            if (current_sample or 0) < minimum or (prior_sample or 0) < minimum:
                metric.delta = None
    if section in {"overview", "products", "territories"}:
        datasets["products"] = product_table(topics.get("products", []))
    if section in {"overview", "salespersons", "territories"}:
        trend = []
        for (day, person, rubric), records in group(
            conversations, lambda r: (str(r["day"]), r["salesperson"], r["rubric"])
        ).items():
            m = totals(records, {})
            trend.append(
                {
                    "date": day,
                    "series": person + " · " + rubric[:6],
                    "score": m["score"].value,
                    "assessed": m["score"].denominator,
                    "conversations": m["conversations"].value,
                }
            )
        datasets["trend"] = sorted(trend, key=lambda r: r["date"])
    if section == "overview":
        datasets.update(overview_panels(conversations, topics))
        outcomes = Counter()
        for row in conversations:
            outcomes[row["outcome"] or "unknown"] += row["n"]
        datasets["outcomes"] = [{"name": label(k), "key": k, "count": v} for k, v in outcomes.items()]
    if "retailer_insights" in topics:
        datasets["retailer_concerns"] = retailer_categories(topics["retailer_insights"], conversations)
    if "competitors" in topics:
        datasets["competitors"] = competitor_table(topics["competitors"], conversations)
    if section == "salespersons":
        datasets["salespersons"] = performance_table(conversations, topics, "salesperson")
        datasets["skills"] = skills(topics["evaluations"])
        metrics["active"] = count(
            "Active salesperson labels",
            len({normalize(r["salesperson"]) for r in conversations if r["salesperson"] != "Unknown"}),
        )
        datasets.update(salesperson_panels(filters, conversations, topics))
        best = datasets["leaderboard"][:1]
        metrics["top_score"] = Metric(
            label="Top Performer Score",
            value=best[0]["score"] if best else None,
            unit="/100",
            denominator=best[0]["scored"] if best else None,
        )
        old_active = len(
            {normalize(r["salesperson"]) for r in previous_conversations if r["salesperson"] != "Unknown"}
        )
        if metrics["active"].value >= policy()["minimum_sample"] and old_active >= policy()["minimum_sample"]:
            metrics["active"].previous = old_active
            metrics["active"].delta = metrics["active"].value - old_active
        for key in ("conversations", "score"):
            metric, prior = metrics[key], old_metrics[key]
            if (metric.denominator if key == "score" else metric.value or 0) < policy()["minimum_sample"] or (
                prior.denominator if key == "score" else prior.value or 0
            ) < policy()["minimum_sample"]:
                metric.delta = None
    if section == "products":
        panels, product_metrics = product_panels(conversations, topics["products"])
        datasets.update(panels)
        _old_panels, old_product_metrics = product_panels(
            previous_conversations, previous.get("products", [])
        )
        metrics.update(product_metrics)
        minimum = policy()["minimum_sample"]
        if (
            sum(r["product_assessable"] for r in conversations) >= minimum
            and sum(r["product_assessable"] for r in previous_conversations) >= minimum
        ):
            for key, metric in product_metrics.items():
                old = old_product_metrics[key]
                metric.previous = old.value
                metric.delta = (
                    round(metric.value - old.value, 2)
                    if metric.value is not None and old.value is not None
                    else None
                )
        datasets["barriers"] = reasons(topics["products"], "purchase_barriers")
        datasets["purchase_drivers"] = distribution(topics["products"], "purchase_driver")
        metrics["rejected"] = count(
            "Rejected product records",
            sum(r["item"].get("outcome") == "rejected" for r in topics["products"]),
        )
        metrics["deferred"] = count(
            "Deferred product records",
            sum(r["item"].get("outcome") == "deferred" for r in topics["products"]),
        )
        datasets["product_trend"] = [
            dict(product, date=str(day))
            for day, rows in group(topics["products"], lambda r: r["day"]).items()
            for product in product_table(rows)
        ]
    if section == "schemes":
        panels, scheme_metrics = scheme_panels(filters, conversations, topics)
        datasets.update(panels)
        metrics.update(scheme_metrics)
        _old, previous_scheme_metrics = scheme_panels(filters.previous(), previous_conversations, previous)
        minimum = policy()["minimum_sample"]
        for key, metric in scheme_metrics.items():
            prior = previous_scheme_metrics[key]
            current_sample = (
                metric.denominator
                if metric.denominator is not None
                else sum(r.get("scheme_assessable", 0) for r in conversations)
            )
            previous_sample = (
                prior.denominator
                if prior.denominator is not None
                else sum(r.get("scheme_assessable", 0) for r in previous_conversations)
            )
            metric.previous = prior.value
            metric.delta = (
                round(metric.value - prior.value, 2)
                if metric.value is not None
                and prior.value is not None
                and (current_sample or 0) >= minimum
                and (previous_sample or 0) >= minimum
                else None
            )
        datasets["schemes"] = scheme_table(topics["schemes"])
        datasets["scheme_influence"] = distribution(topics["schemes"], "purchase_influence")
        datasets["scheme_accuracy"] = distribution(topics["schemes"], "accuracy")
        metrics["communicated"] = count(
            "Schemes communicated",
            len(topics["schemes"])
            if topics["schemes"] or sum(r.get("scheme_assessable", 0) for r in conversations)
            else None,
        )
        metrics["missed"] = count("Missed eligible scheme records", len(topics["missed_schemes"]))
        datasets["missed_schemes"] = [
            {"name": rows[0]["item"].get("catalogue_scheme_id", "Unknown"), "count": len(rows)}
            for key, rows in group(
                topics["missed_schemes"], lambda r: r["item"].get("catalogue_scheme_id")
            ).items()
        ]
        datasets["scheme_reps"] = [
            {
                "name": name,
                **{
                    k: m.value
                    for k, m in totals([], {"schemes": rows}).items()
                    if k in {"scheme_accuracy", "scheme_influence"}
                },
                "count": len(rows),
            }
            for name, rows in group(topics["schemes"], lambda r: r["salesperson"]).items()
        ]
    if section == "retailers":
        panels, retailer_metrics = retailer_panels(filters, conversations, topics)
        datasets.update(panels)
        metrics.update(retailer_metrics)
        _old, prior_metrics = retailer_panels(filters.previous(), previous_conversations, previous)
        for key, metric in retailer_metrics.items():
            old = prior_metrics[key]
            enough = (
                (metric.denominator or 0) >= policy()["minimum_sample"]
                and (old.denominator or 0) >= policy()["minimum_sample"]
                if key == "commitment"
                else sum(r["n"] for r in conversations) >= policy()["minimum_sample"]
                and sum(r["n"] for r in previous_conversations) >= policy()["minimum_sample"]
            )
            metric.previous = old.value
            metric.delta = (
                round(metric.value - old.value, 2)
                if enough and metric.value is not None and old.value is not None
                else None
            )
        datasets["retailers"] = performance_table(conversations, topics, "store_key")
        metrics["stores"] = count("Store and address labels", len(datasets["retailers"]))
        metrics["concerns"] = count("Retailer insight records", len(topics["retailer_insights"]))
        metrics["switching"] = count(
            "Switching condition records",
            sum(r["item"].get("category") == "switching_condition" for r in topics["retailer_insights"]),
        )
        datasets["concern_trend"] = [
            dict(row, date=str(day))
            for day, rows in group(topics["retailer_insights"], lambda r: r["day"]).items()
            for row in retailer_categories(rows, [r for r in conversations if r["day"] == day])
        ]
        datasets["purchase_drivers"] = distribution(topics["products"], "purchase_driver")
    if section == "competitors":
        datasets["preference_reasons"] = reasons(topics["competitors"], "preference_reasons")
        datasets["objection_outcomes"] = distribution(topics["competitive_objections"], "resolution")
        metrics["brands"] = count("Identified competitor labels", len(datasets["competitors"]))
        metrics["mentions"] = count(
            "Conversations mentioning competitors",
            len(
                {
                    r["session_id"]
                    for r in topics["competitors"]
                    if r["item"].get("identification_status") == "identified"
                }
            ),
        )
        own = {(r["session_id"], r["item"]["product_id"]): r for r in topics["products"]}
        threat = defaultdict(set)
        for r in topics["competitors"]:
            p = own.get((r["session_id"], r["item"].get("own_product_id")))
            if p and r["item"].get("identification_status") == "identified":
                threat[(p["item"]["product_name"], r["item"].get("competitor_name") or "Unknown")].add(
                    r["session_id"]
                )
        datasets["threat_matrix"] = [
            {"product": p, "competitor": c, "count": len(ids)} for (p, c), ids in threat.items()
        ]
        # Reuse the existing conservative report price-comparability rules.
        from backend.app.services.business_report import comparable_prices

        prices = []
        products_by_session = group(topics["products"], lambda r: r["session_id"])
        for sid, competitors in group(topics["competitors"], lambda r: r["session_id"]).items():
            prices.extend(
                {**p, "date": str(competitors[0]["day"]), "territory": competitors[0]["territory"]}
                for p in comparable_prices(
                    [r["item"] for r in products_by_session.get(sid, [])],
                    [r["item"] for r in competitors],
                    {},
                )
            )
        datasets["reported_prices"] = prices
        from backend.app.services.competitor_analytics import panels as competitor_panels

        competitor_datasets, competitor_metrics = competitor_panels(
            filters, conversations, topics, previous_conversations, previous
        )
        datasets.update(competitor_datasets)
        metrics.update(competitor_metrics)
    if section == "territories":
        datasets["territories"] = performance_table(conversations, topics, "territory")
        metrics["territories"] = count(
            "Known territory labels",
            len({r["territory"] for r in conversations if r["territory"] != "Unknown"}),
        )
        datasets["territory_products"] = [
            dict(p, territory=territory)
            for territory, rows in group(topics["products"], lambda r: r["territory"]).items()
            for p in product_table(rows)
        ]
        datasets["territory_competitors"] = [
            dict(c, territory=territory)
            for territory, rows in group(topics["competitors"], lambda r: r["territory"]).items()
            for c in competitor_table(rows, [r for r in conversations if r["territory"] == territory])
        ]
        datasets["territory_concerns"] = [
            dict(c, territory=territory)
            for territory, rows in group(topics["retailer_insights"], lambda r: r["territory"]).items()
            for c in retailer_categories(rows, [r for r in conversations if r["territory"] == territory])
        ]
        from backend.app.services.territory_analytics import panels as territory_panels

        territory_datasets, territory_metrics = territory_panels(
            conversations, topics, previous_conversations, previous
        )
        datasets.update(territory_datasets)
        metrics.update(territory_metrics)
    if section == "opportunities":
        observed = [r for r in topics["sales_opportunities"] if r["item"].get("finding_type") == "observed"]
        datasets["opportunity_outcomes"] = distribution(observed, "status")
        datasets["opportunity_types"] = distribution(topics["sales_opportunities"], "type")
        datasets["action_types"] = distribution(topics["action_items"], "type")
        for kind in ("upsell", "cross_sell"):
            known = [
                r
                for r in observed
                if r["item"].get("type") == kind
                and r["item"].get("status") in {"successful", "declined", "deferred"}
            ]
            metrics[kind] = rate(
                label(kind) + " success", sum(r["item"]["status"] == "successful" for r in known), len(known)
            )
        metrics["recommendations"] = count(
            "Recommended opportunities",
            sum(r["item"].get("finding_type") == "recommendation" for r in topics["sales_opportunities"]),
        )
        metrics["actions"] = count("Extracted actions", len(topics["action_items"]))
    alerts = (
        signals(topics, previous, metrics, old_metrics, conversations, previous_conversations)
        if section in {"overview", "competitors", "salespersons"}
        else []
    )
    n = sum(r["n"] for r in conversations)
    v2 = sum(r["n"] for r in conversations if r["v2"])
    notes = [
        "Conversation-derived intelligence; commitments are not verified transactions.",
        "Names are text labels; stores are grouped by exact name and address. Unknown territories remain visible.",
        "Rankings and signals require at least %s observations." % policy()["minimum_sample"],
    ]
    if len({r["rubric"] for r in conversations if r["scored"]}) > 1:
        notes.append(
            "Overall score is unavailable across incompatible rubric definitions. Select an assessment rubric in More filters; trend lines remain separate."
        )
    if filters.product:
        notes.append(
            "Performance scores describe conversations mentioning the selected product; related commercial records are filtered to that product."
        )
    return AnalyticsResponse(
        section=section,
        period={
            "start": str(filters.start),
            "end": str(filters.end),
            "previous_start": str(filters.previous().start),
            "previous_end": str(filters.previous().end),
        },
        metrics=metrics,
        datasets=datasets,
        signals=alerts,
        coverage={
            "conversations": n,
            "structured_v2": v2,
            "legacy": n - v2,
            "unknown_outcomes": n - sum(r["known"] for r in conversations),
            "using_earlier_success": sum(r["earlier_success"] for r in conversations),
            "product_assessable": sum(r["product_assessable"] for r in conversations),
        },
        notes=notes,
    )


def report(db, filters, section):
    names = SECTION_TOPICS[section]
    current_conversations = repo.conversations(db, filters)
    topics = {name: repo.topic(db, filters, name) for name in names}
    old = filters.previous()
    previous_conversations = repo.conversations(db, old)
    previous = {name: repo.topic(db, old, name) for name in names}
    response = build(section, filters, current_conversations, topics, previous_conversations, previous)
    if section == "overview":
        response.datasets["schedule"] = [repo.schedule(db, filters)]
        response.notes.append(
            "Schedule counts cover all scheduled rows in these dates. Commercial filters do not apply; there is no reliable schedule-to-recording link."
        )
        response.datasets["activity"] = [
            {"recording_hours": round(sum(r["seconds"] for r in current_conversations) / 3600, 2)}
        ]
    return response

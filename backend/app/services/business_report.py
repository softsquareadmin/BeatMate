"""Deterministic V4 report data, shared by persistence, API, UI and exports."""

from collections import Counter
from decimal import Decimal

from backend.app.ai.validation.business import normalized, pack_key
from backend.app.ai.validation.results import overall_score
from backend.app.services.report_highlights import enrich_report_sections

LABELS = {
    "verbal_order_commitment": "Order agreed",
    "partial_commitment": "Partial commitment",
    "no_order_discussed": "No order discussed",
    "discussed_only": "Discussed only",
    "scheme_driven_conversion": "Scheme-driven conversion",
    "scheme_driven_upsell": "Scheme-driven upsell",
    "no_influence_established": "No influence established",
    "not_assessable": "Not assessable",
    "not_applicable": "Not applicable",
    "retailer_reported": "Retailer-reported",
    "salesperson_reported": "Salesperson-reported",
    "regular_demand": "Regular demand",
}


def label(value):
    return LABELS.get(value, (value or "unknown").replace("_", " ").capitalize())


def scheme_communication_review(schemes, knowledge, assessment):
    review = []
    for configured in knowledge.get("schemes", []):
        matched = [s for s in schemes if s.get("catalogue_scheme_id") == configured["id"]]
        status = (
            "Explained" if matched
            else "Not explained" if assessment in {"assessed", "discussed", "not_discussed"}
            else "Not applicable" if assessment == "not_applicable"
            else "Not assessable"
        )
        accuracies = {s.get("accuracy", "not_assessable") for s in matched}
        accuracy = (
            "not_assessable" if not (configured.get("terms") or "").strip()
            else "mismatch" if "mismatch" in accuracies
            else "matched" if accuracies == {"matched"}
            else "not_assessable"
        )
        review.append({
            "catalogue_scheme_id": configured["id"],
            "scheme_name": configured.get("name", "Unnamed scheme"),
            "product_label": configured.get("product") or "Not specified",
            "configured_terms": configured.get("terms") or "Not specified",
            "communicated_terms": "\n".join(s["communicated_terms"] for s in matched) or None,
            "communication_status": status,
            "accuracy": accuracy,
        })
    return review


def competitive_market_rows(products, competitors, objections, prices):
    own_products = {p["product_id"]: p for p in products}
    by_competitor = {c["competitor_id"]: c for c in competitors}
    groups = {}

    def group(product_id, fallback):
        key = product_id if product_id in own_products else "unlinked:" + fallback
        if key not in groups:
            groups[key] = {
                "row_id": key, "product_id": product_id,
                "product_label": own_products[product_id]["product_label"]
                if product_id in own_products else "Product not linked",
                "competitor_records": [], "competitive_objections": [],
                "comparable_prices": [p for p in prices if product_id and p["product_id"] == product_id],
            }
        return groups[key]

    def add_competitor(row, competitor):
        if competitor and competitor not in row["competitor_records"]:
            row["competitor_records"].append(competitor)

    for competitor in competitors:
        related = {o["product_id"] for o in objections
                   if o["competitor_id"] == competitor["competitor_id"] and o["product_id"] in own_products}
        if competitor["own_product_id"] in own_products:
            related.add(competitor["own_product_id"])
        for product_id in sorted(related) if related else [None]:
            add_competitor(group(product_id, competitor["competitor_id"]), competitor)
    for objection in objections:
        competitor = by_competitor.get(objection["competitor_id"])
        product_id = objection["product_id"] or (competitor or {}).get("own_product_id")
        row = group(product_id, objection["competitor_id"] or objection["objection_id"])
        row["competitive_objections"].append(objection)
        add_competitor(row, competitor)
    for row in groups.values():
        names = [
            (c["competitor_name"] or "Unidentified competitor")
            + (" (uncertain)" if c["identification_status"] == "uncertain" else "")
            for c in row["competitor_records"]
        ]
        row["competitor_names"] = ", ".join(dict.fromkeys(names)) or "Not identified"
        row["objection_labels"] = ", ".join(dict.fromkeys(
            o.get("objection_label") or "View objection" for o in row["competitive_objections"]
        )) or "No objection recorded"
        resolutions = {o["resolution"] for o in row["competitive_objections"]}
        row["resolution"] = (
            "not_applicable" if not resolutions else "unresolved" if "unresolved" in resolutions
            else "partially_resolved" if "partially_resolved" in resolutions
            else "resolved" if resolutions == {"resolved"} else "unknown"
        )
        row["resolution_label"] = label(row["resolution"])
    return list(groups.values())


def product_label(product):
    return (
        " ".join(str(v) for v in (product.get("product_name"), product.get("pack_size")) if v)
        or "Unknown product"
    )


def business_metrics(result, config):
    known_products = result.coverage.products in {"assessed", "discussed", "not_discussed"}
    known_schemes = result.coverage.schemes in {"assessed", "discussed", "not_discussed"}
    assessed = [e for e in result.evaluations if e.applicability == "applicable" and e.score is not None]
    weights = {c.id: c.weight for c in config.criteria}
    outcomes = Counter(p.outcome for p in result.products)
    eligible = [
        s
        for s in result.schemes
        if s.eligibility_status == "eligible" and s.accuracy in {"matched", "mismatch"}
    ]
    matched = sum(s.accuracy == "matched" for s in eligible)
    return {
        "visit_outcome": result.visit_summary.outcome,
        "products_discussed": len(result.products) if known_products else None,
        "products_accepted": outcomes["accepted"] if known_products else None,
        "product_outcome_distribution": {
            key: outcomes[key] for key in ("accepted", "rejected", "deferred", "discussed_only", "unknown")
        }
        if known_products
        else None,
        "overall_score": overall_score(result.evaluations, config.criteria),
        "assessed_criteria": len(assessed),
        "total_criteria": len(result.evaluations),
        "assessed_weight": float(sum(Decimal(str(weights[e.criterion_id])) for e in assessed)),
        "not_applicable": sum(e.applicability == "not_applicable" for e in result.evaluations),
        "not_assessable": sum(e.applicability == "not_assessable" for e in result.evaluations),
        "schemes_communicated": len(result.schemes) if known_schemes else None,
        "schemes_influenced_purchase": sum(
            s.purchase_influence in {"scheme_driven_conversion", "scheme_driven_upsell"}
            for s in result.schemes
        )
        if known_schemes
        else None,
        "compliance_matched": matched if known_schemes else None,
        "compliance_mismatch": len(eligible) - matched if known_schemes else None,
        "compliance_not_assessable": len(result.schemes) - len(eligible) if known_schemes else None,
        "compliance_percentage": round(100 * matched / len(eligible), 2) if eligible else None,
        "missed_scheme_status": "missed"
        if result.missed_schemes
        else "none_missed"
        if result.coverage.missed_schemes in {"assessed", "discussed"}
        else "not_assessable",
    }


def comparable_prices(products, competitors, knowledge):
    by_product = {p["product_id"]: p for p in products}
    catalogue = {str(p["id"]): p for p in knowledge.get("products", []) if p.get("id")}
    comparisons = []
    for competitor in competitors:
        own = by_product.get(competitor["own_product_id"])
        if not own or competitor["identification_status"] != "identified":
            continue
        own_price, other_price = own["commercial_details"], competitor["commercial_details"]
        aliases = catalogue.get(own["catalogue_product_id"], {}).get("aliases", [])
        if normalized(competitor["product_name"]) not in {
            normalized(v) for v in [own["product_name"], *aliases]
        }:
            continue
        if not pack_key(own["pack_size"]) or pack_key(own["pack_size"]) != pack_key(competitor["pack_size"]):
            continue
        if any(p["reported_price"] is None for p in (own_price, other_price)):
            continue
        if any(
            not own_price[k] or not other_price[k] or normalized(own_price[k]) != normalized(other_price[k])
            for k in ("currency", "pricing_unit", "price_type")
        ):
            continue
        if own_price["price_type"] in {"unknown", "other"} or any(
            normalized(own_price[k]) in {"unknown", "unspecified"} for k in ("currency", "pricing_unit")
        ):
            continue
        if normalized(own_price["pricing_unit"]) in {
            "box",
            "boxes",
            "carton",
            "cartons",
            "case",
            "cases",
            "bag",
            "bags",
        }:
            # A shared container name does not establish equal contents.
            continue
        difference = Decimal(str(own_price["reported_price"])) - Decimal(str(other_price["reported_price"]))
        comparisons.append(
            {
                "product_id": own["product_id"],
                "competitor_id": competitor["competitor_id"],
                "product": product_label(own),
                "competitor": competitor["competitor_name"] or "Unknown",
                "own_price": own_price["reported_price"],
                "competitor_price": other_price["reported_price"],
                "difference": float(difference.quantize(Decimal("0.01"))),
                "currency": own_price["currency"],
                "pricing_unit": own_price["pricing_unit"],
                "price_type": own_price["price_type"],
                "information_source": competitor["information_source"],
            }
        )
    return comparisons


def build_business_report(config, result, knowledge, policy):
    data = result.model_dump(mode="json")
    metrics = business_metrics(result, config)
    products = data["products"]
    by_product = {p["product_id"]: p for p in products}
    by_competitor = {c["competitor_id"]: c for c in data["competitors"]}

    def names(ids):
        return (
            ", ".join(product_label(by_product[pid]) for pid in ids if pid in by_product) or "Not specified"
        )

    matrix = [
        {
            **p,
            "product_label": product_label(p),
            "outcome_label": label(p["outcome"]),
            "driver_label": label(p["purchase_driver"]),
        }
        for p in products
    ]
    opportunities = [
        {
            **o,
            "product_label": names(o["product_ids"]),
            "type_label": label(o["type"]),
            "status_label": label(o["status"]),
        }
        for o in data["sales_opportunities"]
    ]
    barriers = [
        {
            "product_id": p["product_id"],
            "product_label": product_label(p),
            "outcome": p["outcome"],
            "description": barrier,
        }
        for p in products
        for barrier in p["purchase_barriers"]
    ]
    schemes = [
        {
            **s,
            "product_label": names(s["product_ids"]),
            "accuracy_label": label(s["accuracy"]),
            "influence_label": label(s["purchase_influence"]),
        }
        for s in data["schemes"]
    ]
    competitors = [
        {
            **c,
            "product_label": " ".join(v for v in (c["product_name"], c["pack_size"]) if v) or "Unknown",
            "own_product_label": names([c["own_product_id"]]),
            "identification_label": label(c["identification_status"]),
            "price_type_label": label(c["commercial_details"]["price_type"]),
            "information_source_label": label(c["information_source"]),
        }
        for c in data["competitors"]
    ]
    objections = [
        {
            **o,
            "product_label": names([o["product_id"]]),
            "competitor_name": by_competitor.get(o["competitor_id"], {}).get("competitor_name") or "Unknown",
            "resolution_label": label(o["resolution"]),
        }
        for o in data["competitive_objections"]
    ]
    prices = comparable_prices(products, data["competitors"], knowledge)
    criteria = {c.id: c for c in config.criteria}
    evaluations = [
        {
            **e,
            "name": criteria[e["criterion_id"]].name,
            "weight": criteria[e["criterion_id"]].weight,
            "applicability_label": "Assessed"
            if e["applicability"] == "applicable"
            else label(e["applicability"]),
        }
        for e in data["evaluations"]
    ]
    assessed = sorted((e for e in evaluations if e["score"] is not None), key=lambda e: e["score"])
    actions = [
        {**a, "product_label": names(a["related_product_ids"]), "type_label": label(a["type"])}
        for a in data["action_items"]
    ]
    insights = data["retailer_insights"]
    titles = {
        "overview": "Overview",
        "products": "Products & Orders",
        "schemes": "Schemes & Offers",
        "retailer": "Retailer Insights",
        "competition": "Competitor & market intelligence",
        "performance": "Performance",
    }
    presentation = {
        "schema_version": "2.0",
        "presentation_version": policy.get("presentation_version", 1),
        "analysis_policy_version": policy["version"],
        "legacy": False,
        "tabs": [
            {"id": m["id"], "title": titles[m["id"]]}
            for m in policy["modules"]
            if m["include_in_report"] and m["id"] != "actions"
        ],
        "metrics": metrics,
        "overview": {
            "summary": data["visit_summary"]["summary"],
            "outcome_label": label(metrics["visit_outcome"]),
            "key_wins": data["visit_summary"]["key_wins"],
            "concerns": data["visit_summary"]["concerns"],
            "distribution": metrics["product_outcome_distribution"],
            "follow_up_priorities": actions[:3],
            "coaching_focus": assessed[:3],
        },
        "products_and_orders": {
            "product_matrix": matrix,
            "sales_opportunities": [o for o in opportunities if o["finding_type"] == "observed"],
            "next_opportunities": [o for o in opportunities if o["finding_type"] == "recommendation"],
            "purchase_barriers": barriers,
            "assessment": data["coverage"]["products"],
        },
        "schemes": {
            "summary_metrics": metrics,
            "schemes_discussed": schemes,
            "communication_review": scheme_communication_review(schemes, knowledge, data["coverage"]["schemes"]),
            "missed_schemes": [
                {**s, "product_label": names(s["product_ids"])} for s in data["missed_schemes"]
            ],
            "assessment": data["coverage"]["missed_schemes"],
            "scope_note": knowledge.get("scheme_scope_note", ""),
        },
        "retailer": {
            "purchase_drivers": [
                i
                for i in insights
                if i["category"]
                in {
                    "profitability",
                    "price_sensitivity",
                    "promotional_influence",
                    "customer_demand",
                    "brand_preference",
                }
            ],
            "buying_behaviour": matrix,
            "concerns": [
                i for i in insights if i["category"] in {"inventory", "supply", "credit_payment", "other"}
            ],
            "switching_conditions": [i for i in insights if i["category"] == "switching_condition"],
        },
        "competitors": {
            "competitor_records": competitors,
            "comparable_prices": prices,
            "competitive_objections": objections,
            "market_rows": competitive_market_rows(matrix, competitors, objections, prices),
        },
        "performance": {
            "overall_score": metrics["overall_score"],
            "coverage": metrics,
            "evaluations": evaluations,
            "strengths": data["coaching"]["strengths"],
            "improvements": data["coaching"]["improvements"],
            "suggested_responses": [
                c["suggested_response"] for c in data["coaching"]["improvements"] if c["suggested_response"]
            ],
        },
        # Retained in JSON/API for diagnostics; not a standalone report section.
        "coverage": data["coverage"],
        "limitations": data["limitations"],
    }
    return enrich_report_sections(presentation, data)

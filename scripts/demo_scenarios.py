"""Optional scenario authoring utility. Analytics does not import or run this generator."""

import hashlib
import json
import random
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from backend.app.ai.validation.business import validate_business
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.evidence import EvidencePackage
from backend.app.schemas.knowledge import Company, Product, Scheme
from backend.app.services.business_report import business_metrics
from backend.app.services.defaults import default_configuration
from scripts.demo_product_opportunities import VERSION, balance
from scripts.demo_scheme_stories import author

DEMO_END = date(2026, 12, 10)
DEMO_VERSION = VERSION
SOURCE = Path(__file__).resolve().parents[1] / "reference/demo/naga_foods.json"
DISCLAIMER = "Synthetic demo data, not recorded conversations or verified commercial transactions."
TERRITORY_WEIGHT = {"Chennai": 1.2, "Coimbatore": 1.15, "Madurai": 1, "Trichy": .95, "Salem": .8}
CHANNEL_WEIGHT = {"Grocery": 1, "Supermarket": 1.25, "Mini Mart": .8, "Wholesale": 1.4}
SKILL = {
    "Suresh Kumar": 7.5, "Praveen Raj": 8.7, "Karthik Subramanian": 8.3, "Arun Prakash": 6.5,
    "Senthil Kumar": 5.8, "Dinesh Kumar": 7.6, "Manikandan Ravi": 6, "Vignesh Ramesh": 6.4,
}
# Per-criterion strengths and gaps: needs, product, scheme, value, objection, upsell, listening, close.
SKILL_OFFSETS = {
    "Suresh Kumar": [0, .4, -.6, -.2, -.8, -.4, .8, -.2],
    "Praveen Raj": [.4, .1, -.1, .2, 0, .1, .5, .3],
    "Karthik Subramanian": [.2, .7, .3, .3, .1, 0, .4, .1],
    "Arun Prakash": [-.3, .2, -1.6, -.4, -1, -.2, .6, -.8],
    "Senthil Kumar": [-.5, .4, -.6, -1.2, -1.8, -.7, .3, -1],
    "Dinesh Kumar": [.2, .2, -.2, 0, -.5, -.3, .8, .6],
    "Manikandan Ravi": [.1, .5, -.4, -.3, -1.3, -.2, .7, -1],
    "Vignesh Ramesh": [-1, .1, -.6, -.5, -1.1, -.7, .6, -.6],
}
COACHING = [
    "Ask about current stock and recent customer demand before proposing quantities.",
    "Explain pack sizes and product uses without substituting catalogue names.",
    "State approved purchase thresholds, gift sizes and any unresolved ambiguity.",
    "Compare equivalent packs and retailer purchase prices before discussing margin.",
    "Acknowledge the objection and confirm whether the proposed response addresses it.",
    "Suggest one relevant addition after confirming the retailer's existing requirement.",
    "Summarize the retailer's concern and ask one focused follow-up question.",
    "Restate the agreed product, pack and quantity before closing.",
]
# Baseline acceptance propensities, deliberately different from discussion frequency.
DEMAND = [.79, .84, .55, .55, .44, .4, .2, .34, .13, .65, .42, .58, .38, .35, .22, .62]
DISCUSSION = [1.6, 2, 1.1, 1.6, 1, .7, 1.5, .9, 1.3, 1, 1.5, 1, .6, .7, .4, .7]
COMPETES = {
    "Maida": ["Elite"], "Rava": ["Anil"], "Vermicelli": ["Anil", "Bambino", "MTR"],
    "Wheat Flour": ["Aachi", "Elite"], "Chickpea Flour": ["Aachi"],
    "Gulab Jamun Mix": ["MTR", "Aachi"], "Kolo Chips": ["Britannia"],
    "Pasta": ["Bambino"], "Rusk": ["Elite", "Britannia"], "Upma Semiya": ["MTR"],
    "Rice Flour": ["Anil", "Aachi"], "Roasted Rava": ["Anil"],
}
STORIES = [
    "Chennai: Praveen leads needs-based selling; Upma Semiya acceptance improves after November demonstrations.",
    "Coimbatore: Karthik sustains staple acceptance; Arun needs more accurate scheme explanations.",
    "Madurai: Aachi price comparisons constrain flour orders; Dinesh is stronger at follow-up than Senthil.",
    "Trichy: Manikandan improves objection handling and order confirmation after mid-November coaching.",
    "Salem: inventory accumulation reduces acceptance over time; Elite/Britannia rusk preferences recur.",
    "Rava/Maida are reliable staples; Ragi Flour and Kolo Chips attract discussion but convert poorly.",
    "Gulab Jamun Mix has a November campaign lift; Multigrain Atta performs better in supermarkets.",
    "Pasta's 200g/quarter-kilo gift ambiguity stays unassessable; sacks, sets and strips are not converted.",
]


def identifier(value):
    return str(uuid5(NAMESPACE_URL, "beatmate:synthetic:naga:" + value))


def commercial(price=None, unit=None):
    return {"reported_price": price, "price_type": "retailer_purchase_price" if price else None,
            "currency": "INR" if price else None, "pricing_unit": unit if price else None}


def acceptance(index, territory, channel, rep, progress):
    value = DEMAND[index] + (SKILL[rep] - 7) * .035
    coached_progress = max(0, min(1, (progress - .7) / .3))
    value += {"Chennai": .05, "Coimbatore": .1, "Madurai": -.12,
              "Trichy": -.1 + .45 * coached_progress, "Salem": .1 - .36 * progress}[territory]
    if index == 10 and territory == "Chennai":
        value += -.15 + .5 * progress
    if index == 5:
        value += .25 if .55 < progress < .88 else -.07
    if index == 14:
        value += .3 if channel == "Supermarket" else -.12
    if territory == "Salem" and index in {8, 9, 10}:
        value -= .13
    if territory == "Madurai" and index in {3, 4}:
        value -= .12
    return max(.04, min(.94, value))


def barrier(territory, product, channel, rng):
    if territory == "Salem" or product in {"Ragi Flour", "Multigrain Atta"}:
        return "inventory", "Existing stock is moving slowly; check inventory before replenishment."
    if territory == "Madurai":
        return "price_sensitivity", "A lower competitor price limits the planned purchase."
    if product == "Kolo Chips" or channel == "Wholesale":
        return "profitability", "Retailer wants a better margin before increasing stock."
    return rng.choice([
        ("customer_demand", "Customer demand is insufficient for a larger order."),
        ("brand_preference", "Customers prefer an established competing brand."),
        ("brand_preference", "Retailer prefers established brands because customers recognize and trust them."),
    ])


def make_visit(number, store, rep, day, progress, products, schemes, config):
    rng = random.Random(41000 + number)
    territory, channel = store["territory"], store["type"]
    # Weighted sampling without replacement; exact product identity is never an alias match.
    priority = sorted(range(len(products)), key=lambda i: -rng.random() ** (1 / DISCUSSION[i]))
    selected = priority[:rng.randint(6, 10)]
    own, insights, competitors, objections, actions, dialogue = [], [], [], [], [], []
    incomplete = number % 43 == 0
    visit_constraint = number % 9 == 0  # Some visits defer everything despite many product discussions.
    for local, index in enumerate(selected, 1):
        product = products[index]
        pid = f"P{local}"
        pack = rng.choices(product["packs"], weights=[4] + [1] * (len(product["packs"]) - 1))[0]
        probability = acceptance(index, territory, channel, rep, progress)
        roll = rng.random()
        outcome = "accepted" if roll < probability else rng.choices(
            ["rejected", "deferred", "discussed_only", "unknown"], [5, 3, 2, .4]
        )[0]
        if incomplete:
            outcome = "unknown"
        elif visit_constraint:
            outcome = "deferred"
        category, obstacle = barrier(territory, product["name"], channel, rng)
        if outcome == "accepted":
            reason, driver = "Retailer agreed to replenish for regular customer demand.", "regular_demand"
            order = f"{rng.choice([6, 12, 18, 24])} packs verbally agreed; placement and delivery not confirmed."
        elif outcome in {"rejected", "deferred"}:
            reason, driver, order = obstacle, "unknown", None
        else:
            reason, driver, order = "No clear buying decision was established.", "unknown", None
        # Prices are illustrative and only attached to truly comparable packs.
        per_kg = [60, 64, 100, 68, 110, 350, 0, 160, 90, 180, 110, 70, 84, 150, 105, 75][index]
        mass = float(pack[:-2]) if pack.endswith("kg") else float(pack[:-1]) / 1000 if pack.endswith("g") else None
        price = round(per_kg * mass * (1 + .12 * rng.random()), 2) if mass else None
        own.append({"product_id": pid, "catalogue_product_id": product["id"],
                    "product_name": product["name"], "brand": product["brand"], "pack_size": pack,
                    "outcome": outcome, "order_status": "verbal_commitment" if outcome == "accepted"
                    else "unknown" if outcome == "unknown" else "not_committed",
                    "purchase_driver": driver, "reason": reason, "order_details": order,
                    "purchase_barriers": [obstacle] if outcome in {"rejected", "deferred"} else [],
                    "commercial_details": commercial(price, "pack")})
        dialogue.extend([
            ("sales", f"Shall we review {product['brand']} {product['name']} {pack} for your store?"),
            ("retailer", order or ("Let me check stock first. " + reason if outcome == "deferred" else reason)),
        ])
        if price:
            dialogue.append(("sales", f"The illustrative purchase quote is INR {price:g} per pack."))
        if outcome in {"rejected", "deferred"} and len(insights) < 4:
            insights.append({"insight_id": f"RI{len(insights)+1}", "category": category,
                             "title": category.replace("_", " ").capitalize() + " affects the purchase",
                             "description": obstacle, "related_product_ids": [pid],
                             "finding_type": "retailer_statement"})
        if not incomplete and product["name"] in COMPETES and rng.random() < (
            .7 if territory in {"Salem", "Madurai"} else .3
        ):
            brand = rng.choice(COMPETES[product["name"]])
            # Brand mappings are illustrative; do not invent an exact rival SKU when none was supplied.
            exact = next((name for name in SOURCE_DATA["competitors"] if name["name"] == brand), None)
            rival = next((name for name in exact["products"] if name == f"{product['name']} {pack}"), None)
            comparable = rival is not None and price is not None
            competitor_price = round(price * (.87 if territory == "Madurai" else .96), 2) if comparable else None
            if any(c["competitor_name"] == brand and c["product_name"] == (product["name"] if rival else None)
                   and c["pack_size"] == (pack if rival else None) for c in competitors):
                continue
            cid = f"C{len(competitors)+1}"
            competitors.append({"competitor_id": cid, "competitor_name": brand,
                                "identification_status": "identified", "product_name": product["name"] if rival else None,
                                "pack_size": pack if rival else None, "own_product_id": pid,
                                "commercial_details": {**commercial(competitor_price, "pack"),
                                "reported_margin": None, "promotions": None},
                                "preference_reasons": ["Lower reported purchase price" if comparable else "Existing brand preference"],
                                "information_source": "retailer_reported"})
            resolved = rng.random() < (.8 if rep == "Praveen Raj" else .2 + .65 * progress
                                       if territory == "Trichy" else .3)
            objections.append({"objection_id": f"CO{len(objections)+1}", "competitor_id": cid, "product_id": pid,
                               "objection": f"Retailer cites {brand} pricing or existing brand preference.",
                               "salesperson_response": "Compared matching pack terms and proposed a small trial.",
                               "resolution": "resolved" if resolved else "unresolved",
                               "recommended_response": None if resolved else "Compare equivalent packs and ask about a small trial."})
            dialogue.extend([("retailer", f"We already stock {brand}; compare its price and customer demand."),
                             ("sales", "Let us compare the same pack and purchase terms before deciding."),
                             ("retailer", "That addresses my concern." if resolved else "I still prefer the existing brand for now.")])
            if comparable:
                dialogue.append(("retailer", f"The illustrative {brand} purchase price for the same pack is INR {competitor_price:g}."))
    # A few wholesale proposals explicitly contain both Rava variants. Sacks have no assumed piece count.
    rava = next((p for p in own if p["product_name"] == "Rava" and p["outcome"] == "accepted"), None)
    if channel == "Wholesale" and rava and rava["pack_size"] in {"500g", "1kg"} and number % 2 == 0:
        other_pack = "1kg" if rava["pack_size"] == "500g" else "500g"
        rava["order_details"] = "One sack verbally proposed; pieces per sack unspecified."
        own.append({**rava, "product_id": f"P{len(own)+1}", "pack_size": other_pack,
                    "commercial_details": commercial()})
        dialogue.append(("retailer", "Please propose one sack each of Rava 500g and Rava 1kg. Pieces per sack are unspecified."))
    explained, missed = [], []
    if not incomplete:
        add_schemes(own, explained, missed, dialogue, schemes, channel, rep, number, rng)
    accepted = [p for p in own if p["outcome"] == "accepted"]
    if incomplete:
        outcome = "unknown"
    elif accepted:
        outcome = "verbal_order_commitment" if len(accepted) / len(own) >= .7 else "partial_commitment"
    elif any(p["outcome"] == "deferred" for p in own):
        outcome = "deferred"
    elif any(p["outcome"] == "rejected" for p in own):
        outcome = "rejected"
    else:
        outcome = "no_order_discussed"
    if competitors and number % 3 == 0:
        insights.append({"insight_id": f"RI{len(insights)+1}", "category": "promotional_influence",
                         "title": "Retailer requests offers and promotions",
                         "description": "Retailer asks about discounts, free stock or bundle offers before deciding on a trial; no promotional purchase influence is established.",
                         "related_product_ids": [competitors[0]["own_product_id"]], "finding_type": "retailer_statement"})
        dialogue.append(("retailer", "What discounts, free stock or bundle offers are available for a small trial? I have not decided yet."))
    opportunities = []
    promoted = {pid for s in explained + missed for pid in s["product_ids"]}
    upsell = next((p for p in accepted if p["product_id"] not in promoted), None)
    if upsell and number % 3 == 0:
        opportunities.append({"opportunity_id": "OP1", "product_ids": [upsell["product_id"]],
                              "type": "upsell", "status": "successful", "finding_type": "observed",
                              "description": "Retailer increased the initially discussed pack quantity after reviewing demand."})
        initial = int(upsell["order_details"].split()[0])
        quantity = initial + 6
        dialogue.append(("retailer", f"For {upsell['product_name']}, revise the initial {initial}-pack proposal to {quantity} packs."))
        upsell["order_details"] = f"{quantity} packs verbally agreed after increasing the initial {initial}-pack proposal."
    declined = next((p for p in own if p["outcome"] in {"deferred", "rejected"}), None)
    if declined:
        opportunities.append({"opportunity_id": "OP2", "product_ids": [declined["product_id"]],
                              "type": "missed_cross_sell", "status": "recommended", "finding_type": "recommendation",
                              "description": "Review remaining stock and customer demand before suggesting a small cross-sell trial."})
        promised = number % 2 == 0
        actions.append({"action_id": "A1", "type": "commitment" if promised else "recommended_follow_up",
                        "title": "Check stock before the next proposal", "description": declined["reason"],
                        "owner": rep if promised else None,
                        "due_date": str(day + timedelta(days=3)) if promised else None,
                        "related_product_ids": [declined["product_id"]]})
        if promised:
            dialogue.append(("sales", "I will check stock and follow up in three days."))
    coached_progress = max(0, min(1, (day - date(2026, 11, 15)).days / 25))
    score_base = SKILL[rep] + (2.4 * coached_progress if territory == "Trichy" else 0)
    evaluations = []
    for i, criterion in enumerate(config.criteria):
        applicable = not incomplete and (i != 2 or bool(explained))
        offset = SKILL_OFFSETS[rep][i]
        if territory == "Trichy" and i in {4, 7}:
            offset += coached_progress
        score = round(max(2, min(9.6, score_base + offset + rng.uniform(-.8, .7))), 1)
        evaluations.append({"criterion_id": criterion.id,
                            "applicability": "applicable" if applicable else "not_assessable" if incomplete else "not_applicable",
                            "score": score if applicable else None,
                            "justification": f"Synthetic scenario rating for {criterion.name.lower()}, based on scripted exchanges."
                            if applicable else "No usable evidence for this criterion in this synthetic scenario."})
    coaching = {"strengths": [], "improvements": []}
    if not incomplete:
        for strongest, field in ((True, "strengths"), (False, "improvements")):
            rows = [e for e in evaluations if e["score"] is not None]
            selected_score = (max if strongest else min)(rows, key=lambda e: e["score"])
            criterion = next(c for c in config.criteria if c.id == selected_score["criterion_id"])
            coaching[field].append({"coaching_id": "CS1" if strongest else "CI1", "criterion_id": criterion.id,
                                    "title": criterion.name, "description": selected_score["justification"],
                                    "recommended_approach": None if strongest else COACHING[config.criteria.index(criterion)],
                                    "suggested_response": None if strongest else "Which pack and quantity would you like me to confirm?"})
    coverage = {key: "assessed" for key in ["visit_summary", "products", "sales_opportunities", "schemes",
                "missed_schemes", "retailer_insights", "competitors", "competitive_objections", "coaching", "action_items"]}
    if incomplete:
        coverage = dict.fromkeys(coverage, "not_assessable")
    result = {"schema_version": "2.0", "visit_summary": {"outcome": outcome,
              "summary": f"DEMO: {rep} visited {store['name']} in {territory}; {len(accepted)} of {len(own)} products received verbal commitments. No order placement or fulfilment is verified.",
              "key_wins": [f"{p['product_name']} {p['pack_size']} verbally agreed." for p in accepted[:3]],
              "concerns": list(dict.fromkeys(p["reason"] for p in own if p["purchase_barriers"]))[:3]},
              "products": own, "schemes": explained, "missed_schemes": missed, "retailer_insights": insights,
              "competitors": competitors, "competitive_objections": objections, "sales_opportunities": opportunities,
              "action_items": actions, "coaching": coaching, "evaluations": evaluations,
              "limitations": [DISCLAIMER] + (["The buying decision was unclear in this scenario."] if incomplete else []),
              "coverage": coverage}
    knowledge = {"company": SOURCE_DATA["company"], "products": products, "schemes": schemes}
    validated = validate_business(BusinessAnalysisResponse.model_validate(result), config, knowledge)
    evidence = EvidencePackage.model_validate({
        "detected_languages": ["English"], "audio_quality_observations": ["Scripted demo; no audio recording exists."],
        "speakers": [{"speaker_id": key, "identified_role": role, "attribution_status": "identified",
                      "role_identification_basis": "Explicit role in the synthetic script."}
                     for key, role in [("sales", "Sales Representative"), ("retailer", "Retailer / Shopkeeper")]],
        "segments": [{"segment_id": f"s{i}", "speaker_id": speaker, "translated_text": speech,
                      "original_excerpt": None, "detected_language": "English", "uncertainty_notes": ""}
                     for i, (speaker, speech) in enumerate(dialogue, 1)],
        "observations": [], "complete": True, "limitations": [DISCLAIMER],
    })
    return {"session_id": identifier(f"visit:{number}"), "run_id": identifier(f"run:{number}"),
            "name": f"DEMO: {store['name']} - {day}", "salesperson": rep, "territory": territory,
            "store": store["name"], "address": f"{store['locality']}, {territory}", "store_type": channel,
            "day": str(day), "recording_date": f"{day}T{9+number%9:02d}:{number%60:02d}:00+05:30",
            "duration_seconds": 0, "language": "English", "source": "synthetic_demo",
            "analysis": validated.model_dump(mode="json"), "evidence": evidence.model_dump(mode="json"),
            "metrics": business_metrics(validated, config)}


def add_schemes(products, explained, missed, dialogue, schemes, channel, rep, number, rng):
    for scheme in schemes:
        related = [p for p in products if p["product_name"] in scheme["product_names"]]
        if not related or rng.random() > .4:
            continue
        # Cross-product gifts must not cause a pitch to an unrelated gift product.
        qualifying_name = {"Free 500g Atta on Rava Order": "Rava",
                           "Ragi Flour 10kg Free 200g Rava Offer": "Ragi Flour"}.get(scheme["name"])
        if qualifying_name and not any(p["product_name"] == qualifying_name for p in related):
            continue
        gift = "Coin Gift" in scheme["name"]
        accepted = next((p for p in related if p["outcome"] == "accepted"
                         and (not qualifying_name or p["product_name"] == qualifying_name)), None)
        qualifying = channel == "Wholesale" and accepted is not None
        if scheme["name"] == "Free 500g Atta on Rava Order":
            qualifying = qualifying and {p["pack_size"] for p in related if p["product_name"] == "Rava"
                                         and p["outcome"] == "accepted"} >= {"500g", "1kg"}
        if scheme["name"] == "Gulab Jamun Mix 5+1 Set Offer":
            qualifying = qualifying and accepted["pack_size"] == "Set"
        eligibility = "unknown" if gift else "eligible" if qualifying else rng.choice(["ineligible", "unknown"])
        ambiguous = scheme["name"].startswith("Pasta")
        inaccurate = not ambiguous and rep in {"Arun Prakash", "Senthil Kumar"} and rng.random() < .35
        accuracy = "not_assessable" if ambiguous else "mismatch" if inaccurate else "matched"
        if qualifying:
            accepted["order_details"] = "Verbal qualifying proposal: " + scheme["eligibility"] + " No placement or fulfilment verified."
            dialogue.append(("retailer", "Revise the proposal to meet these conditions: " + scheme["eligibility"]))
        if qualifying and not ambiguous and not gift and number % 7 == 0:
            missed.append({"missed_scheme_id": f"MS{len(missed)+1}", "catalogue_scheme_id": scheme["id"],
                           "product_ids": [p["product_id"] for p in related], "eligibility_status": "eligible",
                           "reason": "Qualifying purchase conditions were discussed, but this approved offer was not explained."})
            continue
        terms = scheme["terms"]
        if inaccurate:
            terms = "Representative promised an extra free unit beyond the approved offer, without stating the qualifying minimum."
        influence = "rejected" if all(p["outcome"] == "rejected" for p in related) else "no_influence_established"
        if eligibility == "eligible" and accuracy == "matched" and accepted and rng.random() < .7:
            influence = "scheme_driven_conversion"
            accepted["purchase_driver"] = "scheme"
            accepted["reason"] = "Retailer explicitly said the approved offer influenced the commitment."
        if qualifying:
            dialogue.append(("retailer", "My proposed purchase meets these conditions: " + scheme["eligibility"]))
        dialogue.append(("sales", terms))
        response = "That offer makes me willing to confirm the discussed purchase." if influence.startswith("scheme_driven") else "I understand the offer; it does not change my current decision."
        dialogue.append(("retailer", response))
        explained.append({"scheme_id": f"SH{len(explained)+1}", "catalogue_scheme_id": scheme["id"],
                          "product_ids": [p["product_id"] for p in related], "scheme_name": scheme["name"],
                          "scheme_type": scheme["scheme_type"], "communicated_terms": terms,
                          "approved_terms": scheme["terms"], "promotional_benefit": None,
                          "accuracy": accuracy, "eligibility_status": eligibility,
                          "purchase_influence": influence, "retailer_response": response})


SOURCE_DATA = json.loads(SOURCE.read_text(encoding="utf-8"))


@lru_cache(maxsize=4)
def dataset(end=DEMO_END, count=300):
    config = default_configuration("Naga Foods - Synthetic Demo")
    company = Company.model_validate(SOURCE_DATA["company"]).model_dump(mode="json")
    products = [{**Product.model_validate(p).model_dump(mode="json"), "id": identifier("product:" + p["name"])}
                for p in SOURCE_DATA["products"]]
    schemes = [{**Scheme.model_validate({**{k: s[k] for k in ["name", "scheme_type", "terms", "eligibility"]},
               "product": ", ".join(s["products"]), "territory": "", "start_date": SOURCE_DATA["scheme_start"],
               "end_date": SOURCE_DATA["scheme_end"]}).model_dump(mode="json"),
               "id": identifier("scheme:" + s["name"]), "product_names": s["products"]}
               for s in SOURCE_DATA["schemes"]]
    stores = SOURCE_DATA["stores"]
    weights = [TERRITORY_WEIGHT[s["territory"]] * CHANNEL_WEIGHT[s["type"]] for s in stores]
    allocations = [int(count * w / sum(weights)) for w in weights]
    remainder = sorted(range(len(stores)), key=lambda i: count * weights[i] / sum(weights) - allocations[i], reverse=True)
    for i in remainder[:count-sum(allocations)]:
        allocations[i] += 1
    visits, number = [], 0
    start = end - timedelta(days=89)
    for store_index, (store, amount) in enumerate(zip(stores, allocations, strict=True)):
        reps = [r["name"] for r in SOURCE_DATA["representatives"] if r["territory"] == store["territory"]]
        for i in range(amount):
            progress = ((i + .5) / amount) ** (.85 if store["territory"] == "Chennai" else 1.1)
            day = start + timedelta(days=min(89, int(progress * 90)))
            if store_index == 0 and i == amount - 1:
                day, progress = end, 1
            active = [s for s in schemes if s["start_date"] <= str(day) <= s["end_date"]]
            rep = reps[store_index % len(reps)]
            visits.append(make_visit(number, store, rep, day, progress, products, active, config))
            number += 1
    visits.sort(key=lambda v: (v["recording_date"], v["session_id"]))
    config_data = config.model_dump(mode="json")
    return author(balance({"version": DEMO_VERSION, "disclaimer": DISCLAIMER, "start_date": str(start), "end_date": str(end),
            "configuration_id": identifier("configuration"), "configuration": config_data,
            "rubric": hashlib.md5(json.dumps(config_data["criteria"], sort_keys=True).encode()).hexdigest(),
            "company": company, "products": products, "schemes": schemes,
            "stores": stores, "representatives": SOURCE_DATA["representatives"],
            "competitors": SOURCE_DATA["competitors"], "stories": list(STORIES), "visits": visits}))

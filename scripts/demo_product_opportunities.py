"""Author balanced product stories in the saved synthetic demo, without a database."""

import argparse
import hashlib
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

from backend.app.ai.validation.business import validate_business
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.configuration import Configuration
from backend.app.schemas.evidence import EvidencePackage
from backend.app.services.business_report import business_metrics
from scripts.demo_snapshot import write_snapshot

VERSION = "naga-stories-v8"
STRONG = {("Maida", "500g"), ("Rava", "200g"), ("Rava", "500g"), ("Wheat Flour", "500g")}
EXPAND = {
    ("Maida", "1kg"), ("Rava", "1kg"), ("Wheat Flour", "1kg"),
    ("Roasted Rava", "1kg"), ("Rice Flour", "1kg"), ("Idiyappam Flour", "1kg"),
}
NEEDS = {
    ("Ragi Flour", "1kg"), ("Multigrain Atta", "1kg"), ("Multigrain Atta", "5kg"),
    ("Kolo Chips", "Rs. 10 Pack"), ("Hakka Noodles", "400g"),
}
ACCEPTANCE = {"Chennai": .8, "Coimbatore": .7, "Trichy": .75, "Madurai": .12, "Salem": .02}
STORY = "The final 30 days illustrate four strong performers, six products for wider reach, five needing attention and purchase barriers for the remaining product packs."


def stable_order(value):
    return hashlib.sha256(value.encode()).hexdigest()


def add_dialogue(visit, product, *, follow_up=False):
    segments = visit["evidence"]["segments"]
    name = " ".join([product["brand"], product["product_name"], product["pack_size"]])
    proposal = f"Before we finish, let us {'revisit' if follow_up else 'review'} {name} for your store."
    response = (
        f"After reviewing customer demand, I agree to 6 packs of {name} for regular replenishment. "
        "This is a verbal commitment; placement and delivery are not confirmed."
        if product["outcome"] == "accepted" else f"For {name}: {product['reason']}"
    )
    for speaker, speech in [("sales", proposal), ("retailer", response)]:
        segments.append({"segment_id": f"s{len(segments) + 1}", "speaker_id": speaker,
                         "translated_text": speech, "original_excerpt": None,
                         "detected_language": "English", "uncertainty_notes": "",
                         "start_seconds": None, "end_seconds": None})


def accept(product):
    product.update(outcome="accepted", order_status="verbal_commitment", purchase_driver="regular_demand",
                   reason="Retailer accepted a small replenishment order after reviewing customer demand.",
                   order_details="6 packs verbally agreed; placement and delivery not confirmed.", purchase_barriers=[])


def balance(data):
    """Edit real demo records; the application still derives every rate and label."""
    start = str(date.fromisoformat(data["end_date"]) - timedelta(days=29))
    visits = [v for v in data["visits"] if start <= v["day"] <= data["end_date"]
              and v["analysis"]["coverage"]["products"] in {"assessed", "discussed", "not_discussed"}]
    sample = len(visits)
    packs = [(p, pack) for p in data["products"] for pack in p["packs"]]
    for index, (catalogue, pack) in enumerate(packs):
        identity = catalogue["name"], pack
        key = catalogue["id"] + "|" + pack
        existing = [(v, p) for v in visits for p in v["analysis"]["products"]
                    if (p["product_name"], p["pack_size"]) == identity]
        high_acceptance = identity in STRONG | EXPAND
        frequency = (.70 if identity in STRONG else .22 + .025 * (index % 5) if identity in EXPAND
                     else .12 + .02 * (index % 4) if identity in NEEDS else .54 + .02 * (index % 7))
        target = math.ceil(sample * frequency)
        if target:
            present = {v["session_id"] for v, _ in existing}
            candidates = sorted((v for v in visits if v["session_id"] not in present),
                                key=lambda v: stable_order(key + v["session_id"]))
            for visit in candidates[:max(0, target - len(present))]:
                rng = random.Random(stable_order(key + visit["session_id"]))
                accepted = high_acceptance or rng.random() < ACCEPTANCE[visit["territory"]]
                if identity in NEEDS:
                    accepted = False
                if identity[0] == "Ragi Flour":
                    accepted = accepted and rng.random() < .25
                reason = (
                    "Existing stock is moving slowly; check inventory before replenishment."
                    if visit["territory"] == "Salem" or identity[0] == "Ragi Flour"
                    else "A lower competitor price limits the planned purchase."
                    if visit["territory"] == "Madurai"
                    else "Retailer wants a better margin before increasing stock."
                )
                product = {"product_id": f"PO{index + 1}", "catalogue_product_id": catalogue["id"],
                           "product_name": catalogue["name"], "brand": catalogue["brand"], "pack_size": pack,
                           "outcome": "deferred", "order_status": "not_committed", "purchase_driver": "unknown",
                           "reason": reason, "order_details": None, "purchase_barriers": [reason],
                           "commercial_details": {"reported_price": None, "price_type": None,
                                                  "currency": None, "pricing_unit": None}}
                if accepted:
                    accept(product)
                visit["analysis"]["products"].append(product)
                add_dialogue(visit, product)
                existing.append((visit, product))
        if high_acceptance:
            accepted = sum(p["outcome"] == "accepted" for _, p in existing)
            target = math.ceil(.88 * len(existing))
            candidates = sorted(((v, p) for v, p in existing if p["outcome"] != "accepted"),
                                key=lambda row: (-ACCEPTANCE[row[0]["territory"]],
                                                 stable_order(key + row[0]["session_id"])))
            for visit, product in candidates[:max(0, target - accepted)]:
                accept(product)
                add_dialogue(visit, product, follow_up=True)

    config = Configuration.model_validate(data["configuration"])
    for visit in visits:
        analysis = visit["analysis"]
        products = analysis["products"]
        accepted = [p for p in products if p["outcome"] == "accepted"]
        outcome = ("verbal_order_commitment" if len(accepted) / len(products) >= .7 else "partial_commitment") if accepted else (
            "deferred" if any(p["outcome"] == "deferred" for p in products) else "rejected"
        )
        analysis["visit_summary"] = {
            "outcome": outcome,
            "summary": f"DEMO: {visit['salesperson']} visited {visit['store']} in {visit['territory']}; {len(accepted)} of {len(products)} products received verbal commitments. No order placement or fulfilment is verified.",
            "key_wins": [f"{p['product_name']} {p['pack_size']} verbally agreed." for p in accepted[:3]],
            "concerns": list(dict.fromkeys(p["reason"] for p in products if p["purchase_barriers"]))[:3],
        }
        knowledge = {"products": data["products"], "schemes": [s for s in data["schemes"]
                     if s["start_date"] <= visit["day"] <= s["end_date"]]}
        validated = validate_business(BusinessAnalysisResponse.model_validate(analysis), config, knowledge)
        EvidencePackage.model_validate(visit["evidence"])
        visit["metrics"] = business_metrics(validated, config)
    if STORY not in data["stories"]:
        data["stories"].append(STORY)
    data["version"] = VERSION
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path("reference/demo/dataset.json"))
    args = parser.parse_args()
    snapshot = balance(json.loads(args.snapshot.read_text(encoding="utf-8")))
    write_snapshot(args.snapshot, snapshot)
    print(f"Updated {args.snapshot} to {VERSION}.")

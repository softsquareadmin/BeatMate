"""Author explicit promotional influence in the synthetic demo, without a database."""

import argparse
import json
import math
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from backend.app.ai.validation.business import validate_business
from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.configuration import Configuration
from backend.app.schemas.evidence import EvidencePackage
from backend.app.services.business_report import business_metrics
from scripts.demo_product_opportunities import VERSION, stable_order
from scripts.demo_snapshot import write_snapshot

TARGETS = {
    "Free 500g Atta on Rava Order": .22,
    "Kolo Chips 6+1 Strip Offer": .04,
    "Upma Semiya 15+1 Free Offer": .14,
    "Ragi Flour 10kg Free 200g Rava Offer": .08,
    "Rusk 12+1 Free Offer": .21,
    "Pasta 12kg Free Quarter-Kilo Offer": .06,
    "Gulab Jamun Mix Coin Gift Tiers (10/15 Boxes)": .125,
    "Gulab Jamun Mix 5+1 Set Offer": .15,
    "Chickpea Flour 10kg Free Pieces Offer": .08,
}
INFLUENCED = {"scheme_driven_conversion", "scheme_driven_upsell"}
STORY = "The final 30 days include explicit scheme-influenced proposals for every offer, with varied positive influence rates across schemes and assessable trend dates. Eligibility and unresolved offer terms remain separate from reported influence."
BASELINE_STORY = "The previous equivalent period includes 20 influenced proposals in 90 assessed scheme discussions, providing a comparable baseline for the final period's 25 influenced proposals."
ACCURACY_MATCHES = {
    "Suresh Kumar": 9, "Praveen Raj": 9, "Karthik Subramanian": 9, "Arun Prakash": 7,
    "Senthil Kumar": 6, "Dinesh Kumar": 8, "Manikandan Ravi": 8, "Vignesh Ramesh": 7,
}
ACCURACY_STORY = "Each salesperson has ten eligible scheme discussions with explicit qualifying proposals and assessable communication in the final 30 days. Communication accuracy varies from 60% to 90%; ambiguous offer terms remain unassessable."


def author_accuracy(data, start, changed):
    groups = defaultdict(list)
    catalogue = {s["id"]: s for s in data["schemes"]}
    for visit in data["visits"]:
        if not start <= visit["day"] <= data["end_date"]:
            continue
        for scheme in visit["analysis"]["schemes"]:
            if scheme["accuracy"] in {"matched", "mismatch"}:
                groups[visit["salesperson"]].append((visit, scheme))
    for salesperson, records in groups.items():
        def key(row):
            return stable_order(row[0]["session_id"] + row[1]["scheme_id"])
        selected = sorted((row for row in records if row[1]["eligibility_status"] == "eligible"), key=key)
        candidates = sorted((row for row in records if row[1]["eligibility_status"] != "eligible"
                             and "Coin Gift" not in row[1]["scheme_name"]
                             and "5+1 Set" not in row[1]["scheme_name"]), key=key)
        selected.extend(candidates[:max(0, 10 - len(selected))])
        if len(selected) != 10:
            raise ValueError(f"Expected ten supported accuracy assessments for {salesperson}")
        for index, (visit, scheme) in enumerate(sorted(selected, key=key)):
            approved = catalogue[scheme["catalogue_scheme_id"]]
            matched = index < ACCURACY_MATCHES[salesperson]
            terms = approved["terms"] if matched else (
                "The qualifying minimum does not apply, and you will receive one extra free unit beyond the approved entitlement."
            )
            proposal = f"For the {scheme['scheme_name']} proposal, we meet these qualifying conditions: {approved['eligibility']} This is a proposed purchase; placement and fulfilment are not confirmed."
            explanation = f"For {scheme['scheme_name']}, these are the terms I am communicating: {terms}"
            speeches = {s["translated_text"] for s in visit["evidence"]["segments"]}
            if (scheme["eligibility_status"] == "eligible" and scheme["accuracy"] == ("matched" if matched else "mismatch")
                    and scheme["communicated_terms"] == terms and proposal in speeches and explanation in speeches):
                continue
            scheme.update(eligibility_status="eligible", accuracy="matched" if matched else "mismatch",
                          communicated_terms=terms)
            segments = visit["evidence"]["segments"]
            for speaker, speech in [("retailer", proposal), ("sales", explanation)]:
                if speech not in speeches:
                    segments.append({"segment_id": f"s{len(segments) + 1}", "speaker_id": speaker,
                                     "translated_text": speech, "original_excerpt": None,
                                     "detected_language": "English", "uncertainty_notes": "",
                                     "start_seconds": None, "end_seconds": None})
            changed[visit["session_id"]] = visit


def previous_baseline(data, start):
    end = date.fromisoformat(start) - timedelta(days=1)
    begin = end - timedelta(days=29)
    visits = [v for v in data["visits"] if str(begin) <= v["day"] <= str(end)
              and v["analysis"]["coverage"]["schemes"] in {"assessed", "discussed", "not_discussed"}]
    count = sum(s["purchase_influence"] not in {None, "unknown"}
                for v in visits for s in v["analysis"]["schemes"])
    changed = {}
    for visit in sorted(visits, key=lambda v: stable_order(v["session_id"])):
        analysis = visit["analysis"]
        existing = {s["catalogue_scheme_id"] for s in analysis["schemes"] + analysis["missed_schemes"]}
        for approved in data["schemes"]:
            if count >= 90:
                break
            if approved["id"] in existing or not approved["start_date"] <= visit["day"] <= approved["end_date"]:
                continue
            products = [p for p in analysis["products"] if p["product_name"] in approved["product_names"]]
            required = {"Free 500g Atta on Rava Order": "Rava",
                        "Ragi Flour 10kg Free 200g Rava Offer": "Ragi Flour"}.get(approved["name"])
            if not products or (required and not any(p["product_name"] == required for p in products)):
                continue
            response = f"I understand {approved['name']}; it does not change my current purchase decision."
            analysis["schemes"].append({
                "scheme_id": f"SB{len(analysis['schemes']) + 1}", "catalogue_scheme_id": approved["id"],
                "product_ids": [p["product_id"] for p in products], "scheme_name": approved["name"],
                "scheme_type": approved["scheme_type"], "communicated_terms": approved["terms"],
                "approved_terms": approved["terms"], "promotional_benefit": None,
                "accuracy": "not_assessable" if approved["name"].startswith("Pasta") else "matched",
                "eligibility_status": "unknown", "purchase_influence": "no_influence_established",
                "retailer_response": response,
            })
            segments = visit["evidence"]["segments"]
            for speaker, speech in [("sales", approved["terms"]), ("retailer", response)]:
                segments.append({"segment_id": f"s{len(segments) + 1}", "speaker_id": speaker,
                                 "translated_text": speech, "original_excerpt": None,
                                 "detected_language": "English", "uncertainty_notes": "",
                                 "start_seconds": None, "end_seconds": None})
            existing.add(approved["id"])
            changed[visit["session_id"]] = visit
            count += 1
    if count < 90:
        raise ValueError("Not enough active scheme discussions to author the previous-period baseline")
    return visits, changed


def author(data):
    start = str(date.fromisoformat(data["end_date"]) - timedelta(days=29))
    records, by_name, by_day = [], defaultdict(list), defaultdict(list)
    for visit in data["visits"]:
        if not start <= visit["day"] <= data["end_date"]:
            continue
        for scheme in visit["analysis"]["schemes"]:
            index = len(records)
            products = [p for p in visit["analysis"]["products"]
                        if p["product_id"] in scheme["product_ids"] and p["outcome"] == "accepted"]
            records.append((visit, scheme, products))
            by_name[scheme["scheme_name"]].append(index)
            if scheme["purchase_influence"] not in {None, "unknown"}:
                by_day[visit["day"]].append(index)
    targets = {name: max(1, round(len(indices) * TARGETS[name])) for name, indices in by_name.items()}
    selected = {i for i, (_, s, _) in enumerate(records) if s["purchase_influence"] in INFLUENCED}
    original = set(selected)
    scheme_counts = Counter(records[i][1]["scheme_name"] for i in selected)
    day_counts = Counter(records[i][0]["day"] for i in selected)
    candidates = {i for i, (_, s, products) in enumerate(records)
                  if products and s["purchase_influence"] not in {None, "unknown"}}
    supported = {day: indices for day, indices in by_day.items()
                 if len(indices) >= 5 and len({records[i][0]["session_id"] for i in indices}) >= 5}
    caps = {day: max(1, math.floor(.23 * len(indices))) for day, indices in supported.items()}
    if supported:
        lowest = max(supported, key=lambda day: len(supported[day]))
        caps[lowest] = max(1, day_counts[lowest])
    peak = next((day for day, indices in sorted(supported.items())
                 if len(indices) % 5 == 0 and len(indices) >= 10), None)

    def available(index):
        visit, scheme, _ = records[index]
        return (index in candidates and index not in selected
                and scheme_counts[scheme["scheme_name"]] < targets[scheme["scheme_name"]]
                and (visit["day"] not in caps or day_counts[visit["day"]] < caps[visit["day"]]))

    def choose(index):
        visit, scheme, _ = records[index]
        selected.add(index)
        scheme_counts[scheme["scheme_name"]] += 1
        day_counts[visit["day"]] += 1

    scarcity = {name: sum(i in candidates for i in indices) for name, indices in by_name.items()}
    for day, indices in sorted(supported.items()):
        goal = max(1, round(.20 * len(indices))) if day == peak else 1
        while day_counts[day] < goal:
            options = [i for i in indices if available(i)]
            if not options:
                raise ValueError(f"No supported promotional follow-up available for {day}")
            choose(min(options, key=lambda i: (scarcity[records[i][1]["scheme_name"]],
                                               stable_order(records[i][0]["session_id"] + records[i][1]["scheme_id"]))))
    for name in sorted(by_name, key=lambda name: (scarcity[name], name)):
        while scheme_counts[name] < targets[name]:
            options = [i for i in by_name[name] if available(i)]
            if not options:
                raise ValueError(f"Not enough supported promotional follow-ups for {name}")
            choose(min(options, key=lambda i: (records[i][0]["day"] in supported,
                                               stable_order(records[i][0]["session_id"] + name))))

    previous, changed = previous_baseline(data, start)
    previous_indices = []
    for visit in previous:
        for scheme in visit["analysis"]["schemes"]:
            index = len(records)
            products = [p for p in visit["analysis"]["products"]
                        if p["product_id"] in scheme["product_ids"] and p["outcome"] == "accepted"]
            records.append((visit, scheme, products))
            previous_indices.append(index)
            if scheme["purchase_influence"] in INFLUENCED:
                selected.add(index)
                original.add(index)
    previous_influenced = sum(i in selected for i in previous_indices)
    options = sorted((i for i in previous_indices if i not in selected and records[i][2]
                      and records[i][1]["purchase_influence"] not in {None, "unknown"}),
                     key=lambda i: stable_order(records[i][0]["session_id"] + records[i][1]["scheme_id"]))
    if previous_influenced + len(options) < 20:
        raise ValueError("Not enough supported follow-ups for 20 previous-period influenced proposals")
    selected.update(options[:max(0, 20 - previous_influenced)])
    catalogue = {s["id"]: s for s in data["schemes"]}
    for index in sorted(selected - original):
        visit, scheme, products = records[index]
        product = products[0]
        approved = catalogue[scheme["catalogue_scheme_id"]]
        name = " ".join([product["brand"], product["product_name"], product["pack_size"]])
        response = (
            f"Because of {scheme['scheme_name']}, I am increasing my proposal for {name} toward these qualifying conditions: "
            f"{approved['eligibility']} Please confirm my eligibility and exact paid/free quantities before placement. "
            "This is a verbal proposal; fulfilment is not confirmed."
        )
        scheme.update(purchase_influence="scheme_driven_upsell", retailer_response=response)
        product["purchase_driver"] = "mixed" if product["purchase_driver"] in {"scheme", "mixed"} else "scheme"
        product["reason"] = (product.get("reason") or "") + f" The retailer explicitly increased the proposal because of {scheme['scheme_name']}."
        product["order_details"] = (
            f"Verbal increased proposal after {scheme['scheme_name']}: {approved['eligibility']} "
            "Eligibility, exact paid/free quantities, placement and delivery await confirmation."
        )
        segments = visit["evidence"]["segments"]
        segments.append({"segment_id": f"s{len(segments) + 1}", "speaker_id": "retailer",
                         "translated_text": response, "original_excerpt": None,
                         "detected_language": "English", "uncertainty_notes": "",
                         "start_seconds": None, "end_seconds": None})
        changed[visit["session_id"]] = visit
    author_accuracy(data, start, changed)
    config = Configuration.model_validate(data["configuration"])
    for visit in changed.values():
        knowledge = {"products": data["products"], "schemes": [s for s in data["schemes"]
                     if s["start_date"] <= visit["day"] <= s["end_date"]]}
        validated = validate_business(BusinessAnalysisResponse.model_validate(visit["analysis"]), config, knowledge)
        EvidencePackage.model_validate(visit["evidence"])
        visit["metrics"] = business_metrics(validated, config)
    if STORY not in data["stories"]:
        data["stories"].append(STORY)
    if BASELINE_STORY not in data["stories"]:
        data["stories"].append(BASELINE_STORY)
    if ACCURACY_STORY not in data["stories"]:
        data["stories"].append(ACCURACY_STORY)
    data["version"] = VERSION
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path("reference/demo/dataset.json"))
    args = parser.parse_args()
    data = author(json.loads(args.snapshot.read_text(encoding="utf-8")))
    write_snapshot(args.snapshot, data)
    print(f"Updated scheme stories in {args.snapshot} to {VERSION}.")

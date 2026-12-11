"""Isolated in-memory demo repository using the real analytics calculations."""

from copy import deepcopy
from datetime import date

from backend.app.core.analysis_policy import analysis_policy
from backend.app.core.errors import AppError
from backend.app.repositories.analytics import TOPICS
from backend.app.schemas.analytics import AnalyticsFilters
from backend.app.services import analytics as analytics
from backend.app.services.demo_data import DISCLAIMER, dataset
from backend.app.services.report_presentation import report_presentation


def product_key(product):
    return product["catalogue_product_id"] + "|" + analytics.normalize(product["pack_size"])


def store_key(visit):
    return visit["store"] + " | " + visit["address"]


def select(filters):
    data = dataset()
    output = []
    for v in data["visits"]:
        a = v["analysis"]
        if not str(filters.start) <= v["day"] <= str(filters.end):
            continue
        if any(getattr(filters, key) and getattr(filters, key) != value for key, value in [
            ("salesperson", v["salesperson"]), ("territory", v["territory"]), ("store", store_key(v)),
            ("configuration", data["configuration_id"]), ("rubric", data["rubric"]), ("outcome", a["visit_summary"]["outcome"]),
        ]):
            continue
        if filters.territory_missing:
            continue
        if filters.product and not any(product_key(p) == filters.product for p in a["products"]):
            continue
        if filters.competitor and not any(
            analytics.competitor_key(c["competitor_name"]) == filters.competitor
            and (not filters.product or any(p["product_id"] == c["own_product_id"]
                                            and product_key(p) == filters.product for p in a["products"]))
            for c in a["competitors"]
        ):
            continue
        if filters.criterion and not any(e["criterion_id"] == filters.criterion for e in a["evaluations"]):
            continue
        schemes = a["schemes"] + a["missed_schemes"]
        if filters.scheme and not any(s["catalogue_scheme_id"] == filters.scheme for s in schemes):
            continue
        if filters.scheme_gap:
            gaps = a["missed_schemes"] if filters.scheme_gap == "missed" else [
                s for s in a["schemes"] if s["accuracy"] == "mismatch" and s["eligibility_status"] == "eligible"
            ]
            if not any(not filters.scheme or s["catalogue_scheme_id"] == filters.scheme for s in gaps):
                continue
        if filters.concern and not any(r["category"] == filters.concern for r in a["retailer_insights"]):
            continue
        output.append(v)
    return output


def conversations(visits):
    data = dataset()
    result = []
    for v in visits:
        a, score = v["analysis"], v["metrics"]["overall_score"]
        outcome = a["visit_summary"]["outcome"]
        result.append({
            **{key: v[key] for key in ["session_id", "run_id", "name", "salesperson", "territory", "store", "address"]},
            "day": date.fromisoformat(v["day"]), "store_key": store_key(v), "configuration": data["configuration_id"],
            "source": "synthetic_demo",
            "rubric": data["rubric"], "v2": True, "n": 1, "score": score, "scored": int(score is not None),
            "score_sum": score, "committed": int(outcome in analytics.COMMITMENTS),
            "known": int(outcome != "unknown"), "outcome": outcome, "seconds": 0, "earlier_success": 0,
            **{flag: int(a["coverage"][topic] in analytics.ASSESSABLE) for flag, topic in [
                ("retailer_assessable", "retailer_insights"), ("product_assessable", "products"),
                ("scheme_assessable", "schemes"), ("objection_assessable", "competitive_objections"),
                ("competitor_assessable", "competitors")
            ]},
            "commercial_assessable": int(all(a["coverage"][k] in analytics.ASSESSABLE for k in ["products", "retailer_insights"])),
        })
    return result


def topic(visits, name, filters):
    rows = []
    data = dataset()
    definitions = {c["id"]: c for c in data["configuration"]["criteria"]}
    catalogue = {s["id"]: s for s in data["schemes"]}
    for v in visits:
        a = v["analysis"]
        if name in {"products", "retailer_insights"} and a["coverage"][name] not in analytics.ASSESSABLE:
            continue
        items = a["coaching"]["improvements" if name == "coaching" else "strengths"] if name in {"coaching", "strengths"} else a[name]
        own = {p["product_id"]: p for p in a["products"]}
        matching = {pid for pid, p in own.items() if product_key(p) == filters.product}
        rivals = {c["competitor_id"]: c for c in a["competitors"]}
        for item in items:
            related = item.get("product_ids", item.get("related_product_ids", []))
            for key in ("product_id", "own_product_id"):
                if item.get(key):
                    related = [item[key]]
            if filters.product and name not in {"coaching", "strengths", "evaluations"} and not matching.intersection(related):
                continue
            if name in {"schemes", "missed_schemes"}:
                if filters.scheme and item["catalogue_scheme_id"] != filters.scheme:
                    continue
                if filters.scheme_gap == "missed" and name != "missed_schemes":
                    continue
                if filters.scheme_gap == "mismatch" and (name != "schemes" or item["accuracy"] != "mismatch"
                                                        or item["eligibility_status"] != "eligible"):
                    continue
            if name == "retailer_insights" and filters.concern and item["category"] != filters.concern:
                continue
            competitor = item if name == "competitors" else rivals.get(item.get("competitor_id"), {})
            if filters.competitor and name in {"competitors", "competitive_objections"} and analytics.competitor_key(
                competitor.get("competitor_name")
            ) != filters.competitor:
                continue
            row = {**{k: v[k] for k in ["session_id", "run_id", "salesperson", "territory", "store", "address"]},
                   "day": date.fromisoformat(v["day"]), "store_key": store_key(v), "rubric": data["rubric"],
                   "source": "synthetic_demo",
                   "coverage": a["coverage"], "item": item}
            if name == "products":
                row["product_key"] = product_key(item)
            if name == "evaluations":
                row["definition"] = definitions[item["criterion_id"]]
            if name in {"schemes", "missed_schemes"}:
                row["catalogue_scheme_name"] = catalogue[item["catalogue_scheme_id"]]["name"]
                row["related_products"] = [" ".join(str(own[p].get(k) or "") for k in ["brand", "product_name", "pack_size"]).strip()
                                           for p in related]
            if name in {"competitors", "competitive_objections"}:
                p = own.get(item.get("own_product_id", item.get("product_id")), {})
                row["own_product_name"] = " ".join(str(p.get(k) or "") for k in ["brand", "product_name", "pack_size"]).strip()
                row["linked_competitor_name"] = competitor.get("competitor_name")
            rows.append(deepcopy(row))
    return rows


def request(path, params=None):
    data = dataset()
    if path == "/analytics/version":
        return {"version": "demo:" + data["version"] + ":" + data["end_date"]}
    params = params or {}
    f = AnalyticsFilters.model_validate({k: v for k, v in params.items() if k in AnalyticsFilters.model_fields})
    visits = select(f)
    section = path.removeprefix("/analytics/")
    if section == "filters":
        visits = select(AnalyticsFilters(start=f.start, end=f.end))
        return {"salesperson": sorted({v["salesperson"] for v in visits}),
                "territory": sorted({v["territory"] for v in visits}), "store": sorted({store_key(v) for v in visits}),
                "configuration": [data["configuration_id"]], "rubric": [data["rubric"]],
                "configuration_labels": {data["configuration_id"]: data["configuration"]["name"]},
                "rubric_labels": {data["rubric"]: "Naga Foods demo assessment"},
                "product": sorted({(product_key(p), " ".join([p["brand"], p["product_name"], p["pack_size"]]))
                                   for v in visits for p in v["analysis"]["products"]}),
                "outcome": sorted({v["analysis"]["visit_summary"]["outcome"] for v in visits})}
    page = max(1, int(params.get("page", 1)))
    if section == "sessions":
        rows = sorted(conversations(visits), key=lambda v: (v["day"], v["session_id"]), reverse=True)
        return {"rows": [{**r, "total": len(rows)} for r in rows[(page-1)*25:page*25]],
                "total": len(rows), "page": page, "page_size": 25}
    if section.startswith("details/"):
        name = section.split("/", 1)[1]
        if name not in TOPICS:
            raise AppError("Unknown demo topic", 404)
        rows = sorted(topic(visits, name, f), key=lambda r: (r["day"], r["session_id"]), reverse=True)
        return [{**r, "total": len(rows)} for r in rows[(page-1)*25:page*25]]
    if section == "product-outcomes":
        products = topic(visits, "products", f)
        rankings = analytics.overview_panels(conversations(visits), {"products": products})
        return {
            outcome: analytics.product_outcome_heatmap_cells(
                products, rankings[f"most_{outcome}_products"], outcome,
            )
            for outcome in ("accepted", "rejected")
        }
    if section not in analytics.SECTION_TOPICS:
        raise AppError("Unknown demo analytics section", 404)
    names = analytics.SECTION_TOPICS[section]
    previous = select(f.previous())
    response = analytics.build(section, f, conversations(visits), {n: topic(visits, n, f) for n in names},
                               conversations(previous), {n: topic(previous, n, f.previous()) for n in names})
    response.notes.insert(0, DISCLAIMER)
    if section == "overview":
        # No fabricated recording hours or schedule completion history.
        response.datasets["activity"] = [{"recording_hours": 0}]
    return response.model_dump(mode="json")


def visit_report(session_id, run_id):
    data = dataset()
    visit = next((v for v in data["visits"] if v["session_id"] == session_id and v["run_id"] == run_id), None)
    if visit is None:
        raise AppError("Demo conversation not found", 404)
    knowledge = {"company": data["company"], "products": data["products"],
                 "schemes": [s for s in data["schemes"] if s["start_date"] <= visit["day"] <= s["end_date"]]}
    p = report_presentation(data["configuration"], visit["analysis"], visit["metrics"]["overall_score"],
                            analysis_policy(), knowledge)
    p["metadata"] = {"store": visit["store"], "salesperson": visit["salesperson"], "address": visit["address"],
                     "recording_date": visit["recording_date"], "duration_seconds": 0,
                     "configuration_name": data["configuration"]["name"]}
    return {"demo": True, "session": {**visit, "is_test": True},
            "run": {"id": run_id, "config_snapshot": data["configuration"]},
            "analysis": visit["analysis"], "presentation": p}, visit["evidence"]

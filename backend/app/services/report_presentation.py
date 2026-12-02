from backend.app.schemas.business_analysis import BusinessAnalysisResponse
from backend.app.schemas.configuration import Configuration
from backend.app.services.business_report import build_business_report


def report_presentation(config, analysis, score, policy=None, knowledge=None):
    """Resolve section order, titles, visibility and content entirely on the backend."""
    if analysis.get("schema_version") == "2.0":
        policy = policy or {"version": None, "presentation_version": 1, "modules": config["modules"], "categories": config["categories"]}
        configuration = Configuration.model_validate(config, context={"backend_policy": policy})
        return build_business_report(configuration, BusinessAnalysisResponse.model_validate(analysis), knowledge or {}, policy)
    # Legacy findings retain their original topic IDs and display names.
    policy = policy or {"modules": config["modules"], "presentation": {
        "show_scores": True, "show_finding_kind": True, "show_justifications": True,
    }}
    display = policy["presentation"]
    categories = {v["id"]: v["label"] for g in config["categories"] for v in g["values"]}
    sections = []
    for module in policy["modules"]:
        if not module["include_in_report"]:
            continue
        topics = {t["id"]: t["name"] for t in module["topics"] if t["enabled"]}
        findings = []
        for finding in analysis["findings"]:
            if finding["module_id"] != module["id"] or finding["topic_id"] not in topics:
                continue
            findings.append(
                {
                    "title": topics[finding["topic_id"]],
                    "kind": finding["kind"].replace("_", " ").capitalize()
                    if display["show_finding_kind"] else "",
                    "text": finding["text"],
                    "records": finding.get("records", []),
                    "values": [
                        value for value in (
                            finding.get("value_text"),
                            finding.get("value_number"),
                            ("Yes" if finding["value_boolean"] else "No")
                            if finding.get("value_boolean") is not None else None,
                        ) if value is not None and value != finding["text"]
                    ],
                    "categories": [categories.get(cid, cid) for cid in finding.get("category_ids", [])],
                }
            )
        sections.append({"id": module["id"], "title": module["name"], "findings": findings})
    show_scores = display["show_scores"] and any(s["id"] == "performance" for s in sections)
    criteria = {c["id"]: c for c in config["criteria"]}
    evaluations = []
    if show_scores:
        for item in analysis["evaluations"]:
            criterion = criteria.get(item["criterion_id"])
            if not criterion:
                continue
            evaluations.append(
                {
                    "Criterion": criterion["name"],
                    "Weight (%)": criterion["weight"],
                    "Score / 10": item["score"],
                    "Applicability": item["applicability"].replace("_", " "),
                    **({"Justification": item["justification"]} if display["show_justifications"] else {}),
                }
            )
    return {
        "legacy": True, "schema_version": "1.0",
        "sections": sections,
        "show_scores": show_scores,
        "overall_score": score if show_scores else None,
        "evaluations": evaluations,
        "limitations": analysis["limitations"],
    }

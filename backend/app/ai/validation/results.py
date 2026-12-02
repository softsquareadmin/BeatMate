from decimal import ROUND_HALF_UP, Decimal

from backend.app.core.errors import AppError


def validate_evidence(package, duration, roles):
    allowed = {r["name"] for r in roles} | {"Unknown", "Other / Unknown"}
    if any(s.identified_role not in allowed for s in package.speakers):
        raise AppError("Pass 1 returned a role outside the configured conversation roles")
    if any(s.end_seconds > duration + 1 or s.start_seconds >= duration for s in package.segments):
        raise AppError("Pass 1 returned timestamps outside the recording duration")
    starts = [s.start_seconds for s in package.segments]
    if starts != sorted(starts):
        raise AppError("Transcript segments must be ordered by recording time")
    if (
        package.coverage_end_seconds < duration - max(3, duration * 0.02)
        or package.coverage_end_seconds > duration + 1
    ):
        raise AppError(
            "Pass 1 did not cover the full recording; use a shorter recording or a larger output limit"
        )
    return package


def validate_analysis(result, config):
    topics = {(m.id, t.id): t for m in config.modules for t in m.topics if t.enabled}
    category_ids = {v.id for g in config.categories for v in g.values}
    finding_ids = {f.finding_id for f in result.findings}
    if len(finding_ids) != len(result.findings):
        raise AppError("Analysis contains duplicate finding IDs")
    covered = set()
    unassessed_kinds = {"unknown", "not_discussed", "not_applicable", "not_assessable"}
    for f in result.findings:
        key = (f.module_id, f.topic_id)
        if key not in topics:
            raise AppError("Analysis returned an unknown or disabled module/topic")
        covered.add(key)
        if set(f.category_ids) - category_ids:
            raise AppError("Analysis references unknown categories")
        topic = topics[key]
        if f.kind not in unassessed_kinds:
            expected = {
                "Text summary": f.value_text is not None,
                "List of findings": True,
                "Yes / No": f.value_boolean is not None,
                "Numeric value": f.value_number is not None,
                "Category selection": bool(f.category_ids),
                "Structured records": bool(f.records),
            }
            if not expected[topic.type]:
                raise AppError(f"Custom topic '{topic.name}' has an invalid response type")
    if covered != set(topics):
        raise AppError("Analysis omitted enabled topics; incomplete reports are rejected")
    expected = {c.id for c in config.criteria}
    received = [e.criterion_id for e in result.evaluations]
    if set(received) != expected or len(received) != len(expected):
        raise AppError("Analysis must evaluate every configured criterion exactly once")
    return result


def overall_score(evaluations, criteria):
    weights = {c.id: Decimal(str(c.weight)) for c in criteria}
    applicable = [e for e in evaluations if e.applicability == "applicable" and e.score is not None]
    denominator = sum((weights[e.criterion_id] for e in applicable), Decimal(0))
    if denominator == 0:
        return None
    numerator = sum((Decimal(str(e.score)) * weights[e.criterion_id] for e in applicable), Decimal(0))
    return float((Decimal(10) * numerator / denominator).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

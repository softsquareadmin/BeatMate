"""Business response validation and metrics for saved request histories."""

from copy import deepcopy

from backend.app.ai.validation.business import validate_business


def validate_response(output, config, knowledge):
    return validate_business(deepcopy(output), config, knowledge)


def combined_metrics(attempts):
    if len(attempts) == 1:
        return deepcopy(attempts[0]["metrics"])
    rows = [attempt["metrics"] for attempt in attempts]
    latest = rows[-1]
    result = {"provider_model": latest.get("provider_model")}
    for key in ("input_tokens", "output_tokens", "cost"):
        values = [row.get(key) for row in rows]
        result[key] = sum(values) if all(value is not None for value in values) else None
    result["details"] = {
        "request_count": len(rows),
        "validation_retries": len(rows) - 1,
        "requests": deepcopy(rows),
        **({"reasoning_effort": latest["details"]["reasoning_effort"]}
           if "reasoning_effort" in latest.get("details", {}) else {}),
    }
    return result

"""Allowlisted provider failure diagnostics, without raw messages or requests."""

import json
import math
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def _seconds(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return math.ceil(seconds) if math.isfinite(seconds) and 0 <= seconds <= 604800 else None


def _error_body(value):
    if isinstance(value, str):
        try:
            # LiteLLM sometimes embeds the provider JSON after a text prefix.
            value = value[:65536]
            value = json.JSONDecoder().raw_decode(value[value.index("{"):])[0]
        except (ValueError, TypeError):
            return {}
    if not isinstance(value, dict):
        return {}
    body = value.get("error", value)
    return body if isinstance(body, dict) else {}


def rate_limit_details(error):
    """Extract structured quota identifiers and a suggested delay; never retry."""
    result = {"failure_kind": "rate_limit_or_quota"}
    response = getattr(error, "response", None)
    for source in (getattr(error, "headers", None), getattr(response, "headers", None)):
        if not source:
            continue
        headers = {str(key).lower(): value for key, value in source.items()}
        delay = _seconds(headers.get("retry-after"))
        if delay is None and isinstance(headers.get("retry-after"), str):
            try:
                date = parsedate_to_datetime(headers["retry-after"])
                date = date.replace(tzinfo=date.tzinfo or timezone.utc)
                delay = _seconds(max(0, (date - datetime.now(timezone.utc)).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                pass
        if delay is not None:
            result["retry_after_seconds"] = delay
            break
    bodies = [_error_body(getattr(error, "body", None))]
    response_json = getattr(response, "json", None)
    if callable(response_json):
        try:
            bodies.append(_error_body(response_json()))
        except (ValueError, RuntimeError):
            pass
    bodies.append(_error_body(getattr(error, "message", "")))
    for body in bodies:
        message = body.get("message", "")
        if isinstance(message, str) and "project has exceeded its monthly spending cap" in message.casefold():
            result["failure_kind"] = "project_spend_cap"
        if body.get("code") == "insufficient_quota" or body.get("type") == "insufficient_quota":
            result["failure_kind"] = "insufficient_quota"
        if body.get("status") == "RESOURCE_EXHAUSTED":
            result["provider_status"] = "RESOURCE_EXHAUSTED"
        details = body.get("details", [])
        for item in details if isinstance(details, list) else []:
            if not isinstance(item, dict):
                continue
            if item.get("@type") == "type.googleapis.com/google.rpc.RetryInfo":
                duration = item.get("retryDelay", "")
                if isinstance(duration, str) and re.fullmatch(r"\d+(?:\.\d+)?s", duration):
                    delay = _seconds(duration[:-1])
                    if delay is not None:
                        # Honor the longest supplied delay when hints differ.
                        result["retry_after_seconds"] = max(result.get("retry_after_seconds", 0), delay)
            if item.get("@type") == "type.googleapis.com/google.rpc.QuotaFailure":
                violations = item.get("violations", [])
                for violation in violations[:10] if isinstance(violations, list) else []:
                    if not isinstance(violation, dict):
                        continue
                    metric = violation.get("quotaMetric", "")
                    if not isinstance(metric, str) or not re.fullmatch(
                        r"(?:generativelanguage|aiplatform)\.googleapis\.com/[a-zA-Z0-9_]{1,150}", metric,
                    ):
                        continue
                    entry = {"quota_metric": metric}
                    # Store identifiers only; descriptions and dimensions can contain customer data.
                    quota_id = violation.get("quotaId", "")
                    if isinstance(quota_id, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,179}", quota_id):
                        entry["quota_id"] = quota_id
                    limit = violation.get("quotaValue")
                    if isinstance(limit, (int, str)) and re.fullmatch(r"\d{1,18}", str(limit)):
                        entry["quota_limit"] = int(limit)
                    quotas = result.setdefault("quota_violations", [])
                    if entry not in quotas and len(quotas) < 10:
                        quotas.append(entry)
    return result


def rate_limit_guidance(model, details):
    if details["failure_kind"] == "project_spend_cap":
        return (
            "The Gemini project's monthly spending cap has been reached, even if the billing account has credits. "
            "Review Monthly spend cap on https://aistudio.google.com/spend before testing again."
        )
    if details["failure_kind"] == "insufficient_quota":
        guidance = "The provider account has insufficient quota. Check its billing and usage limits before testing again."
    else:
        guidance = "The provider's rate limit or quota was reached. Check the project's model limits and usage."
        if "retry_after_seconds" in details:
            guidance += f" The provider suggests waiting at least {details['retry_after_seconds']} seconds before another test."
        else:
            guidance += " Retry after the limit resets; a quota or billing restriction may require account changes."
    if model.startswith("gemini/"):
        guidance += " View Gemini limits at https://aistudio.google.com/rate-limit."
    return guidance

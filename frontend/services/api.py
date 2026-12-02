import os

import httpx


class APIError(Exception):
    pass


def base_url():
    # The UI deliberately does not load backend/provider environment variables.
    return os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def request(method, path, binary=False, **kwargs):
    try:
        response = httpx.request(method, base_url() + "/api" + path, timeout=300, **kwargs)
    except httpx.HTTPError as error:
        raise APIError(
            "BeatMate API is unavailable. Start the FastAPI service and check API_BASE_URL."
        ) from error
    if response.is_error:
        try:
            detail = response.json().get("detail", "Request failed")
            if isinstance(detail, list):
                detail = "; ".join(
                    ".".join(str(v) for v in item.get("loc", [])) + ": " + item["msg"] for item in detail
                )
        except (ValueError, TypeError):
            detail = f"Request failed (HTTP {response.status_code})"
        raise APIError(str(detail))
    return response.content if binary else response.json()


def get(path, **kwargs):
    return request("GET", path, **kwargs)


def post(path, **kwargs):
    return request("POST", path, **kwargs)


def put(path, **kwargs):
    return request("PUT", path, **kwargs)


def delete(path, **kwargs):
    return request("DELETE", path, **kwargs)

"""Credential-backed provider model lists, without importing the inference SDK."""

import hashlib
import json
import threading
import time
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

import httpx

from backend.app.core.errors import AppError

PROVIDERS = {
    "openai": ("OpenAI", "OPENAI_API_KEY", "https://api.openai.com/v1/models"),
    "gemini": ("Gemini", "GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/models"),
    "anthropic": ("Claude", "ANTHROPIC_API_KEY", "https://api.anthropic.com/v1/models"),
}


@lru_cache(maxsize=1)
def local_metadata():
    spec = find_spec("litellm")
    if spec is None or spec.origin is None:
        return {}
    path = Path(spec.origin).parent / "model_prices_and_context_window_backup.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def model_metadata(model):
    metadata = local_metadata()
    provider, name = model.split("/", 1)
    return metadata.get(model) or (
        metadata.get(name, {}) if metadata.get(name, {}).get("litellm_provider") == provider else {}
    )


class ProviderCatalog:
    def __init__(self, llm, transport=None):
        self.llm = llm
        self.transport = transport
        self._cache = {}
        self._locks = {provider: threading.Lock() for provider in PROVIDERS}

    def providers(self):
        declarations = self.llm.declarations()
        return [
            {
                "id": provider,
                "display_name": name,
                "api_key_env": env,
                "credential_configured": bool(self.llm.credential({"api_key_env": env})),
                "registered_aliases": [
                    alias
                    for alias, entry in declarations.items()
                    if entry["model"].split("/", 1)[0] == provider
                ],
            }
            for provider, (name, env, _) in PROVIDERS.items()
        ]

    def models(self, provider, refresh=False):
        if provider not in PROVIDERS:
            raise AppError("Unknown model provider")
        name, env, _ = PROVIDERS[provider]
        credential = self.llm.credential({"api_key_env": env})
        if not credential:
            return {"provider": provider, "models": [], "error": f"Set {env} in .env to load {name} models."}
        # Key rotation invalidates cached results. Credentials never enter responses.
        fingerprint = hashlib.sha256(credential.encode()).hexdigest()
        with self._locks[provider]:
            cached = self._cache.get(provider)
            if not refresh and cached and cached[0] == fingerprint and time.monotonic() < cached[1]:
                return cached[2]
            try:
                remote = self._fetch(provider, credential)
                result = {"provider": provider, "models": self._describe(provider, remote), "error": None}
                ttl = 600
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                # An outage must not discard a previously loaded list or expose HTTP headers/keys.
                models = (
                    cached[2]["models"]
                    if cached and cached[0] == fingerprint
                    else self._describe(provider, None)
                )
                result = {
                    "provider": provider,
                    "models": models,
                    "error": f"Could not refresh {name} models. Check {env}, provider access and connectivity. "
                    "Showing previously loaded or registered models where available.",
                }
                ttl = 30
            self._cache[provider] = (fingerprint, time.monotonic() + ttl, result)
            return result

    def _describe(self, provider, remote):
        registered = {
            alias: entry
            for alias, entry in self.llm.declarations().items()
            if entry["model"].split("/", 1)[0] == provider
        }
        # A successful list is authoritative; registered aliases remain compatible.
        available = {item["id"]: item for item in remote or []}
        entries = {
            alias: entry
            for alias, entry in registered.items()
            if remote is None or entry["model"].split("/", 1)[1] in available
        }
        registered_ids = {entry["model"] for entry in entries.values()}
        for item in remote or []:
            model = f"{provider}/{item['id']}"
            if model not in registered_ids:
                entries[model] = {
                    "model": model,
                    "display_name": item.get("display_name") or item["id"],
                    "api_key_env": PROVIDERS[provider][1],
                }
        return sorted(
            (self.llm.describe_model(alias, entry) for alias, entry in entries.items()),
            key=lambda item: (item["display_name"].lower(), item["alias"]),
        )

    def _fetch(self, provider, credential):
        _, _, url = PROVIDERS[provider]
        headers = {"Authorization": f"Bearer {credential}"}
        params = {}
        if provider == "gemini":
            headers = {"x-goog-api-key": credential}
            params = {"pageSize": 1000}
        elif provider == "anthropic":
            headers = {"x-api-key": credential, "anthropic-version": "2023-06-01"}
            params = {"limit": 1000}
        models = []
        deadline = time.monotonic() + 8
        seen = set()
        with httpx.Client(transport=self.transport, timeout=4) as client:
            for _ in range(20):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("Provider model listing timed out")
                response = client.get(url, headers=headers, params=params, timeout=min(4, remaining))
                response.raise_for_status()
                data = response.json()
                rows = data["models" if provider == "gemini" else "data"]
                for item in rows:
                    model_id = item["name"].removeprefix("models/") if provider == "gemini" else item["id"]
                    if not isinstance(model_id, str) or not model_id:
                        raise ValueError("Invalid provider model ID")
                    models.append(
                        {"id": model_id, "display_name": item.get("displayName", item.get("display_name"))}
                    )
                cursor = (
                    data.get("nextPageToken")
                    if provider == "gemini"
                    else (data.get("last_id") if data.get("has_more") else None)
                )
                if not cursor:
                    if data.get("has_more"):
                        raise ValueError("Missing pagination cursor")
                    return models
                if cursor in seen:
                    raise ValueError("Repeated pagination cursor")
                seen.add(cursor)
                params["pageToken" if provider == "gemini" else "after_id"] = cursor
        raise ValueError("Incomplete provider model list")

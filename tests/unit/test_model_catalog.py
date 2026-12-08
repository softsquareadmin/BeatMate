import json

import httpx
import pytest

from backend.app.core.settings import Settings
from backend.app.integrations.litellm.catalog import ProviderCatalog
from backend.app.integrations.litellm.client import LLMClient, LLMError


@pytest.fixture
def client(tmp_path):
    registry = tmp_path / "models.yaml"
    registry.write_text(
        "legacy-audio:\n  model: gemini/gemini-4-hydrogen\n  api_key_env: GEMINI_API_KEY\n",
        encoding="utf-8",
    )
    return LLMClient(
        Settings(
            _env_file=None,
            model_config_file=str(registry),
            gemini_api_key="TEST-GEMINI",
            openai_api_key="TEST-OPENAI",
            anthropic_api_key="TEST-ANTHROPIC",
        )
    )


def test_provider_status_and_local_metadata_do_not_import_sdk(client, monkeypatch):
    def unexpected_import(*args):
        raise AssertionError("Inference SDK must not initialize on the administration page")

    monkeypatch.setattr("backend.app.integrations.litellm.client.importlib.import_module", unexpected_import)
    providers = client.catalog.providers()
    assert [p["id"] for p in providers] == ["openai", "gemini", "anthropic"]
    assert all(p["credential_configured"] for p in providers)
    assert providers[1]["registered_aliases"] == ["legacy-audio"]
    assert client.discover()["models"][0]["audio_eligible"]
    assert "TEST-" not in json.dumps(providers)
    assert client._sdk is None


@pytest.mark.parametrize("provider", ["openai", "gemini", "anthropic"])
def test_provider_credentials_pagination_and_caching(client, provider):
    requests = []

    def handle(request):
        requests.append(request)
        if provider == "gemini":
            assert request.headers["x-goog-api-key"] == "TEST-GEMINI"
            assert "key" not in request.url.params
            if not request.url.params.get("pageToken"):
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {"name": "models/gemini-4-hydrogen", "displayName": "Gemini Audio"},
                        ],
                        "nextPageToken": "second",
                    },
                )
            return httpx.Response(200, json={"models": [{"name": "models/gemini-2.5-flash"}]})
        if provider == "anthropic":
            assert request.headers["x-api-key"] == "TEST-ANTHROPIC"
            assert request.headers["anthropic-version"] == "2023-06-01"
            if not request.url.params.get("after_id"):
                return httpx.Response(
                    200,
                    json={
                        "data": [{"id": "claude-sonnet-4-5"}],
                        "has_more": True,
                        "last_id": "claude-sonnet-4-5",
                    },
                )
            return httpx.Response(200, json={"data": [{"id": "claude-opus-4-5"}], "has_more": False})
        assert request.headers["Authorization"] == "Bearer TEST-OPENAI"
        return httpx.Response(200, json={"data": [{"id": "gpt-4.1"}, {"id": "text-embedding-3-small"}]})

    catalog = ProviderCatalog(client, httpx.MockTransport(handle))
    first = catalog.models(provider)
    assert not first["error"]
    assert len(first["models"]) == 2
    assert all(m["provider"] == provider for m in first["models"])
    assert any(m["reasoning_eligible"] for m in first["models"])
    if provider == "gemini":
        assert any(m["alias"] == "legacy-audio" and m["audio_eligible"] for m in first["models"])
    if provider == "openai":
        assert not next(m for m in first["models"] if m["model"].endswith("text-embedding-3-small"))[
            "reasoning_eligible"
        ]
    count = len(requests)
    assert catalog.models(provider) == first
    assert len(requests) == count
    catalog.models(provider, refresh=True)
    assert len(requests) == 2 * count
    assert "TEST-" not in json.dumps(first)
    assert client._sdk is None


def test_missing_key_does_not_call_provider_and_rotation_invalidates_cache(client):
    calls = []
    catalog = ProviderCatalog(
        client,
        httpx.MockTransport(
            lambda request: calls.append(request) or httpx.Response(200, json={"data": [{"id": "gpt-4.1"}]})
        ),
    )
    client.settings.openai_api_key = ""
    assert not catalog.models("openai")["models"]
    assert not calls
    client.settings.openai_api_key = "TEST-FIRST"
    catalog.models("openai")
    client.settings.openai_api_key = "TEST-ROTATED"
    catalog.models("openai")
    assert len(calls) == 2
    assert calls[-1].headers["Authorization"] == "Bearer TEST-ROTATED"


def test_outage_preserves_cached_models_and_redacts_errors(client):
    def handle(request):
        if failing[0]:
            raise httpx.ConnectError("TEST-SECRET from URL/headers", request=request)
        return httpx.Response(200, json={"data": [{"id": "gpt-4.1"}]})

    failing = [False]
    catalog = ProviderCatalog(client, httpx.MockTransport(handle))
    first = catalog.models("openai")
    failing[0] = True
    failed = catalog.models("openai", refresh=True)
    assert failed["models"] == first["models"]
    assert failed["error"] and "TEST-SECRET" not in json.dumps(failed)
    assert catalog.models("gemini")["models"][0]["alias"] == "legacy-audio"


def test_successful_empty_list_does_not_offer_registered_models(client):
    catalog = ProviderCatalog(
        client, httpx.MockTransport(lambda request: httpx.Response(200, json={"models": []}))
    )
    assert catalog.models("gemini")["models"] == []


def test_dynamic_model_resolves_after_restart_without_catalog_network(client):
    assert client.require_model("anthropic/claude-sonnet-4-5", "pass2")["reasoning_eligible"]
    assert client.options("anthropic/claude-sonnet-4-5")["api_key"] == "TEST-ANTHROPIC"
    assert client.require_model("gemini/gemini-2.5-flash", "pass1")["audio_eligible"]
    with pytest.raises(LLMError):
        client.require_model("anthropic/claude-sonnet-4-5", "pass1")
    with pytest.raises(LLMError):
        client.require_model("openai/text-embedding-3-small", "pass2")
    with pytest.raises(LLMError):
        client.require_model("unknown/model", "pass2")


def test_production_credentials_reload_dotenv_after_cached_empty_settings(tmp_path, monkeypatch):
    registry = tmp_path / "models.yaml"
    registry.write_text("audio:\n  model: gemini/test\n  api_key_env: GEMINI_API_KEY\n", encoding="utf-8")
    monkeypatch.setattr("backend.app.integrations.litellm.client.ROOT", tmp_path)
    monkeypatch.setattr(
        "backend.app.integrations.litellm.client.get_settings",
        lambda: Settings(_env_file=None, model_config_file=str(registry)),
    )
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = LLMClient()
    entry = {"api_key_env": "OPENAI_API_KEY"}
    assert client.credential(entry) == ""
    (tmp_path / ".env").write_text("OPENAI_API_KEY=TEST-ADDED-LATER\n", encoding="utf-8")
    assert client.credential(entry) == "TEST-ADDED-LATER"
    assert next(p for p in client.catalog.providers() if p["id"] == "openai")["credential_configured"]
    assert client.options("openai/gpt-4.1")["api_key"] == "TEST-ADDED-LATER"
    monkeypatch.setenv("OPENAI_API_KEY", "TEST-ENVIRONMENT-OVERRIDE")
    assert client.credential(entry) == "TEST-ENVIRONMENT-OVERRIDE"
    monkeypatch.delenv("OPENAI_API_KEY")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=\n", encoding="utf-8")
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        client.options("openai/gpt-4.1")

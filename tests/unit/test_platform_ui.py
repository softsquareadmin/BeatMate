import copy

import pytest
from streamlit.testing.v1 import AppTest

from frontend.services import api


@pytest.fixture
def platform_api(monkeypatch):
    settings = {
        "audio_model": "legacy-audio",
        "reasoning_model": "anthropic/claude-sonnet-4-5",
        "max_retries": 2,
        "retention_days": 90,
    }
    providers = [
        {"id": "openai", "display_name": "OpenAI", "credential_configured": True},
        {
            "id": "gemini",
            "display_name": "Gemini",
            "credential_configured": True,
            "registered_aliases": ["legacy-audio"],
        },
        {"id": "anthropic", "display_name": "Claude", "credential_configured": True},
    ]
    models = {
        provider: [
            {
                "alias": alias,
                "display_name": alias,
                "provider": provider,
                "credential_configured": True,
                "audio_eligible": provider == "gemini",
                "reasoning_eligible": True,
                "reasoning_efforts": ["low", "medium", "high"] if provider != "openai" else [],
            }
            for alias in aliases
        ]
        for provider, aliases in {
            "gemini": ["legacy-audio", "gemini/gemini-2.5-flash"],
            "openai": ["openai/gpt-4.1", "openai/gpt-4.1-mini"],
            "anthropic": ["anthropic/claude-sonnet-4-5"],
        }.items()
    }
    calls, saves = [], []

    def get(path, params=None, **kwargs):
        calls.append((path, params))
        if path == "/platform/settings":
            return copy.deepcopy(settings)
        if path == "/platform/providers":
            return copy.deepcopy(providers)
        if path == "/platform/models":
            assert params and params["provider"]  # Never trigger the old global discovery.
            return {"models": copy.deepcopy(models[params["provider"]]), "error": None}
        raise AssertionError(path)

    def put(path, json):
        assert path in {"/platform/settings", "/platform/data-settings"}
        saves.append(copy.deepcopy(json))
        settings.update(json)
        return json

    monkeypatch.setattr(api, "get", get)
    monkeypatch.setattr(api, "put", put)
    return settings, providers, calls, saves


def page():
    app = AppTest.from_string("from frontend.views.platform import render\nrender()").run()
    assert not app.exception
    return app


def test_provider_switch_updates_models_and_defaults_survive_new_session(platform_api):
    settings, _, calls, saves = platform_api
    app = page()
    assert not any(item.label == "Maximum Retries" for item in app.number_input)
    assert app.selectbox(key="platform_audio_provider").value == "gemini"
    assert app.selectbox(key="platform_reasoning_provider").value == "anthropic"
    assert not app.expander
    app.selectbox(key="platform_reasoning_provider").set_value("openai").run()
    assert not app.exception
    assert app.selectbox(key="platform_reasoning_model:openai").options == [
        "openai/gpt-4.1",
        "openai/gpt-4.1-mini",
    ]
    assert not saves
    app.selectbox(key="platform_reasoning_model:openai").set_value("openai/gpt-4.1-mini").run()
    app.selectbox(key="platform_audio_model:gemini").set_value("gemini/gemini-2.5-flash").run()
    app.number_input(key="platform_retention_days").set_value(120).run()
    next(b for b in app.button if b.label == "Save settings").click().run()
    assert not app.exception
    assert saves == [
        {
            "audio_model": "gemini/gemini-2.5-flash",
            "reasoning_model": "openai/gpt-4.1-mini",
            "retention_days": 120,
        }
    ]
    reopened = page()
    assert reopened.selectbox(key="platform_reasoning_provider").value == "openai"
    assert reopened.selectbox(key="platform_reasoning_model:openai").value == settings["reasoning_model"]
    assert reopened.selectbox(key="platform_audio_model:gemini").value == settings["audio_model"]


def test_incompatible_audio_provider_blocks_save(platform_api):
    app = page()
    app.selectbox(key="platform_audio_provider").set_value("anthropic").run()
    assert not app.exception
    assert app.selectbox(key="platform_audio_model:anthropic").disabled
    assert next(b for b in app.button if b.label == "Save settings").disabled
    assert platform_api[-1] == []


def test_refresh_requests_each_selected_provider_once(platform_api):
    settings, _, calls, _ = platform_api
    settings["reasoning_model"] = "legacy-audio"
    app = page()
    assert len([c for c in calls if c[0] == "/platform/models"]) == 1
    calls.clear()
    next(b for b in app.button if b.label == "Refresh Models").click().run()
    assert not app.exception
    assert [params for path, params in calls if path == "/platform/models"] == [
        {"provider": "gemini", "refresh": True}
    ]


def test_missing_key_and_unavailable_default_are_actionable(platform_api, monkeypatch):
    settings, providers, _, saves = platform_api
    providers[2]["credential_configured"] = False
    settings["audio_model"] = "gemini/removed-model"
    original_get = api.get

    def get(path, params=None, **kwargs):
        if path == "/platform/models" and params["provider"] == "anthropic":
            return {"models": [], "error": "Set ANTHROPIC_API_KEY in .env to load Claude models."}
        return original_get(path, params=params, **kwargs)

    monkeypatch.setattr(api, "get", get)
    app = page()
    assert any("ANTHROPIC_API_KEY" in warning.value for warning in app.warning)
    assert any("saved model is unavailable" in warning.value for warning in app.warning)
    assert next(b for b in app.button if b.label == "Save settings").disabled
    assert not saves


def test_efforts_save_independently_and_reset_for_unsupported_model(platform_api):
    settings, _, _, saves = platform_api
    app = page()
    app.selectbox(key="platform_audio_effort:legacy-audio").set_value("low").run()
    app.selectbox(key="platform_reasoning_effort:anthropic/claude-sonnet-4-5").set_value("high").run()
    next(b for b in app.button if b.label == "Save settings").click().run()
    assert not app.exception
    assert saves[-1]["audio_reasoning_effort"] == "low"
    assert saves[-1]["reasoning_effort"] == "high"
    reopened = page()
    assert reopened.selectbox(key="platform_audio_effort:legacy-audio").value == "low"
    assert reopened.selectbox(key="platform_reasoning_effort:anthropic/claude-sonnet-4-5").value == "high"
    reopened.selectbox(key="platform_reasoning_provider").set_value("openai").run()
    reopened.selectbox(key="platform_reasoning_model:openai").set_value("openai/gpt-4.1").run()
    effort = reopened.selectbox(key="platform_reasoning_effort:openai/gpt-4.1")
    assert effort.disabled and effort.value is None
    next(b for b in reopened.button if b.label == "Save settings").click().run()
    assert not reopened.exception
    assert "reasoning_effort" not in saves[-1]


def test_data_preferences_save_immediately_without_valid_models(platform_api):
    settings, _, _, saves = platform_api
    app = page()
    assert app.checkbox(key="platform_demo_mode").value is True
    assert app.selectbox(key="platform_analytics_data_source").value == "Demo data"
    app.selectbox(key="platform_audio_provider").set_value("anthropic").run()
    assert next(b for b in app.button if b.label == "Save settings").disabled
    app.checkbox(key="platform_demo_mode").uncheck().run()
    assert not app.exception
    assert saves[-1] == {"demo_mode": False, "analytics_data_source": "Demo data"}
    app.selectbox(key="platform_analytics_data_source").set_value("Live data").run()
    assert not app.exception
    assert saves[-1] == {"demo_mode": False, "analytics_data_source": "Live data"}
    assert settings["audio_model"] == "legacy-audio"
    reopened = page()
    assert reopened.checkbox(key="platform_demo_mode").value is False
    assert reopened.selectbox(key="platform_analytics_data_source").value == "Live data"

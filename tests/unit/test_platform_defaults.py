from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.core.settings import Settings
from backend.app.integrations.litellm.client import LLMClient, LLMError
from backend.app.models.entities import ConfigVersion, PlatformRow
from backend.app.services import sessions
from frontend.services import api


def test_saved_defaults_are_used_by_subsequent_runs_and_old_runs_keep_their_snapshot(monkeypatch, config):
    class Database:
        row = None

        def get(self, model, key):
            assert model == PlatformRow
            return self.row

        def add(self, row):
            if isinstance(row, PlatformRow):
                self.row = row
            else:
                row.id = uuid4()

        def scalar(self, statement):
            if statement.column_descriptions[0]["entity"] == PlatformRow:
                return self.row
            return ConfigVersion(version=1, definition=config.model_dump(mode="json"))

        def flush(self):
            pass

        def commit(self):
            pass

    db = Database()

    @contextmanager
    def connection():
        yield db

    # Real model resolution and validation; no provider calls or production database.
    client = LLMClient(
        Settings(
            _env_file=None,
            gemini_api_key="TEST-GEMINI",
            openai_api_key="TEST-OPENAI",
            anthropic_api_key="TEST-ANTHROPIC",
        )
    )
    monkeypatch.setattr(api, "_db", connection)
    monkeypatch.setattr(api, "llm", client)
    monkeypatch.setattr(sessions, "owned", lambda *args: SimpleNamespace(id=uuid4(), published_version=1))
    monkeypatch.setattr(sessions, "snapshot", lambda *args: {})
    defaults = {
        "audio_model": "gemini/gemini-2.5-flash",
        "reasoning_model": "anthropic/claude-sonnet-4-5",
        "audio_reasoning_effort": "low",
        "reasoning_effort": "high",
        "max_retries": 3,
        "retention_days": 120,
        "demo_mode": True,
        "analytics_data_source": "Demo data",
    }
    saved = api.put("/platform/settings", json=defaults)
    assert saved["max_retries"] == 0
    defaults = {**defaults, "max_retries": 0}
    assert saved == defaults
    assert api.get("/platform/settings") == defaults
    assert db.row.settings == defaults  # Contains IDs and settings only, never credentials.
    session = SimpleNamespace(id=uuid4(), recording_date=sessions.utcnow(), territory="")
    first, first_job = sessions.new_run(db, session, uuid4())
    assert first.settings_snapshot == defaults
    assert first.model_alias == defaults["reasoning_model"]
    assert first_job.max_attempts == 1
    updated = {**defaults, "reasoning_model": "openai/gpt-4.1"}
    updated.pop("reasoning_effort")
    api.put("/platform/settings", json=updated)
    second, _ = sessions.new_run(db, session, uuid4(), allow_draft=False)
    assert second.settings_snapshot == updated
    assert first.settings_snapshot == defaults


def test_invalid_defaults_never_open_database(monkeypatch):
    class MissingCredentials:
        def require_model(self, model, stage):
            return {}

        def options(self, model):
            raise LLMError("Set GEMINI_API_KEY before processing recordings")

    def unexpected_database():
        raise AssertionError("Do not persist invalid defaults")

    monkeypatch.setattr(api, "llm", MissingCredentials())
    monkeypatch.setattr(api, "_db", unexpected_database)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        api.put("/platform/settings", json={"audio_model": "audio", "reasoning_model": "reasoning"})


def test_unsupported_effort_never_opens_database(monkeypatch):
    from backend.app.core.errors import AppError

    client = LLMClient(Settings(_env_file=None, gemini_api_key="TEST-GEMINI", openai_api_key="TEST-OPENAI"))
    monkeypatch.setattr(api, "llm", client)
    monkeypatch.setattr(api, "_db", lambda: pytest.fail("Invalid effort must not be persisted"))
    with pytest.raises(AppError, match="does not support reasoning effort"):
        api.put("/platform/settings", json={
            "audio_model": "gemini/gemini-2.5-flash", "reasoning_model": "openai/gpt-4.1",
            "reasoning_effort": "high",
        })

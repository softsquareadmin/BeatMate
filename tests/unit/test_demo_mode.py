import pytest

from backend.app.core.settings import Settings
from backend.app.schemas.configuration import PlatformDataSettings


def test_data_preferences_default_to_demo():
    defaults = PlatformDataSettings()
    assert defaults.demo_mode is True
    assert defaults.analytics_data_source == "Demo data"


@pytest.mark.parametrize("value", ["true", "false"])
def test_demo_mode_no_longer_comes_from_environment(monkeypatch, value):
    monkeypatch.setenv("DEMO_MODE", value)
    assert "demo_mode" not in Settings.model_fields
    assert PlatformDataSettings().demo_mode is True

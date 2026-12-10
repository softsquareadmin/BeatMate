import copy

import pytest
from streamlit.testing.v1 import AppTest

from frontend.services import api
from frontend.views.configurations import TABS, section_issues


@pytest.fixture
def editor_api(monkeypatch, config):
    row = {"id": "config-one", "name": config.name,
           "definition": config.model_dump(mode="json"), "revision": 0}
    saved = []

    def get(path, **kwargs):
        assert path == "/configurations"
        return [copy.deepcopy(row)]

    def put(path, **kwargs):
        saved.append(copy.deepcopy(kwargs["json"]))
        row.update(definition=copy.deepcopy(kwargs["json"]["definition"]), revision=row["revision"] + 1)
        return copy.deepcopy(row)

    monkeypatch.setattr(api, "get", get)
    monkeypatch.setattr(api, "put", put)
    return row, saved


def editor_app():
    return AppTest.from_string("from frontend.views.configurations import render\nrender()", default_timeout=20)


def test_new_configuration_requires_all_sections_and_navigation_keeps_edits(editor_api):
    _, saved = editor_api
    app = editor_app().run()
    assert not app.exception
    assert app.button(key="config_previous").disabled
    assert app.button(key="save_footer:config-one").disabled
    app.text_input(key="field:config-one:name").set_value("My configured visit").run()
    app.button(key="config_next").click().run()
    assert app.radio(key="config_tab").value == TABS[1]
    assert app.button(key="save_footer:config-one").disabled
    role = next(w for w in app.text_input if w.label == "Role name")
    role.set_value("Territory Representative").run()
    app.button(key="config_next").click().run()
    assert app.radio(key="config_tab").value == TABS[2]
    assert app.button(key="config_next").disabled
    assert not app.button(key="save_footer:config-one").disabled
    app.button(key="config_previous").click().run()
    assert next(w for w in app.text_input if w.label == "Role name").value == "Territory Representative"
    app.button(key="config_previous").click().run()
    assert app.text_input(key="field:config-one:name").value == "My configured visit"
    app.button(key="save_footer:config-one").click().run()
    assert not app.exception
    assert saved[0]["definition"]["name"] == "My configured visit"
    assert saved[0]["definition"]["roles"][0]["name"] == "Territory Representative"
    assert not app.session_state["editor:config-one"]["is_new"]
    assert app.button(key="save_footer:config-one").disabled


def test_invalid_new_configuration_stays_disabled_until_corrected(editor_api):
    app = editor_app().run()
    app.radio(key="config_tab").set_value(TABS[1]).run()
    role = next(w for w in app.text_input if w.label == "Role name")
    role.set_value(" ").run()
    app.button(key="config_next").click().run()
    assert app.button(key="save_footer:config-one").disabled
    app.button(key="config_previous").click().run()
    role = next(w for w in app.text_input if w.label == "Role name")
    role.set_value("Territory Representative").run()
    assert not app.button(key="save_footer:config-one").disabled
    app.button(key="config_next").click().run()
    weight = next(w for w in app.number_input if w.label == "Weight (%)")
    original = weight.value
    weight.set_value(original - 1).run()
    assert app.button(key="save_footer:config-one").disabled
    next(w for w in app.number_input if w.label == "Weight (%)").set_value(original).run()
    assert not app.button(key="save_footer:config-one").disabled


def test_existing_configuration_can_save_without_reviewing_all_sections(editor_api):
    row, _ = editor_api
    row["revision"] = 1
    app = editor_app().run()
    assert not app.exception
    assert app.button(key="save_footer:config-one").disabled
    app.text_input(key="field:config-one:name").set_value("Updated visit").run()
    assert not app.button(key="save_footer:config-one").disabled


@pytest.mark.parametrize("revision", [0, 1])
def test_no_changes_or_reverted_edits_keep_save_disabled(editor_api, revision):
    row, saved = editor_api
    row["revision"] = revision
    app = editor_app().run()
    original = app.text_input(key="field:config-one:name").value
    for tab in TABS:
        app.radio(key="config_tab").set_value(tab).run()
    assert app.button(key="save_footer:config-one").disabled
    app.radio(key="config_tab").set_value(TABS[0]).run()
    app.text_input(key="field:config-one:name").set_value("Changed visit").run()
    assert not app.button(key="save_footer:config-one").disabled
    app.text_input(key="field:config-one:name").set_value(original).run()
    assert app.button(key="save_footer:config-one").disabled
    assert not saved


@pytest.mark.parametrize("field,tab", [("objective", TABS[0]), ("roles", TABS[1]), ("criteria", TABS[2])])
def test_missing_section_fields_prevent_completion(config, field, tab):
    draft = config.model_dump(mode="json")
    draft[field] = [] if field in {"roles", "criteria"} else " "
    assert tab in section_issues(draft)


def test_empty_rubric_description_prevents_completion(config):
    draft = config.model_dump(mode="json")
    draft["criteria"][0]["rubric"][0]["description"] = " "
    assert TABS[2] in section_issues(draft)

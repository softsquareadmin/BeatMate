import copy
import threading

import pytest
from streamlit.testing.v1 import AppTest

from frontend.services import api


def test_recent_usage_buttons_open_their_session_without_eager_usage_fetch(monkeypatch):
    rows = [
        {"id": sid, "name": "Session " + sid, "salesperson": "Rep", "store": "Store",
         "configuration_name": "Visit", "recording_date": "2026-12-03T12:00:00+05:30",
         "duration_seconds": 133, "status": "completed", "is_test": False,
         "latest_successful_run": {"overall_score": 52.5}}
        for sid in ("first", "second")
    ]
    paths = []

    def get(path, **kwargs):
        paths.append(path)
        if path == "/sessions":
            return copy.deepcopy(rows)
        if path.endswith("/runs"):
            return []
        if path.endswith("/usage"):
            return [{"run_id": "second-run", "input_tokens": 123, "cost": None}]
        return copy.deepcopy(rows[0])

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string("from frontend.views.recent import render\nrender()").run()
    assert not app.exception
    assert not any(path.endswith("/usage") for path in paths)
    assert len([button for button in app.button if button.label == "AI usage"]) == 2
    assert not any(item.label in {"Reanalyze recording", "AI usage & processing details"} for item in app.expander)
    headers = [item.value for item in app.markdown if "bm-session-header" in item.value]
    assert len(headers) == 8
    assert not any(f">{label}</div>" in value for label in ("Session", "Visit outcome", "Test") for value in headers)
    app.button(key="recent_usage:second").click().run()
    assert not app.exception
    assert len(app.get("dialog")) == 1
    assert paths[-1] == "/sessions/second/usage"
    assert app.session_state["selected_session"] == "first"
    assert app.dataframe[0].value.iloc[0]["run_id"] == "second-run"
    app.button(key="close_usage:second").click().run()
    assert not app.exception
    assert not app.get("dialog")
    assert paths.count("/sessions/second/usage") == 1


def test_recent_rows_open_reports_and_filters_clear_stale_selection(monkeypatch):
    from frontend.views import recent

    rows = [
        {"id": sid, "name": "Session " + sid, "salesperson": "Rep", "store": "Store",
         "configuration_name": "Visit", "recording_date": "2026-12-03T12:00:00+05:30",
         "duration_seconds": 133, "status": "completed", "latest_successful_run": {"overall_score": 52.5}}
        for sid in ("first", "second")
    ]
    reports = []

    def get(path, **kwargs):
        if path == "/sessions":
            query = kwargs["params"]["q"]
            return [row for row in rows if query.lower() in row["name"].lower()]
        if path.endswith("/runs"):
            return [{"id": "run-" + path.split("/")[2], "status": "completed",
                     "created_at": "2026-12-03T12:00:00", "config_snapshot": {"name": "Visit"}}]
        return next(row for row in rows if row["id"] == path.split("/")[2])

    monkeypatch.setattr(api, "get", get)
    monkeypatch.setattr(recent, "render_report", lambda sid, rid: reports.append((sid, rid)))
    app = AppTest.from_string("from frontend.views.recent import render\nrender()").run()
    assert not app.exception
    assert not any(widget.label == "Open session" for widget in app.selectbox)
    assert reports[-1] == ("first", "run-first")
    app.button(key="recent_open:second").click().run()
    assert not app.exception
    assert app.session_state["selected_session"] == "second"
    assert reports[-1] == ("second", "run-second")
    app.text_input[0].set_value("first").run()
    assert app.session_state["selected_session"] == "first"
    assert reports[-1] == ("first", "run-first")
    shown_reports = len(reports)
    app.text_input[0].set_value("no match").run()
    assert "selected_session" not in app.session_state
    assert len(reports) == shown_reports
    assert not app.exception


def test_recent_refresh_clears_report_caches_and_preserves_row_selection(monkeypatch):
    row = {"id": "first", "name": "Session first", "salesperson": "Rep", "store": "Store",
           "configuration_name": "Visit", "recording_date": "2026-12-03T12:00:00+05:30",
           "duration_seconds": 133, "status": "queued"}

    def get(path, **kwargs):
        if path == "/sessions":
            return [row]
        return [] if path.endswith("/runs") else row

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string("from frontend.views.recent import render\nrender()").run()
    for key in ("report_payload:first", "conversation_payload:first", "first:pdf_bytes"):
        app.session_state[key] = "cached"
    next(button for button in app.button if button.label == "Refresh sessions").click().run()
    assert not app.exception
    assert app.session_state["selected_session"] == "first"
    assert "report_payload:first" not in app.session_state
    assert "conversation_payload:first" not in app.session_state
    assert "first:pdf_bytes" not in app.session_state


@pytest.fixture
def ui_api(monkeypatch, config):
    """TEST MODE API transport for UI interaction tests; no production fallback."""
    original_start = threading.Thread.start

    def start_test_thread(thread, *args, **kwargs):
        # The single-process app starts a worker; UI fixtures must not claim real jobs.
        if thread.name != "beatmate-worker":
            return original_start(thread, *args, **kwargs)

    monkeypatch.setattr(threading.Thread, "start", start_test_thread)
    row = {
        "id": "20000000-0000-0000-0000-000000000001",
        "name": config.name,
        "definition": config.model_dump(),
        "revision": 0,
        "published_version": 0,
    }
    saved = []

    def get(path, **kwargs):
        if path == "/configurations":
            return [copy.deepcopy(row)]
        if path.endswith("/versions"):
            return []
        if path == "/knowledge/company":
            return {
                "name": "TEST MODE company",
                "industry": "FMCG",
                "business_type": "Manufacturer",
                "aliases": [],
                "context": "Test only",
                "report_language": "English",
            }
        if path.endswith("/csv/export"):
            return b"name,brand\n"
        if path in ("/knowledge/products", "/knowledge/schemes", "/sessions", "/visits"):
            return []
        if path == "/platform/models":
            return {
                "connected": True,
                "models": [
                    {
                        "alias": "test-audio",
                        "display_name": "TEST MODE Audio",
                        "provider": "test",
                        "audio_eligible": True,
                        "reasoning_eligible": True,
                        "metadata_source": "test",
                    }
                ],
            }
        if path == "/platform/settings":
            return {
                "audio_model": "test-audio",
                "reasoning_model": "test-audio",
                "max_retries": 2,
                "supplementary_audio_verification": False,
                "retention_days": 90,
            }
        raise AssertionError("Unexpected test API path " + path)

    def put(path, **kwargs):
        saved.append((path, copy.deepcopy(kwargs["json"])))
        if "definition" in kwargs["json"]:
            row["definition"] = copy.deepcopy(kwargs["json"]["definition"])
            row["revision"] += 1
            return copy.deepcopy(row)
        return kwargs["json"]

    monkeypatch.setattr(api, "get", get)
    monkeypatch.setattr(api, "put", put)
    monkeypatch.setattr(api, "post", lambda path, **kwargs: {"valid": True, "issues": []})
    return saved


def assert_clean(app):
    assert not app.exception, [exception.message for exception in app.exception]


def test_all_navigation_pages_render(ui_api):
    app = AppTest.from_file("frontend/app.py").run()
    assert_clean(app)
    assert app.radio(key="navigation").value == "Home"
    app.radio(key="navigation").set_value("Upload Recording").run()
    assert app.button[0].disabled  # no recording or visit fields
    assert not app.checkbox
    assert not app.expander
    for page in [
        "Configurations",
        "Business Knowledge",
        "Platform Administration",
        "Recent Sessions",
        "Live Session",
        "Shelf Photo",
    ]:
        app.radio(key="navigation").set_value(page).run(timeout=10)
        assert_clean(app)


def test_configuration_tabs_and_draft_save(ui_api):
    app = AppTest.from_file("frontend/app.py").run()
    app.radio(key="navigation").set_value("Configurations").run()
    assert_clean(app)
    name = next(widget for widget in app.text_input if widget.label == "Configuration name")
    name.set_value("My custom sales visit").run()
    next(button for button in app.button if button.label == "Save configuration").click().run()
    assert_clean(app)
    assert ui_api[-1][1]["definition"]["name"] == "My custom sales visit"
    for tab in [
        "Conversation Roles",
        "Evaluation & Scoring",
    ]:
        app.radio(key="config_tab").set_value(tab).run(timeout=20)
        assert_clean(app)
    assert "Analysis Modules" not in app.radio(key="config_tab").options
    assert "Categories" not in app.radio(key="config_tab").options
    assert not any("category" in button.label.lower() for button in app.button)
    assert not app.toggle
    assert not any(widget.label == "Applicability condition" for widget in app.text_area)
    assert any(widget.label == "Evaluation instructions" for widget in app.text_area)
    assert not any("Report preferences" in widget.label for widget in app.selectbox)


def test_criterion_cross_removes_only_selected_criterion(ui_api, config):
    app = AppTest.from_file("frontend/app.py").run()
    app.radio(key="navigation").set_value("Configurations").run()
    app.radio(key="config_tab").set_value("Evaluation & Scoring").run()
    config_id = "20000000-0000-0000-0000-000000000001"
    removed = config.criteria[0]
    app.button(key=f"field:{config_id}:criterion:{removed.id}remove").click().run()
    assert_clean(app)
    assert any("Weights total 85%" in element.value for element in app.markdown)
    assert not any(button.label == "Remove criterion" for button in app.button)
    next(button for button in app.button if button.label == "Save configuration").click().run()
    remaining = ui_api[-1][1]["definition"]["criteria"]
    assert [row["id"] for row in remaining] == [criterion.id for criterion in config.criteria[1:]]


def test_knowledge_sections_render(ui_api):
    app = AppTest.from_file("frontend/app.py").run()
    app.radio(key="navigation").set_value("Business Knowledge").run()
    for label in ["Products & Brands", "Schemes & Promotions", "Company Profile"]:
        next(button for button in app.button if button.label == label).click().run()
        assert_clean(app)


def test_populated_products_and_row_actions(ui_api, monkeypatch):
    original_get = api.get
    product = {
        "id": "test-product",
        "name": "Maida",
        "data": {
            "sku": "",
            "name": "Maida",
            "brand": "Naga",
            "packs": ["500g", "1kg"],
            "aliases": ["Maida Maavu"],
            "benefits": "",
        },
    }
    monkeypatch.setattr(
        api,
        "get",
        lambda path, **kwargs: [product] if path == "/knowledge/products" else original_get(path, **kwargs),
    )
    app = AppTest.from_file("frontend/app.py").run()
    app.radio(key="navigation").set_value("Business Knowledge").run()
    next(button for button in app.button if button.label == "Products & Brands").click().run()
    assert_clean(app)
    app.button(key="edit_product:test-product").click().run()
    assert_clean(app)
    assert next(widget for widget in app.text_input if widget.label == "Product name").value == "Maida"
    app.button(key="delete_product:test-product").click().run()
    assert_clean(app)
    assert any(button.label == "Delete permanently" for button in app.button)


def test_schemes_have_row_edit_and_delete_actions(ui_api, monkeypatch):
    original_get = api.get
    rows = [
        {
            "id": "scheme-" + name,
            "name": name,
            "data": {
                "name": name, "product": "Rava", "scheme_type": "Discount", "terms": "5% off",
                "start_date": "2026-12-01", "end_date": "2026-12-31", "territory": "Chennai",
                "eligibility": "All retailers",
                "outlet_type": "Grocery stores",
            },
        }
        for name in ("First offer", "Second offer")
    ]
    monkeypatch.setattr(api, "get", lambda path, **kwargs: rows if path == "/knowledge/schemes" else original_get(path, **kwargs))
    app = AppTest.from_string(
        "from frontend.views.knowledge import catalogue\ncatalogue('schemes')", default_timeout=30
    ).run()
    assert_clean(app)
    assert not any(widget.label == "Select record to edit or remove" for widget in app.selectbox)
    app.button(key="edit_scheme:scheme-Second offer").click().run()
    assert_clean(app)
    assert next(widget for widget in app.text_input if widget.label == "Outlet type (blank for all)").value == "Grocery stores"
    assert next(widget for widget in app.text_input if widget.label == "Scheme name").value == "Second offer"
    app.button(key="delete_scheme:scheme-First offer").click().run()
    assert_clean(app)
    assert any("First offer" in item.value and "Delete" in item.value for item in app.markdown)
    assert any(button.label == "Delete permanently" for button in app.button)


def test_scheme_selection_uses_any_rows_delete_for_selected_schemes(monkeypatch):
    from frontend.views import knowledge

    rows = [
        {"id": key, "name": key.title(), "data": {"name": key.title(), "outlet_type": "Grocery stores"}}
        for key in ("first", "second", "third")
    ]
    requests = []
    monkeypatch.setattr(
        knowledge, "delete_dialog",
        lambda kind, row, selected_rows=None: requests.append((kind, row, selected_rows)),
    )
    app = AppTest.from_string(
        "import streamlit as st\nfrom frontend.views.knowledge import catalogue_table\n"
        "catalogue_table(st.session_state['rows'], 'schemes')"
    )
    app.session_state["rows"] = rows
    app.run()
    assert_clean(app)
    labels = [item.value for item in app.markdown if item.value in {
        "name", "product", "scheme_type", "terms", "start_date", "end_date", "outlet_type", "actions",
        "territory", "eligibility",
    }]
    assert labels == ["name", "product", "scheme_type", "terms", "start_date", "end_date", "outlet_type", "actions"]
    assert len(app.checkbox) == 3
    app.checkbox(key="select_scheme:first").check().run()
    app.checkbox(key="select_scheme:third").check().run()
    assert not requests
    app.button(key="delete_scheme:second").click().run()
    assert_clean(app)
    assert requests[-1][0] == "schemes" and requests[-1][1]["id"] == "second"
    assert [row["id"] for row in requests[-1][2]] == ["first", "third"]
    app.checkbox(key="select_scheme:first").uncheck().run()
    app.checkbox(key="select_scheme:third").uncheck().run()
    app.button(key="delete_scheme:second").click().run()
    assert requests[-1][2] == []


def test_scheme_bulk_deletion_requires_confirmation_and_sends_only_selected_ids(monkeypatch):
    requests = []
    monkeypatch.setattr(api, "post", lambda path, **kwargs: requests.append((path, kwargs["json"])))
    app = AppTest.from_string(
        "from frontend.views.knowledge import delete_dialog\n"
        "delete_dialog('schemes', {'id':'second','name':'Second'}, "
        "selected_rows=[{'id':'first','name':'First'}, {'id':'third','name':'Third'}])"
    ).run()
    assert_clean(app)
    assert not requests
    assert any("2 selected schemes" in item.value for item in app.markdown)
    app.button[0].click().run()
    assert_clean(app)
    assert requests == [("/knowledge/schemes/bulk-delete", {"ids": ["first", "third"]})]


def test_audio_test_dialog_uses_separate_upload_state_and_saves_changes(ui_api):
    app = AppTest.from_file("frontend/app.py").run()
    app.radio(key="navigation").set_value("Upload Recording").run()
    main_key = app.session_state["upload_key:main"]
    app.radio(key="navigation").set_value("Configurations").run()
    name = next(widget for widget in app.text_input if widget.label == "Configuration name")
    name.set_value("Unsaved change").run()
    next(button for button in app.button if button.label == "Test").click().run()
    assert_clean(app)
    assert ui_api[-1][1]["definition"]["name"] == "Unsaved change"
    assert not any(widget.label in ("Salesperson name", "Store name") for widget in app.text_input)
    assert not app.date_input
    assert next(button for button in app.button if button.label == "Generate report").disabled
    assert app.session_state["upload_key:test:20000000-0000-0000-0000-000000000001"] != main_key


@pytest.mark.parametrize("action", ["Duplicate", "Delete"])
def test_configuration_actions_require_confirmation(ui_api, monkeypatch, action):
    requests = []
    monkeypatch.setattr(api, "post", lambda path, **kwargs: requests.append(path) or {"id": "copy"})
    monkeypatch.setattr(api, "delete", lambda path, **kwargs: requests.append(path))
    app = AppTest.from_file("frontend/app.py").run()
    app.radio(key="navigation").set_value("Configurations").run()
    config_id = "20000000-0000-0000-0000-000000000001"
    app.button(key=action.lower() + ":" + config_id).click().run()
    assert_clean(app)
    assert not requests
    # AppTest reruns the full script for dialog events; mount the dialog directly
    # to exercise its confirmation without relying on browser fragment dispatch.
    app = AppTest.from_string(
        "from frontend.views.configurations import configuration_action\n"
        "from frontend.services import api\n"
        f"configuration_action(api.get('/configurations')[0], {action!r})\n"
    ).run()
    next(button for button in app.button if button.label == "Confirm " + action.lower()).click().run()
    assert_clean(app)
    assert requests == [f"/configurations/{config_id}" + ("/duplicate" if action == "Duplicate" else "")]

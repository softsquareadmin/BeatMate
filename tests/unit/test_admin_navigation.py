import threading

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from frontend.components.design import ADMIN_NAV, ADMIN_PAGES, SALES_NAV
from frontend.services import api
from frontend.views import administration, analytics_dashboard, configurations, knowledge, recent, upload


@pytest.fixture
def navigation_pages(monkeypatch):
    calls = []
    original_start = threading.Thread.start

    def start(thread, *args, **kwargs):
        if thread.name != "beatmate-worker":
            return original_start(thread, *args, **kwargs)

    monkeypatch.setattr(threading.Thread, "start", start)

    def unexpected(*args, **kwargs):
        pytest.fail("Navigation must not fetch data or submit a model request for an unselected page")

    monkeypatch.setattr(api, "get", unexpected)
    monkeypatch.setattr(api, "post", unexpected)
    pages = {
        "Analytics": analytics_dashboard, "Business Knowledge": knowledge, "Configurations": configurations,
        "Recent Sessions": recent, "Upload Recording": upload,
        "Platform Administration": administration.platform, "Model Test": administration.reasoning_test,
        "Usage": administration.usage,
    }
    for label, module in pages.items():
        def render(label=label):
            calls.append(label)
            st.markdown("Selected page: " + label)

        monkeypatch.setattr(module, "render", render)
    return calls


def admin_app():
    app = AppTest.from_file("frontend/app.py", default_timeout=10)
    app.session_state["role"] = "admin"
    return app.run()


def test_admin_order_and_lazy_subpages_with_selection_preserved(navigation_pages):
    app = admin_app()
    assert not app.exception
    assert app.radio(key="navigation").options == [
        "Configurations", "Business Knowledge", "Recent Sessions", "Analytics", "Administration",
    ]
    assert app.radio(key="navigation").value == "Configurations"
    assert navigation_pages == ["Configurations"]
    assert not any(r.label == "Administration page" for r in app.radio)
    app.radio(key="navigation").set_value("Administration").run()
    assert not app.exception
    subpage = app.radio(key="administration_page_selector")
    assert subpage.options == ["Platform Administration", "Model Test", "Usage"]
    assert navigation_pages[-1] == "Platform Administration"
    assert "Model Test" not in navigation_pages and "Usage" not in navigation_pages
    app.session_state["reasoning_test_results"] = [{"test_id": "retained-result"}]
    for page in ("Model Test", "Usage", "Model Test"):
        app.radio(key="administration_page_selector").set_value(page).run()
        assert not app.exception
        assert navigation_pages[-1] == page
    app.radio(key="navigation").set_value("Business Knowledge").run()
    app.run()  # Allow Streamlit to clean up hidden widget keys.
    app.radio(key="navigation").set_value("Administration").run()
    assert not app.exception
    assert app.radio(key="administration_page_selector").value == "Model Test"
    assert app.session_state["reasoning_test_results"] == [{"test_id": "retained-result"}]
    for page in ("Configurations", "Recent Sessions", "Analytics"):
        app.radio(key="navigation").set_value(page).run()
        assert not app.exception
        assert navigation_pages[-1] == page


@pytest.mark.parametrize("legacy_page", ADMIN_PAGES)
def test_existing_navigation_state_opens_corresponding_admin_subpage(navigation_pages, legacy_page):
    app = AppTest.from_file("frontend/app.py", default_timeout=10)
    app.session_state["role"] = "admin"
    app.session_state["navigation"] = legacy_page
    app.run()
    assert not app.exception
    assert app.radio(key="navigation").value == "Administration"
    assert app.radio(key="administration_page_selector").value == legacy_page
    assert navigation_pages == [legacy_page]


@pytest.mark.parametrize("role", [None, "sales"])
def test_non_admin_cannot_open_workspace_or_invoke_subpages(navigation_pages, role):
    app = AppTest.from_string("from frontend.views.administration import render\nrender()")
    if role:
        app.session_state["role"] = role
    app.run()
    assert not app.exception
    assert any("Sign in as Admin" in error.value for error in app.error)
    assert not app.radio
    assert not navigation_pages


def test_admin_login_lands_on_configurations_and_signout_clears_admin_state(navigation_pages):
    app = AppTest.from_file("frontend/app.py", default_timeout=10).run()
    assert not app.exception
    assert not app.radio
    app.button(key="btn_admin_login").click().run()
    next(button for button in app.button if button.label == "Login").click().run()
    assert not app.exception
    assert app.session_state["role"] == "admin"
    assert app.radio(key="navigation").value == "Configurations"
    assert navigation_pages == ["Configurations"]
    app.radio(key="navigation").set_value("Administration").run()
    app.radio(key="administration_page_selector").set_value("Usage").run()
    app.button(key="signout_btn").click().run()
    assert not app.exception
    assert "role" not in app.session_state
    assert "administration_page" not in app.session_state
    assert navigation_pages[-1] == "Usage"


def test_sales_navigation_keeps_existing_actions(navigation_pages):
    app = AppTest.from_string(
        "from frontend.components.design import masthead\nmasthead()"
    )
    app.session_state["role"] = "sales"
    app.run()
    assert not app.exception
    assert [b.label for b in app.button if str(b.key).startswith("sales_nav:")] == SALES_NAV
    assert app.button(key="sales_nav:Live Session").disabled
    assert app.button(key="sales_nav:Shelf Photo").disabled
    assert not app.radio
    assert "Administration" not in SALES_NAV
    assert ADMIN_NAV[0] == "Configurations"

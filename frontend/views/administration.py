"""Admin workspace; render only the selected existing subpage."""

import streamlit as st

from frontend.components.design import ADMIN_PAGES
from frontend.views import platform, reasoning_test, usage


def _select_page():
    st.session_state["administration_page"] = st.session_state["administration_page_selector"]


def render():
    if st.session_state.get("role") != "admin":
        st.error("Sign in as Admin to access Administration.")
        return
    current = st.session_state.get("administration_page", ADMIN_PAGES[0])
    if current not in ADMIN_PAGES:
        current = ADMIN_PAGES[0]
    st.session_state["administration_page"] = current
    if st.session_state.get("administration_page_selector") not in ADMIN_PAGES:
        st.session_state["administration_page_selector"] = current
    with st.container(key="administration_navigation"):
        selected = st.radio(
            "Administration page", ADMIN_PAGES, horizontal=True, label_visibility="collapsed",
            key="administration_page_selector", on_change=_select_page,
        )
    pages = {
        "Platform Administration": platform.render,
        "Model Test": reasoning_test.render,
        "Usage": usage.render,
    }
    pages[selected]()

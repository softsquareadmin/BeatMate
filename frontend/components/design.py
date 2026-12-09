import base64
import os
from html import escape
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]

SALES_NAV = [
    "Home",
    "Live Session",
    "Upload Recording",
    "Shelf Photo",
]

ADMIN_NAV = [
    "Configurations",
    "Business Knowledge",
    "Platform Administration",
    "Model Test",
    "Recent Sessions",
    "Analytics",
    "Usage",
]


def apply_theme():
    css = (ROOT / "frontend/styles/theme.css").read_text(encoding="utf-8")
    font = ROOT / "reference/mockup/fonts/cfa51f57-fdec-46f8-9ba8-70f473ea24dc.woff2"
    if font.exists():
        encoded = base64.b64encode(font.read_bytes()).decode()
        css = (
            "@font-face{font-family:Inter;src:url(data:font/woff2;base64,"
            + encoded
            + ") format('woff2');font-weight:100 900;font-display:swap;}"
            + css
        )
    st.markdown("<style>" + css + "</style>", unsafe_allow_html=True)


def masthead():
    with st.container(key="masthead"):
        role = st.session_state.get("role")
        display_name = st.session_state.get("display_name", os.getenv("DISPLAY_NAME", "BeatMate"))
        name = escape(display_name)
        role_badge = escape("Admin" if role == "admin" else "Sales Rep") if role else ""
        role_html = (
            f'<span class="bm-role-pill">{role_badge}</span>' if role_badge else ""
        )

        st.markdown(
            '<div class="bm-brand">'
            '<div class="bm-logo"><svg width="28" height="28" viewBox="0 0 26 26" fill="none">'
            '<rect x="3" y="10" width="3" height="6" rx="1.5" fill="white"/>'
            '<rect x="8.5" y="6" width="3" height="14" rx="1.5" fill="white"/>'
            '<rect x="14" y="8" width="3" height="10" rx="1.5" fill="white"/>'
            '<circle cx="21" cy="13" r="2.5" fill="#F5821F"/></svg></div>'
            "<div><b>BeatMate</b><small>Field sales conversation and shelf assistant</small></div>"
            '<div class="bm-profile"><small>A Softsquare product</small>'
            '<span><svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
            '<circle cx="12" cy="8" r="4" stroke="currentColor" stroke-width="1.6"/>'
            '<path d="M4 21v-2a8 8 0 0 1 16 0v2" stroke="currentColor" stroke-width="1.6"/></svg>'
            + name + role_html + "</span></div></div>",
            unsafe_allow_html=True,
        )

        if not role:
            return None

        nav = SALES_NAV if role == "sales" else ADMIN_NAV
        current = st.session_state.get("navigation", nav[0])
        default_idx = nav.index(current) if current in nav else 0

        nav_col, signout_col = st.columns([20, 2])
        with nav_col:
            with st.container(key="navigation_desktop"):
                page = st.radio(
                    "Navigation", nav, index=default_idx, horizontal=True,
                    label_visibility="collapsed", key="navigation",
                )
            # Native select is much easier to operate than eight narrow tabs on
            # a phone. Both surfaces keep the same existing navigation state.
            if st.session_state.get("mobile_navigation") != page:
                st.session_state["mobile_navigation"] = page
            with st.container(key="navigation_mobile"):
                def mobile_navigate():
                    st.session_state["navigation"] = st.session_state["mobile_navigation"]
                st.selectbox("Navigate to", nav, key="mobile_navigation", on_change=mobile_navigate)
        with signout_col:
            with st.container(key="masthead_signout"):
                if st.button("Sign out", key="signout_btn"):
                    for k in list(st.session_state.keys()):
                        del st.session_state[k]
                    st.rerun()

        return page


def title(heading, description=""):
    subtitle = f'<p class="bm-subtitle">{escape(description)}</p>' if description else ""
    st.markdown(
        f'<div class="bm-page-header"><h1>{escape(heading)}</h1>{subtitle}</div>',
        unsafe_allow_html=True,
    )


def section(heading, description="", number=None, level=2):
    tag = "h3" if level == 3 else "h2"
    badge = f'<span class="bm-number">{number}</span>' if number else ""
    st.markdown(
        f'<div class="bm-section"><{tag}>{badge}{escape(heading)}</{tag}><p>{escape(description)}</p></div>',
        unsafe_allow_html=True,
    )


def section_description(text):
    st.markdown(f'<div class="bm-section"><p>{escape(text)}</p></div>', unsafe_allow_html=True)


def hint(text):
    st.markdown(f'<div class="bm-hint">{escape(text)}</div>', unsafe_allow_html=True)


def badge(text, color="blue"):
    st.markdown(f'<span class="bm-badge {color}">{escape(text)}</span>', unsafe_allow_html=True)


def notify():
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))


def success(message):
    st.session_state.flash = message
    st.rerun()

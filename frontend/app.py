import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st

from frontend.components.design import apply_theme, hint, masthead, notify, title
from frontend.services.api import APIError
from frontend.views import configurations, home, knowledge, live, platform, recent, upload

st.set_page_config(
    page_title="BeatMate · Field sales intelligence",
    page_icon="🎙️",
    layout="wide",
    initial_sidebar_state="collapsed",
)
apply_theme()
page = masthead()
notify()

try:
    if page == "Home":
        home.render()
    elif page == "Live Session":
        live.render()
    elif page == "Upload Recording":
        upload.render()
    elif page == "Configurations":
        configurations.render()
    elif page == "Business Knowledge":
        knowledge.render()
    elif page == "Platform Administration":
        platform.render()
    elif page == "Recent Sessions":
        recent.render()
    else:
        title(
            "Live session" if page == "Live Session" else "Shelf photo",
            "Capture and analyze store conversations in real time."
            if page == "Live Session"
            else "Review shelf photos for product placement and availability.",
        )
        with st.container(border=True):
            hint("This area is reserved for a future version of BeatMate.")
except APIError as error:
    st.error(str(error))
    st.caption("Check the API service and backend environment configuration, then retry.")

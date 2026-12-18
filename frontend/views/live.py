import os
from datetime import datetime

import streamlit as st

from frontend.components.design import hint, title
from frontend.views.upload import IST


def render():
    title("Live session", "Capture and analyze store conversations in real time.")
    with st.container(border=True, key="card_live_visit"):
        st.markdown("### Visit details")
        st.date_input("Visit date", value=st.session_state.get("live:date", datetime.now(IST).date()), key="live:date")
        left, right = st.columns(2)
        left.text_input("Salesperson name", value=st.session_state.get("live:salesperson", os.getenv("DISPLAY_NAME", "")),
                        key="live:salesperson", max_chars=200)
        right.text_input("Store name", key="live:store", max_chars=200)
        st.selectbox("Outlet type", ["retailer", "wholesaler"], format_func=str.title, key="live:outlet_type")
        st.text_input("Address (optional)", key="live:address", max_chars=1000)
        hint("Live recording is reserved for a future version of BeatMate.")

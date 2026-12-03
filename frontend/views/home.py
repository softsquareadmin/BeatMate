import os
from datetime import date, datetime

import streamlit as st

from frontend.components.design import hint, title
from frontend.components.report_design import text
from frontend.services import api
from frontend.views.upload import IST, clear_upload


def open_visit(visit, destination):
    details = {**visit, "salesperson": visit.get("salesperson") or os.getenv("DISPLAY_NAME", "")}
    st.session_state["selected_visit"] = details
    if destination == "Upload Recording":
        clear_upload()
        prefix = "upload:" + st.session_state["upload_key:main"] + ":"
        for field in ("store", "salesperson", "address"):
            st.session_state[prefix + field] = details.get(field, "")
        st.session_state[prefix + "date"] = date.fromisoformat(details["visit_date"])
        if details.get("configuration_id"):
            st.session_state[prefix + "configuration"] = details["configuration_id"]
    else:
        for field in ("store", "salesperson", "address"):
            st.session_state["live:" + field] = details.get(field, "")
        st.session_state["live:date"] = date.fromisoformat(details["visit_date"])
    st.session_state["navigation"] = destination


def render():
    title("Home", "Plan your day and start a store visit.")
    with st.container(border=True, key="card_home_visits"):
        calendar, heading = st.columns([1, 2], vertical_alignment="bottom")
        selected = calendar.date_input("Visit calendar", value=datetime.now(IST).date(), key="home:date")
        heading.markdown(f"### Visits for {selected:%d %b %Y}")
        visits = api.get("/visits", params={"visit_date": selected.isoformat()})
        if not visits:
            hint("No visits scheduled for this date.")
        with st.container(key="home_visits_table"):
            labels = ["Shop name", "Shop location", "Sales representative", "Live", "Upload"]
            for column, label in zip(st.columns([1.3, 2, 1.2, 0.7, 0.8]), labels, strict=True):
                column.markdown(f'<div class="bm-session-header">{text(label)}</div>', unsafe_allow_html=True)
            for visit in visits:
                with st.container(key="home_visit_" + visit["id"]):
                    columns = st.columns([1.3, 2, 1.2, 0.7, 0.8], vertical_alignment="center")
                    for column, value in zip(columns[:3], [visit["store"], visit.get("address"),
                                                         visit.get("salesperson") or os.getenv("DISPLAY_NAME", "")], strict=True):
                        column.markdown(f'<div class="bm-session-cell">{text(value)}</div>', unsafe_allow_html=True)
                    columns[3].button("Live", key="home_live:" + visit["id"], on_click=open_visit,
                                      args=(visit, "Live Session"), use_container_width=True)
                    columns[4].button("Upload", key="home_upload:" + visit["id"], on_click=open_visit,
                                      args=(visit, "Upload Recording"), use_container_width=True)

import os
from datetime import date, datetime, time

import streamlit as st

from frontend.components.report_design import text
from frontend.services import api
from frontend.views.upload import IST, clear_upload


def _icon(name):
    paths = {
        "home": '<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',
        "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/>'
                    '<path d="M16 3v4M8 3v4M3 11h18"/>',
        "shop": '<path d="M3 10h18l-2-6H5l-2 6Zm2 4v7h14v-7M9 21v-6h6v6"/>'
                '<path d="M3 10v1a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0v-1"/>',
        "pin": '<path d="M20 10c0 6-8 11-8 11S4 16 4 10a8 8 0 1 1 16 0Z"/>'
               '<circle cx="12" cy="10" r="2.5"/>',
        "check": '<path d="m5 12 4 4L19 6"/>',
        "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
        "mic": '<rect x="9" y="2" width="6" height="13" rx="3"/>'
               '<path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8"/>',
        "upload": '<path d="M12 16V3m-5 5 5-5 5 5M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>',
    }
    return (f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{paths[name]}</svg>')


def _summary(visits, is_today=True):
    completed = [visit for visit in visits if visit.get("status") == "completed"]
    metrics = [
        ("shop", "Total Visits Today" if is_today else "Total Visits", len(visits), "blue"),
        ("check", "Visits Completed", len(completed), "navy"),
        ("mic", "Completed – Live Sessions", sum(v.get("session_mode") == "live" for v in completed), "blue"),
        ("upload", "Completed – Recordings", sum(v.get("session_mode") == "recording" for v in completed), "orange"),
    ]
    cards = "".join(
        f'<div class="bm-home-stat"><span class="bm-home-icon {tone}">{_icon(icon)}</span>'
        f'<div><span>{label}</span><strong>{value}</strong></div></div>'
        for icon, label, value, tone in metrics
    )
    st.markdown(f'<div class="bm-home-summary">{cards}</div>', unsafe_allow_html=True)


def _visit_status(visit):
    completed = visit.get("status") == "completed"
    label = "Completed" if completed else "Pending"
    mode = visit.get("session_mode")
    if completed and mode in {"live", "recording"}:
        label += " – " + ("Live Session" if mode == "live" else "Recording")
    icon = "check" if completed else "clock"
    tone = "completed" if completed else "pending"
    return f'<span class="bm-home-status {tone}">{_icon(icon)}{label}</span>'


def open_visit(visit, destination):
    details = {**visit, "salesperson": os.getenv("DISPLAY_NAME", "")}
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
    today = datetime.now(IST).date()
    with st.container(key="home_dashboard"):
        with st.container(key="home_toolbar"):
            heading, calendar = st.columns([3, 2], vertical_alignment="center")
            with calendar:
                selected = st.date_input("Visit calendar", value=today, key="home:date",
                                         label_visibility="collapsed", format="DD/MM/YYYY")
            with heading:
                label = "Today’s visits" if selected == today else "Scheduled visits"
                st.markdown(
                    f'<div class="bm-home-heading"><span class="bm-home-icon blue">{_icon("home")}</span>'
                    f'<div><h1>{label}</h1><p>Select a date to view your shop visits and start a visit.</p>'
                    '</div></div>', unsafe_allow_html=True,
                )
        visits = api.get("/visits", params={"visit_date": selected.isoformat()})
        _summary(visits, is_today=selected == today)
        date_label = "Showing visits for today" if selected == today else f"Showing visits for {selected:%d %b %Y}"
        st.markdown(
            f'<div class="bm-home-list-heading"><h2>Shop visits <span>({len(visits)})</span></h2>'
            f'<span class="bm-home-date">{_icon("calendar")}{date_label}</span></div>',
            unsafe_allow_html=True,
        )
        with st.container(key="home_visit_list"):
            if not visits:
                st.markdown(
                    f'<div class="bm-home-empty"><span class="bm-home-icon blue">{_icon("calendar")}</span>'
                    '<h3>No visits scheduled for this date.</h3>'
                    '<p>Choose another date to view your shop visits.</p></div>', unsafe_allow_html=True,
                )
            for visit in visits:
                with st.container(key="home_visit_" + visit["id"]):
                    shop, visit_time, status, live, upload = st.columns(
                        [3.1, 1.1, 2.25, 1.65, 1.75], vertical_alignment="center",
                    )
                    shop.markdown(
                        f'<div class="bm-home-shop"><span class="bm-home-icon blue">{_icon("shop")}</span>'
                        f'<div><strong>{text(visit["store"])}</strong><span class="bm-home-location">'
                        f'{_icon("pin")}{text(visit.get("address") or "Location not added")}</span></div></div>',
                        unsafe_allow_html=True,
                    )
                    scheduled_time = visit.get("visit_time")
                    time_label = (
                        time.fromisoformat(scheduled_time).strftime("%I:%M %p").lstrip("0")
                        if scheduled_time else None
                    )
                    visit_time.markdown(
                        f'<div class="bm-home-time">{_icon("clock")}'
                        f'<span>{text(time_label)}</span></div>', unsafe_allow_html=True,
                    )
                    status.markdown(_visit_status(visit), unsafe_allow_html=True)
                    live.button("Start Live Session", icon=":material/mic:", type="primary",
                                key="home_live:" + visit["id"], on_click=open_visit,
                                args=(visit, "Live Session"), use_container_width=True)
                    upload.button("Upload Recording", icon=":material/upload:",
                                  key="home_upload:" + visit["id"], on_click=open_visit,
                                  args=(visit, "Upload Recording"), use_container_width=True)

import os
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import streamlit as st

from frontend.components.design import hint, section, title
from frontend.services import api

IST = timezone(timedelta(hours=5, minutes=30))
STAGES = {
    "uploading": "Uploading recording",
    "queued": "Queued for processing",
    "extracting": "Extracting transcript and speakers",
    "validating_evidence": "Checking conversation processing",
    "analyzing": "Analyzing conversation",
    "calculating_scores": "Calculating scores",
    "preparing_report": "Preparing report",
    "completed": "Completed",
    "failed": "Failed",
}


def clear_upload(flow="main"):
    old_key = st.session_state.get("upload_key:" + flow, "")
    st.session_state["upload_key:" + flow] = str(uuid4())
    st.session_state.pop("upload_session:" + flow, None)
    for key in list(st.session_state):
        if old_key and key.startswith("upload:" + old_key + ":"):
            del st.session_state[key]


def upload_controls(configurations, test_configuration=None):
    flow = "test:" + test_configuration["id"] if test_configuration else "main"
    st.session_state.setdefault("upload_key:" + flow, str(uuid4()))
    suffix = st.session_state["upload_key:" + flow]
    prefix = f"upload:{suffix}:"
    st.session_state.setdefault(prefix + "date", datetime.now(IST).date())
    if not test_configuration:
        st.session_state.setdefault(prefix + "salesperson", os.getenv("DISPLAY_NAME", ""))
        if st.session_state.get(prefix + "configuration") not in {r["id"] for r in configurations}:
            st.session_state.pop(prefix + "configuration", None)
    with st.container(border=True, key="card_upload_form_" + flow):
        if test_configuration:
            details, audio = st.container(), st.container()
        else:
            details, audio = st.columns(2, gap="large")
        with details, st.container(key="upload_visit_" + flow):
            if test_configuration:
                section("Visit details", number=1)
                date = st.date_input("Recording date", key=prefix + "date")
            else:
                heading, recording_date = st.columns([1, 1.05], vertical_alignment="center")
                with heading:
                    section("Visit details", number=1)
                date = recording_date.date_input(
                    "Recording date", key=prefix + "date"
                )
            if test_configuration:
                config_id = test_configuration["id"]
                st.info(f"Draft test: {test_configuration['definition']['name']}")
            else:
                if not configurations:
                    hint("No published analysis configurations are available.")
                config_id = st.selectbox(
                    "Analysis configuration",
                    [r["id"] for r in configurations],
                    format_func=lambda cid: next(r["name"] for r in configurations if r["id"] == cid),
                    key=prefix + "configuration",
                )
            left, right = st.columns(2)
            rep = left.text_input("Salesperson name", key=prefix + "salesperson", max_chars=200)
            store = right.text_input(
                "Store name", placeholder="e.g. Sri Murugan Stores", key=prefix + "store", max_chars=200
            )
            outlet_type = st.selectbox(
                "Outlet type", ["retailer", "wholesaler"], format_func=str.title, key=prefix + "outlet_type"
            )
            address = st.text_input("Address (optional)", key=prefix + "address", max_chars=1000)
        with audio, st.container(key="upload_audio_" + flow):
            section("Upload audio", number=2)
            file = st.file_uploader(
                "Select a recording",
                type=["mp3", "wav", "m4a", "mp4", "ogg"],
                key=prefix + "file",
                label_visibility="collapsed",
            )
            if file:
                st.write(f"**{file.name}** ({file.size / 1024 / 1024:.2f} MB)")
                st.audio(file)
            with st.container(key="upload_actions_" + flow):
                analyze, clear = st.columns([3, 1])
            if analyze.button(
                "Analyze audio" if not test_configuration else "Test draft configuration",
                type="primary",
                use_container_width=True,
                disabled=not (file and rep.strip() and store.strip() and config_id),
                key=prefix + "submit",
            ):
                with st.spinner("Uploading recording…"):
                    metadata = {
                        "configuration_id": config_id,
                        "salesperson": rep,
                        "store": store,
                        "outlet_type": outlet_type,
                        "address": address,
                        "is_test": str(bool(test_configuration)).lower(),
                        "recording_date": datetime.combine(date, time(12), tzinfo=IST).isoformat(),
                    }
                    file.seek(0)
                    result = api.post(
                        "/sessions",
                        data=metadata,
                        files={"file": (file.name, file, file.type)},
                        headers={"Idempotency-Key": suffix},
                    )
                    st.session_state["upload_session:" + flow] = result["id"]
                    st.rerun()
            clear.button(
                "Clear", use_container_width=True, on_click=clear_upload, args=(flow,), key=prefix + "clear"
            )


@st.fragment(run_every="3s")
def processing_status(session_id):
    try:
        result = api.get(f"/sessions/{session_id}")
        status = result["status"]
        st.write(f"**{STAGES.get(status, status)}**")
        job = result["jobs"][0] if result["jobs"] else None
        if status == "completed":
            st.session_state["completed_session:" + session_id] = result["latest_run"]["id"]
            st.rerun()
        elif status == "failed":
            st.error((job or {}).get("error") or "Processing failed. Open Recent Sessions for details.")
            if job and st.button("Retry processing", key="retry-upload-" + job["id"]):
                api.post(f"/sessions/{session_id}/runs/{job['run_id']}/retry")
                st.rerun()
        else:
            stages = [
                "queued",
                "extracting",
                "validating_evidence",
                "analyzing",
                "calculating_scores",
                "preparing_report",
                "completed",
            ]
            st.progress((stages.index(status) + 1) / len(stages) if status in stages else 0)
            hint("You can leave this page. The processing worker saves progress after each stage.")
            if job:
                st.caption(
                    f"Attempt {job['attempt']} / {job['max_attempts']} · {STAGES.get(job['stage'], job['stage'])}"
                )
    except api.APIError as error:
        st.error(str(error))


def render():
    title(
        "Upload recording",
        "Drop a recorded store visit. BeatMate scores it against your checklist and prepares the order summary.",
    )
    configurations = api.get("/configurations", params={"published_only": True})
    upload_controls(configurations)
    if st.session_state.get("upload_session:main"):
        session_results(st.session_state["upload_session:main"])
    else:
        with st.container(border=True, key="card_recording_results"):
            hint("Your analysis will appear here after you upload a recording and select Analyze audio.")


def session_results(session_id):
    from frontend.views.report import render_report

    run_id = st.session_state.get("completed_session:" + session_id)
    if run_id:
        render_report(session_id, run_id, compact=True)
    else:
        processing_status(session_id)

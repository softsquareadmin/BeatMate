import copy
import json
from datetime import datetime
from uuid import uuid4

import streamlit as st

from frontend.components.design import badge, hint, section, section_description, success, title
from frontend.services import api

TABS = [
    "General",
    "Conversation Roles",
    "Evaluation & Scoring",
]
RUBRIC = [
    ("9–10", "Consistently meets the criterion with clear supporting evidence."),
    ("7–8", "Mostly meets the criterion; minor gaps remain."),
    ("4–6", "Partially meets the criterion; meaningful gaps remain."),
    ("1–3", "Limited demonstration of the expected behaviour."),
    ("0", "Applicable behaviour was absent or clearly not demonstrated."),
]


def uid():
    return str(uuid4())


def selected(label, options, value, key):
    options = options if value in options else [value] + options
    return st.selectbox(label, options, index=options.index(value), key=key)


def reset_editor(config_id):
    st.session_state.pop("editor:" + config_id, None)
    for key in list(st.session_state):
        if key.startswith("field:" + config_id + ":"):
            del st.session_state[key]


def render_general(draft, prefix):
    section_description("Define the purpose and context of this analysis.")
    draft["name"] = st.text_input("Configuration name", draft["name"], key=prefix + "name", max_chars=200)
    draft["description"] = st.text_area("Description", draft["description"], key=prefix + "description")
    draft["type"] = selected(
        "Conversation type",
        ["Retail store visit", "New product launch", "Distributor visit", "General conversation"],
        draft["type"],
        prefix + "type",
    )
    draft["objective"] = st.text_area("Analysis objective", draft["objective"], key=prefix + "objective")



def render_roles(draft, prefix):
    with st.container(key="roles_toolbar"):
        description, action = st.columns([6, 1], gap="small", vertical_alignment="center")
        with description:
            section_description("Define participants in a recorded conversation and how they can be identified.")
        if action.button("＋ Add role", key=prefix + "add_role", use_container_width=True):
            draft["roles"].append(
                {
                    "id": uid(),
                    "name": "New conversation role",
                    "rule": "Describe observable spoken behavior identifying this role.",
                }
            )
            st.rerun()
    for role in list(draft["roles"]):
        rp = prefix + "role:" + role["id"]
        with st.container(border=True, key="card_role_" + rp):
            with st.container(key="role_remove_" + rp):
                if st.button("×", key=rp + "remove", help="Remove role: " + role["name"]):
                    draft["roles"].remove(role)
                    st.rerun()
            role["name"] = st.text_input("Role name", role["name"], key=rp + "name")
            role["rule"] = st.text_area("Role identification criteria", role["rule"], height=68, key=rp + "rule")


def render_scoring(draft, prefix):
    with st.container(key="scoring_toolbar"):
        description, total_column, action = st.columns([4, 1.2, 1.5], gap="small", vertical_alignment="center")
        with description:
            section_description("Customize criteria, weights and behaviour-based rubrics.")
        total_slot = total_column.empty()
        if action.button("＋ Add criterion", key=prefix + "add_criterion", use_container_width=True):
            draft["criteria"].append(
                {
                    "id": uid(),
                    "name": "Custom criterion",
                    "weight": 0,
                    "rule": "Describe the expected observable behavior.",
                    "rubric": [{"range": band, "description": text} for band, text in RUBRIC],
                }
            )
            st.rerun()
    for criterion in list(draft["criteria"]):
        cp = prefix + "criterion:" + criterion["id"]
        item = st.container(key="criterion_item_" + cp)
        with item.container(key="criterion_remove_" + cp):
            if st.button("×", key=cp + "remove", help="Remove criterion: " + criterion["name"]):
                draft["criteria"].remove(criterion)
                st.rerun()
        with item.expander(criterion["name"] + f" · {criterion['weight']:g}%", expanded=False):
            name_column, weight_column = st.columns(2)
            criterion["name"] = name_column.text_input("Criterion name", criterion["name"], key=cp + "name")
            criterion["weight"] = weight_column.number_input(
                "Weight (%)", 0.0, 100.0, float(criterion["weight"]), step=1.0, format="%.2f", key=cp + "weight"
            )
            criterion["rule"] = st.text_area(
                "Evaluation instructions", criterion["rule"], height=84, key=cp + "rule"
            )
            section("Scoring rubric · 0–10", level=3)
            with st.container(key="rubric_table_" + cp):
                with st.container(key="rubric_header_" + cp):
                    score, description = st.columns([1, 4.5], gap="small")
                    score.markdown("**Score**")
                    description.markdown("**Description**")
                for band in criterion["rubric"]:
                    with st.container(key="rubric_row_" + cp + band["range"]):
                        score, description = st.columns([1, 4.5], gap="small", vertical_alignment="center")
                        score.markdown(band["range"])
                        band["description"] = description.text_area(
                            "Description for score " + band["range"],
                            band["description"],
                            height=68,
                            label_visibility="collapsed",
                            key=cp + "band:" + band["range"],
                        )
    total = sum(c["weight"] for c in draft["criteria"])
    with total_slot:
        badge(f"Weights total {total:g}%", "green" if total == 100 else "orange")


def save_editor(editor):
    saved = api.put(
        f"/configurations/{editor['id']}",
        json={"definition": editor["definition"], "expected_revision": editor["revision"]},
    )
    editor["revision"] = saved["revision"]
    editor["definition"] = copy.deepcopy(saved["definition"])
    editor["saved"] = copy.deepcopy(saved["definition"])
    return saved


@st.dialog("Confirm configuration action")
def configuration_action(row, action):
    st.write(f"{action} **{row['name']}**?")
    if action == "Delete":
        st.caption("This permanently deletes the configuration. Configurations used by reports cannot be deleted.")
    cancel, confirm = st.columns(2)
    if cancel.button("Cancel", use_container_width=True):
        st.rerun()
    if confirm.button("Confirm " + action.lower(), type="primary", use_container_width=True):
        try:
            if action == "Duplicate":
                editor = st.session_state.get("editor:" + row["id"])
                definition = editor["definition"] if editor else row["definition"]
                result = api.post(f"/configurations/{row['id']}/duplicate", json=definition)
                st.session_state.active_config = result["id"]
                success("Configuration duplicated.")
            else:
                api.delete(f"/configurations/{row['id']}")
                reset_editor(row["id"])
                success("Configuration deleted.")
        except api.APIError as error:
            st.error(str(error))


@st.fragment(run_every="3s")
def test_results(session_id):
    from frontend.views.report import render_report
    from frontend.views.upload import STAGES

    try:
        run_id = st.session_state.get("completed_session:" + session_id)
        if not run_id:
            result = api.get(f"/sessions/{session_id}")
            if result["status"] == "completed":
                run_id = result["latest_run"]["id"]
                st.session_state["completed_session:" + session_id] = run_id
            elif result["status"] == "failed":
                job = result["jobs"][0] if result["jobs"] else None
                st.error((job or {}).get("error") or "Analysis failed. Try another recording.")
                return
            else:
                st.status(STAGES.get(result["status"], result["status"]), state="running")
                return
        render_report(session_id, run_id, compact=True, report_only=True)
    except api.APIError as error:
        st.error(str(error))


@st.dialog("Test configuration", width="large")
def test_configuration(editor):
    from frontend.views.upload import IST

    flow = "test:" + editor["id"]
    st.session_state.setdefault("upload_key:" + flow, str(uuid4()))
    suffix = st.session_state["upload_key:" + flow]
    recording_date = st.session_state.setdefault("upload:" + suffix + ":date", datetime.now(IST).isoformat())
    session_id = st.session_state.get("upload_session:" + flow)
    if session_id:
        test_results(session_id)
        return
    file = st.file_uploader(
        "Upload audio", type=["mp3", "wav", "m4a", "mp4", "ogg"], key="upload:" + suffix + ":file"
    )
    if st.button("Generate report", type="primary", disabled=file is None, key="test_submit:" + suffix):
        try:
            with st.spinner("Uploading recording…"):
                file.seek(0)
                result = api.post(
                    "/sessions",
                    data={
                        "configuration_id": editor["id"],
                        "recording_date": recording_date,
                        "salesperson": "Test Rep",
                        "store": "Test Shop",
                        "is_test": "true",
                    },
                    files={"file": (file.name, file, file.type)},
                    headers={"Idempotency-Key": suffix},
                )
                st.session_state["upload_session:" + flow] = result["id"]
            st.rerun(scope="fragment")
        except api.APIError as error:
            st.error(str(error))


def render():
    title("Configurations", "Define what BeatMate evaluates and includes in every recording analysis.")
    rows = api.get("/configurations")
    ids = [row["id"] for row in rows]
    if st.session_state.get("active_config") not in ids:
        st.session_state.active_config = ids[0] if ids else None
    left, right = st.columns([1, 3.35], gap="medium")
    with left, st.container(key="config_sidebar"), st.container(border=True, key="card_config_sidebar"):
        st.caption("CONFIGURATIONS")
        for row in rows:
            with st.container(key="config_item_" + row["id"]):
                choose, menu = st.columns([5, 1], gap="small", vertical_alignment="center")
                if choose.button(
                    row["name"], key="choose:" + row["id"],
                    type="primary" if row["id"] == st.session_state.active_config else "secondary",
                    use_container_width=True,
                ):
                    st.session_state.active_config = row["id"]
                    st.rerun()
                with menu.popover("⋮", help="Configuration actions", use_container_width=True):
                    if st.button("Duplicate", key="duplicate:" + row["id"], use_container_width=True):
                        configuration_action(row, "Duplicate")
                    if st.button("Delete", key="delete:" + row["id"], use_container_width=True):
                        configuration_action(row, "Delete")
        if st.button("＋ New configuration", use_container_width=True):
            result = api.post("/configurations", json={"name": "New configuration"})
            st.session_state.active_config = result["id"]
            success("Configuration created.")
    if not ids:
        with right:
            hint("Create your first analysis configuration.")
        return
    row = next(r for r in rows if r["id"] == st.session_state.active_config)
    config_id = row["id"]
    state_key = "editor:" + config_id
    if state_key not in st.session_state:
        st.session_state[state_key] = {
            "id": config_id,
            "definition": copy.deepcopy(row["definition"]),
            "saved": copy.deepcopy(row["definition"]),
            "revision": row["revision"],
        }
    editor = st.session_state[state_key]
    prefix = "field:" + config_id + ":"
    with right:
        with st.container(border=True, key="card_config_content"):
            with st.container(key="config_tabs"):
                tab = st.radio(
                    "Configuration section", TABS, horizontal=True, label_visibility="collapsed", key="config_tab"
                )
            if tab == "General":
                render_general(editor["definition"], prefix)
            elif tab == "Conversation Roles":
                render_roles(editor["definition"], prefix)
            elif tab == "Evaluation & Scoring":
                render_scoring(editor["definition"], prefix)
        col1, col2, test_column, col3 = st.columns([1.8, 1, 0.8, 1.3])
        col1.caption(
            "Unsaved changes · Save or export your configuration."
            if editor["definition"] != editor["saved"]
            else "Saved in Supabase PostgreSQL."
        )
        col2.download_button(
            "Export JSON",
            json.dumps(editor["definition"], ensure_ascii=False, indent=2),
            file_name="beatmate-configuration.json",
            mime="application/json",
            use_container_width=True,
        )
        if col3.button(
            "Save configuration", type="primary", key="save_footer:" + config_id, use_container_width=True
        ):
            save_editor(editor)
            success("Draft configuration saved.")
        if test_column.button("Test", key="test_config:" + config_id, use_container_width=True):
            try:
                if editor["definition"] != editor["saved"]:
                    save_editor(editor)
                from frontend.views.upload import clear_upload

                clear_upload("test:" + config_id)
                test_configuration(editor)
            except api.APIError as error:
                st.error(str(error))

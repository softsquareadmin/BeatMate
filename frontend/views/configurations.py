import copy
from decimal import Decimal
from uuid import uuid4

import streamlit as st
from pydantic import ValidationError

from backend.app.schemas.configuration import Configuration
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


def section_issues(draft):
    issues = {}
    try:
        Configuration.model_validate(draft)
    except ValidationError as error:
        for detail in error.errors():
            field = detail["loc"][0] if detail["loc"] else ""
            tab = {"roles": TABS[1], "criteria": TABS[2]}.get(field, TABS[0])
            issues[tab] = "Complete all fields in this section with valid values."
    if not draft.get("description", "").strip():
        issues[TABS[0]] = "Enter a configuration description."
    if not draft.get("criteria"):
        issues[TABS[2]] = "Add at least one evaluation criterion."
    elif TABS[2] not in issues and sum(Decimal(str(c["weight"])) for c in draft["criteria"]) != 100:
        issues[TABS[2]] = "Evaluation criterion weights must total 100%."
    return issues


def navigate_section(tab):
    st.session_state["config_tab"] = tab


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
    editor["is_new"] = False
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
                    st.session_state["config_tab"] = TABS[0]
                    st.rerun()
                with menu.popover("⋮", help="Configuration actions", use_container_width=True):
                    if st.button("Duplicate", key="duplicate:" + row["id"], use_container_width=True):
                        configuration_action(row, "Duplicate")
                    if st.button("Delete", key="delete:" + row["id"], use_container_width=True):
                        configuration_action(row, "Delete")
        if st.button("＋ New configuration", use_container_width=True):
            result = api.post("/configurations", json={"name": "New configuration"})
            st.session_state.active_config = result["id"]
            st.session_state["config_tab"] = TABS[0]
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
            "is_new": row["revision"] == 0,
            "reviewed_sections": set(),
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
        editor.setdefault("reviewed_sections", set()).add(tab)
        issues = section_issues(editor["definition"])
        remaining = [section for section in TABS if section not in editor["reviewed_sections"] or section in issues]
        is_new = editor.get("is_new", editor["revision"] == 0)
        has_changes = editor["definition"] != editor["saved"]
        if is_new and remaining:
            st.caption("Complete all sections before saving: " + ", ".join(remaining) + ".")
            if tab in issues:
                st.caption(issues[tab])
        st.caption(
            "Unsaved changes."
            if has_changes
            else "All changes saved."
        )
        with st.container(key="config_footer"):
            previous, next_section, save = st.columns(3)
            index = TABS.index(tab)
            previous.button(
                "Previous", key="config_previous", disabled=index == 0,
                on_click=navigate_section, args=(TABS[max(0, index - 1)],), use_container_width=True,
            )
            next_section.button(
                "Next", key="config_next", disabled=index == len(TABS) - 1,
                on_click=navigate_section, args=(TABS[min(len(TABS) - 1, index + 1)],), use_container_width=True,
            )
            if save.button(
                "Save", type="primary", key="save_footer:" + config_id,
                disabled=not has_changes or (is_new and bool(remaining)), use_container_width=True,
            ):
                save_editor(editor)
                success("Draft configuration saved.")

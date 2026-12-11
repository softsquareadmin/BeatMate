import streamlit as st

from frontend.components.design import hint, section, success, title
from frontend.components.report_design import text
from frontend.services import api
from frontend.views.report import render_report
from frontend.views.upload import STAGES


@st.dialog("AI usage", width="large")
def usage_dialog(session):
    st.caption(session["name"])
    try:
        usage = api.get(f"/sessions/{session['id']}/usage")
        if usage:
            fields = ["run_id", "stage", "model_alias", "provider_model", "input_tokens", "output_tokens",
                      "cost", "duration_seconds", "retry_count", "status"]
            st.dataframe(
                [{field: row.get(field) for field in fields} for row in usage],
                use_container_width=True, hide_index=True,
            )
            st.caption("Unavailable token or cost values are left blank.")
        else:
            st.caption("No AI requests recorded yet.")
    except api.APIError as error:
        st.error(str(error))
    if st.button("Close", key="close_usage:" + session["id"]):
        st.rerun()


def select_session(session_id):
    st.session_state.selected_session = session_id


def refresh_sessions():
    for key in list(st.session_state):
        if key.startswith(("report_payload:", "conversation_payload:")) or key.endswith(":pdf_bytes"):
            del st.session_state[key]


def session_table(rows):
    selected = None
    widths = [1, 1, 1.7, 1, 0.7, 0.9, 0.65, 0.85]
    with st.container(key="recent_sessions_table"):
        columns = st.columns(widths)
        for column, label in zip(columns, ["Salesperson", "Store", "Configuration", "Recording date",
                                          "Duration (s)", "Status", "Score (%)", "AI usage"], strict=True):
            column.markdown(f'<div class="bm-session-header">{text(label)}</div>', unsafe_allow_html=True)
        for row in rows:
            selected_style = "selected_" if row["id"] == st.session_state.get("selected_session") else ""
            with st.container(key="recent_session_row_" + selected_style + row["id"]):
                columns = st.columns(widths, vertical_alignment="center")
                score = (row.get("latest_successful_run") or row.get("latest_run") or {}).get("overall_score")
                cells = [row["salesperson"], row["store"], row["configuration_name"], row["recording_date"][:10],
                         round(row["duration_seconds"], 1) if row["duration_seconds"] is not None else None,
                         STAGES.get(row["status"], row["status"]), f"{score:g}" if score is not None else None]
                for column, value in zip(columns[:-1], cells, strict=True):
                    column.markdown(f'<div class="bm-session-cell">{text(value)}</div>', unsafe_allow_html=True)
                with columns[-1], st.container(key="recent_session_usage_" + row["id"]):
                    if st.button("AI usage", key="recent_usage:" + row["id"], use_container_width=True):
                        selected = row
                st.button(
                    "Open session: " + row["name"], key="recent_open:" + row["id"],
                    on_click=select_session, args=(row["id"],), use_container_width=True,
                )
    return selected


@st.dialog("Delete session")
def delete_dialog(session):
    st.write(f"Delete **{session['name']}**, its audio, processing history and all reports?")
    confirm = st.checkbox("I understand this deletion is permanent")
    if st.button("Delete session permanently", type="primary", disabled=not confirm):
        try:
            api.delete(f"/sessions/{session['id']}", params={"confirm": True})
            st.session_state.pop("selected_session", None)
            success("Session and associated storage files deleted.")
        except api.APIError as error:
            st.error(str(error))


def render():
    title("Recent sessions", "Review recordings and historical analysis runs.")
    usage_session = None
    with st.container(border=True, key="card_session_search"):
        with st.container(key="recent_session_filters"):
            c1, c2, c3, c4 = st.columns([2.5, 1.2, 1, 0.85], vertical_alignment="bottom")
            query = c1.text_input("Search sessions", placeholder="Session, salesperson or store")
            status = c2.selectbox("Processing status", ["All"] + list(STAGES))
            tests = c3.checkbox("Include test sessions")
            c4.button("Refresh sessions", on_click=refresh_sessions, use_container_width=True)
        page = st.number_input("Page", min_value=1, value=1, step=1)
        rows = api.get(
            "/sessions",
            params={
                "q": query,
                "include_tests": tests,
                "limit": 25,
                "offset": (page - 1) * 25,
                **({"status": status} if status != "All" else {}),
            },
        )
        if rows:
            ids = [row["id"] for row in rows]
            if st.session_state.get("selected_session") not in ids:
                st.session_state.selected_session = ids[0]
            usage_session = session_table(rows)
            selected_id = st.session_state.selected_session
        else:
            st.session_state.pop("selected_session", None)
            hint("No recordings match these filters.")
            return
    session = api.get(f"/sessions/{selected_id}")
    with st.container(border=True, key="card_session_details"):
        section(
            session["name"],
            f"{session['salesperson']} · {session['store']} · {STAGES.get(session['status'], session['status'])}",
        )
        play, remove = st.columns(2)
        if play.button("Play original audio", use_container_width=True):
            playback = api.get(f"/sessions/{selected_id}/audio")
            st.audio(playback["url"])
        if remove.button("Delete session", use_container_width=True):
            delete_dialog(session)
        runs = api.get(f"/sessions/{selected_id}/runs")
        if not runs:
            if usage_session:
                usage_dialog(usage_session)
            return
        run_id = st.selectbox(
            "Analysis run history",
            [r["id"] for r in runs],
            index=next((i for i, r in enumerate(runs) if r["status"] == "completed"), 0),
            format_func=lambda rid: next(
                f"{r['created_at'][:16]} · {r['config_snapshot']['name']} · {r['status']}"
                for r in runs
                if r["id"] == rid
            ),
            key="run_picker:" + selected_id,
        )
        run = next(r for r in runs if r["id"] == run_id)
        if run["status"] == "completed":
            render_report(selected_id, run_id)
        else:
            if run.get("error"):
                st.error(run["error"])
            if run["status"] == "failed" and st.button("Retry failed processing", type="primary"):
                api.post(f"/sessions/{selected_id}/runs/{run_id}/retry")
                success("Processing queued. Stored conversation analysis will be reused when available.")
            elif run["status"] != "failed":
                hint("Processing continues in the worker. Refresh sessions to see progress.")
    if usage_session:
        usage_dialog(usage_session)

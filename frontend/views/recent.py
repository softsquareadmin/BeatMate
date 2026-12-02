from uuid import uuid4

import streamlit as st

from frontend.components.design import hint, section, success, title
from frontend.services import api
from frontend.views.report import render_report
from frontend.views.upload import STAGES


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
    with st.container(border=True, key="card_session_search"):
        c1, c2, c3 = st.columns([2, 1, 1])
        query = c1.text_input("Search sessions", placeholder="Session, salesperson or store")
        status = c2.selectbox("Processing status", ["All"] + list(STAGES))
        tests = c3.checkbox("Include test sessions")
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
        if st.button("Refresh sessions"):
            for key in list(st.session_state):
                if key.startswith(("report_payload:", "conversation_payload:")) or key.endswith(":pdf_bytes"):
                    del st.session_state[key]
            st.rerun()
        if rows:
            st.dataframe(
                [
                    {
                        "Session": r["name"],
                        "Salesperson": r["salesperson"],
                        "Store": r["store"],
                        "Configuration": r["configuration_name"],
                        "Recording date": r["recording_date"][:10],
                        "Duration (s)": round(r["duration_seconds"], 1) if r["duration_seconds"] is not None else None,
                        "Status": STAGES.get(r["status"], r["status"]),
                        "Visit outcome": (r.get("latest_successful_run") or {}).get("visit_outcome"),
                        "Score (%)": (r.get("latest_successful_run") or r.get("latest_run") or {}).get("overall_score"),
                        "Test": r["is_test"],
                    }
                    for r in rows
                ],
                use_container_width=True,
                hide_index=True,
            )
            ids = [r["id"] for r in rows]
            index = (
                ids.index(st.session_state.selected_session)
                if st.session_state.get("selected_session") in ids
                else 0
            )
            selected_id = st.selectbox(
                "Open session",
                ids,
                index=index,
                format_func=lambda sid: next(r["name"] for r in rows if r["id"] == sid),
                key="recent_session_picker",
            )
            st.session_state.selected_session = selected_id
        else:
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
        with st.expander("Reanalyze recording"):
            configs = api.get("/configurations", params={"published_only": True})
            if configs:
                config_id = st.selectbox(
                    "Analysis configuration for new run",
                    [c["id"] for c in configs],
                    format_func=lambda cid: next(c["name"] for c in configs if c["id"] == cid),
                )
                key = "reanalyze_key:" + selected_id
                st.session_state.setdefault(key, str(uuid4()))
                if st.button("Create new analysis run", type="primary"):
                    api.post(
                        f"/sessions/{selected_id}/reanalyze",
                        json={"configuration_id": config_id, "request_key": st.session_state[key]},
                    )
                    st.session_state[key] = str(uuid4())
                    success("New analysis run queued; previous reports are preserved.")
        with st.expander("AI usage & processing details"):
            usage = api.get(f"/sessions/{selected_id}/usage")
            if usage:
                st.dataframe(
                    [
                        {
                            k: r[k]
                            for k in [
                                "run_id",
                                "stage",
                                "model_alias",
                                "provider_model",
                                "input_tokens",
                                "output_tokens",
                                "cost",
                                "duration_seconds",
                                "retry_count",
                                "status",
                            ]
                        }
                        for r in usage
                    ],
                    use_container_width=True,
                    hide_index=True,
                )
                st.caption("Unavailable token or cost values are left blank.")
            else:
                st.caption("No AI requests recorded yet.")

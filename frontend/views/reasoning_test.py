import json

import streamlit as st

from frontend.components.design import title
from frontend.services import api
from frontend.views.platform import _saved_provider, reasoning_effort_select
from frontend.views.report import render_report


def render():
    if st.session_state.get("role") != "admin":
        st.error("Sign in as Admin to use model testing.")
        return
    title("Model Test", "Compare reasoning models using a saved conversation. Only pass 2 runs.")
    with st.form("reasoning_test_load"):
        session_id = st.text_input("Session ID", placeholder="Paste the recording's session UUID")
        load = st.form_submit_button("Load conversation")
    if load:
        st.session_state.pop("reasoning_test_context", None)
        try:
            st.session_state["reasoning_test_context"] = api.get(
                "/platform/reasoning-test", params={"session_id": session_id.strip()}
            )
        except api.APIError as error:
            st.error(str(error))
    context = st.session_state.get("reasoning_test_context")
    if context:
        st.success(f"Loaded {context['session_name']} — {len(context['package']['segments'])} transcript segments.")
        st.caption(f"Session: {context['session_id']} · Source run: {context['source_run_id']}")
        with st.expander("First-pass output"):
            st.json(context["package"])
        providers = api.get("/platform/providers")
        settings = api.get("/platform/settings")
        current = settings["reasoning_model"]
        provider_ids = [p["id"] for p in providers]
        labels = {p["id"]: p["display_name"] for p in providers}
        initial = _saved_provider(current, providers)
        provider = st.selectbox(
            "Provider", provider_ids, index=provider_ids.index(initial) if initial in provider_ids else 0,
            format_func=labels.get, key="reasoning_test_provider",
        )
        refresh = st.button("Refresh models", key="reasoning_test_refresh")
        catalog = api.get("/platform/models", params={"provider": provider, "refresh": refresh})
        if catalog.get("error"):
            st.warning(catalog["error"])
        models = [m for m in catalog["models"] if m["reasoning_eligible"] and m["credential_configured"]]
        aliases = [m["alias"] for m in models]
        names = {m["alias"]: m["display_name"] for m in models}
        model = st.selectbox(
            "Second-pass model", aliases, index=aliases.index(current) if current in aliases else None,
            format_func=names.get, key=f"reasoning_test_model:{provider}",
            placeholder="Select a model" if aliases else "No compatible models available",
            disabled=not aliases,
        )
        effort = reasoning_effort_select(
            next((m for m in models if m["alias"] == model), None),
            settings.get("reasoning_effort") if model == current else None,
            key=f"reasoning_test_effort:{model}",
        )
        st.caption(
            "Each Test makes one reasoning request. Failed requests are not retried automatically. "
            "Results stay temporary until you click Save session."
        )
        if st.button("Test", type="primary", disabled=not model):
            try:
                with st.spinner("Generating second-pass response…"):
                    result = api.post("/platform/reasoning-test", json={
                        "session_id": context["session_id"], "source_run_id": context["source_run_id"],
                        "evidence_id": context["evidence_id"], "model_alias": model,
                        **({"reasoning_effort": effort} if effort is not None else {}),
                    })
                history = st.session_state.setdefault("reasoning_test_results", [])
                history.insert(0, result)
            except api.APIError as error:
                st.error(str(error))
    history = st.session_state.get("reasoning_test_results", [])
    if history:
        st.markdown("**Test results**")
        st.dataframe([{
            "Model": r["model_alias"], "Session": r["session_id"], "Validation": r["status"],
            "Reasoning effort": r["metrics"].get("details", {}).get("reasoning_effort", "Model default"),
            "Input tokens": r["metrics"].get("input_tokens"), "Output tokens": r["metrics"].get("output_tokens"),
            "Cost (USD)": r["metrics"].get("cost"), "Seconds": r["elapsed_seconds"],
        } for r in history], hide_index=True, use_container_width=True)
        st.download_button("Download all results", json.dumps(history, ensure_ascii=False, indent=2),
                           "reasoning-tests.json", "application/json")
        for index, result in enumerate(history):
            with st.expander(f"{result['model_alias']} · {result['status']} · Test {len(history) - index}", expanded=index == 0):
                if result["status"] == "validation_failed" and result.get("output"):
                    if st.button("Revalidate response (no AI call)", key=f"revalidate_model_test:{result.get('test_id', index)}"):
                        try:
                            with st.spinner("Checking the existing response…"):
                                history[index] = api.post("/platform/reasoning-test/revalidate", json=result)
                            st.rerun()
                        except api.APIError as error:
                            st.error(str(error))
                if result["error"]:
                    st.error(result["error"])
                    if result.get("metrics", {}).get("details", {}).get("http_status") == 429:
                        st.info(
                            "HTTP 429: the provider rejected this request because of rate limits or quota. "
                            "Check the provider project's limits and usage before running another test. "
                            "Model Test runs Pass 2 only, and no automatic retry was made."
                        )
                if result.get("revalidation", {}).get("status") == "passed":
                    st.success("Existing response passed revalidation. No AI call was made; original usage is preserved.")
                if result.get("reference_repairs"):
                    st.info("Repaired a truncated catalogue scheme ID using its unique name and approved terms in the original snapshot.")
                attempts = result.get("attempts", [])
                if len(attempts) > 1:
                    with st.expander("Validation correction attempts"):
                        st.dataframe([{
                            "Attempt": i + 1, "Status": a["status"], "Error": a.get("error"),
                            "Input tokens": a["metrics"].get("input_tokens"),
                            "Output tokens": a["metrics"].get("output_tokens"),
                            "Cost (USD)": a["metrics"].get("cost"),
                        } for i, a in enumerate(attempts)], hide_index=True, use_container_width=True)
                if result.get("report"):
                    test_id = result["test_id"]
                    if result.get("saved_session"):
                        st.success(f"Saved as a new session: {result['saved_session']['session_id']}")
                    elif st.button("Save session", key=f"save_model_test:{test_id}", type="primary"):
                        try:
                            with st.spinner("Saving new session…"):
                                result["saved_session"] = api.post("/platform/reasoning-test/save", json=result)
                            st.success(f"Saved as a new session: {result['saved_session']['session_id']}")
                        except api.APIError as error:
                            st.error(str(error))
                    render_report(
                        result["session_id"], "test-" + test_id, report_only=True,
                        payload=result["report"], conversation_package=result["context"]["package"],
                    )
                with st.expander("Response JSON & metrics"):
                    st.json({k: v for k, v in result.items() if k not in {"context", "report", "request"}})

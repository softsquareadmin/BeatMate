import streamlit as st

from frontend.components.design import badge, hint, section, success, title
from frontend.services import api


def render():
    title(
        "Platform Administration",
        "Manage technical processing separately from business configuration.",
    )
    area = st.selectbox("Administration area", ["AI processing settings", "Platform Operations"])
    if area == "Platform Operations":
        from frontend.views.analytics_operations import render as render_operations
        render_operations()
        return
    with st.container(border=True, key="card_platform"):
        section("AI processing settings", "Choose provider models available through the LiteLLM Python SDK.")
        refresh = st.button("Refresh Models")
        try:
            discovery = api.get("/platform/models", params={"refresh": refresh})
            badge("LiteLLM SDK available", "green")
            st.caption(discovery.get("message", "Provider access has not been verified."))
            if not discovery.get("connected"):
                st.info("Configure a provider API key in the backend/worker environment to run analysis.")
        except api.APIError as error:
            badge("LiteLLM SDK unavailable", "orange")
            st.error(str(error))
            return
        current = api.get("/platform/settings")
        audio = [m for m in discovery["models"] if m["audio_eligible"]]
        reasoning = [m for m in discovery["models"] if m["reasoning_eligible"]]
        if not audio or not reasoning:
            st.warning(
                "No eligible models were found for both passes. Update the server-side model registry and refresh models."
            )
            return
        labels = {m["alias"]: m["display_name"] for m in discovery["models"]}
        audio_ids, reasoning_ids = [m["alias"] for m in audio], [m["alias"] for m in reasoning]
        if current["audio_model"] not in audio_ids or current["reasoning_model"] not in reasoning_ids:
            st.warning("A saved model alias is unavailable. Select an eligible model before saving.")
        with st.form("platform_settings"):
            c1, c2 = st.columns(2)
            audio_id = c1.selectbox(
                "Audio Understanding Model",
                audio_ids,
                index=audio_ids.index(current["audio_model"]) if current["audio_model"] in audio_ids else 0,
                format_func=labels.get,
            )
            reasoning_id = c2.selectbox(
                "Reasoning Model",
                reasoning_ids,
                index=reasoning_ids.index(current["reasoning_model"])
                if current["reasoning_model"] in reasoning_ids
                else 0,
                format_func=labels.get,
            )
            retries = st.number_input(
                "Maximum Retries", min_value=0, max_value=5, value=current["max_retries"]
            )
            retention = st.number_input(
                "Recording retention (days)", min_value=1, max_value=3650, value=current["retention_days"]
            )
            hint(
                "System prompts, speaker diarization, conversation understanding, orchestration and deterministic scoring are managed by the backend."
            )
            if st.form_submit_button("Save settings", type="primary"):
                api.put(
                    "/platform/settings",
                    json={
                        "audio_model": audio_id,
                        "reasoning_model": reasoning_id,
                        "max_retries": retries,
                        "retention_days": retention,
                    },
                )
                success("Platform settings saved.")
        with st.expander("Discovered model capabilities"):
            st.dataframe(
                [
                    {
                        k: model[k]
                        for k in (
                            "alias",
                            "provider",
                            "audio_eligible",
                            "reasoning_eligible",
                            "metadata_source",
                        )
                    }
                    for model in discovery["models"]
                ],
                use_container_width=True,
                hide_index=True,
            )

import streamlit as st

from frontend.components.design import hint, section, success, title
from frontend.services import api


def _saved_provider(model, providers):
    for provider in providers:
        if model.startswith(provider["id"] + "/") or model in provider.get("registered_aliases", []):
            return provider["id"]
    return None


def reasoning_effort_select(model, saved=None, *, label="Reasoning effort", key):
    levels = model.get("reasoning_efforts", []) if model else []
    default = model.get("default_reasoning_effort") if model else None
    options = [None, *levels]
    if saved is not None and saved not in levels:
        st.warning("The saved reasoning effort is unavailable for this model. Choose a supported effort.")
    return st.selectbox(
        label, options, index=options.index(saved) if saved in options else 0,
        format_func=lambda value: value.capitalize() if value else (
            f"Default ({default})" if default else "Model default"
        ),
        key=key, disabled=not levels,
        help="Higher effort can increase response time and token usage. Available levels depend on the model.",
    )


@st.fragment
def processing_settings(current, providers):
    refresh = st.button("Refresh Models")
    labels = {
        provider["id"]: provider["display_name"]
        + ("" if provider["credential_configured"] else " (API key missing)")
        for provider in providers
    }
    provider_ids = list(labels)
    lists = {}
    selected = {}
    efforts = {}
    for column, (stage, heading, eligibility) in zip(
        st.columns(2),
        (
            ("audio", "Audio Understanding", "audio_eligible"),
            ("reasoning", "Reasoning", "reasoning_eligible"),
        ),
        strict=True,
    ):
        with column:
            st.markdown(f"**{heading}**")
            saved = current[f"{stage}_model"]
            saved_provider = _saved_provider(saved, providers)
            initial = saved_provider or next(
                (p["id"] for p in providers if p["credential_configured"]), provider_ids[0]
            )
            provider = st.selectbox(
                f"{heading} Provider",
                provider_ids,
                index=provider_ids.index(initial),
                format_func=labels.get,
                key=f"platform_{stage}_provider",
            )
            if provider not in lists:
                with st.spinner(f"Loading {labels[provider]} models…"):
                    try:
                        lists[provider] = api.get(
                            "/platform/models", params={"provider": provider, "refresh": refresh}
                        )
                    except api.APIError as error:
                        lists[provider] = {"models": [], "error": str(error)}
            catalog = lists[provider]
            if catalog.get("error"):
                st.warning(catalog["error"])
            models = [m for m in catalog["models"] if m[eligibility] and m["credential_configured"]]
            ids = [m["alias"] for m in models]
            model_labels = {m["alias"]: m["display_name"] for m in models}
            if saved_provider == provider and saved not in ids:
                st.warning(
                    "The saved model is unavailable. Choose an available model and save your defaults."
                )
            selected[stage] = st.selectbox(
                f"{heading} Model",
                ids,
                index=ids.index(saved) if saved in ids else None,
                format_func=model_labels.get,
                key=f"platform_{stage}_model:{provider}",
                placeholder="Select a model" if ids else "No compatible models available",
                disabled=not ids,
            )
            chosen = next((m for m in models if m["alias"] == selected[stage]), None)
            effort_field = "audio_reasoning_effort" if stage == "audio" else "reasoning_effort"
            efforts[stage] = reasoning_effort_select(
                chosen,
                current.get(effort_field) if selected[stage] == saved else None,
                label=f"{heading} Reasoning Effort",
                key=f"platform_{stage}_effort:{selected[stage]}",
            )
            if not ids and not catalog.get("error"):
                st.info(
                    "This provider has no available models compatible with this step. "
                    + (
                        "Audio understanding requires native audio input and structured text output."
                        if stage == "audio"
                        else "Reasoning requires structured text output and sufficient context."
                    )
                )
            elif ids:
                st.caption(f"{len(ids)} compatible models available.")
    retries = st.number_input(
        "Maximum Retries",
        min_value=0,
        max_value=5,
        value=current["max_retries"],
        key="platform_max_retries",
    )
    retention = st.number_input(
        "Recording retention (days)",
        min_value=1,
        max_value=3650,
        value=current["retention_days"],
        key="platform_retention_days",
    )
    hint("Saved defaults are used automatically for new recordings, configuration tests and reanalysis.")
    if st.button("Save settings", type="primary", disabled=not all(selected.values())):
        try:
            api.put(
                "/platform/settings",
                json={
                    "audio_model": selected["audio"],
                    "reasoning_model": selected["reasoning"],
                    **{("audio_reasoning_effort" if stage == "audio" else "reasoning_effort"): effort
                       for stage, effort in efforts.items()
                       if effort is not None},
                    "max_retries": retries,
                    "retention_days": retention,
                },
            )
            success("Default models and platform settings saved.")
        except api.APIError as error:
            st.error(str(error))


def render():
    title("Platform Administration", "Manage technical processing separately from business configuration.")
    with st.container(border=True, key="card_platform"):
        section("AI processing settings", "Set default providers and models for each analysis step.")
        current = api.get("/platform/settings")
        providers = api.get("/platform/providers")
        st.caption(
            "Provider API keys are read from the server environment. Model lists are cached for 10 minutes."
        )
        processing_settings(current, providers)

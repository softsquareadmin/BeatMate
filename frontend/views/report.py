import streamlit as st

from frontend.components.design import badge, section
from frontend.services import api


def render_report(session_id, run_id, compact=False, report_only=False):
    report = api.get(f"/sessions/{session_id}/runs/{run_id}/report")
    presentation = report.get("presentation")
    if not presentation:
        st.error("Restart the API and processing worker to load the updated report format.")
        return
    prefix = f"report:{run_id}:"
    badge("Completed", "green")
    if report["session"]["is_test"]:
        badge("Draft test session", "orange")
    config = report["run"]["config_snapshot"]
    st.caption(
        f"{config['name']} · Version {report['run']['configuration_version'] or 'Draft test'} · {report['run']['created_at'][:16]}"
    )
    if presentation["show_scores"]:
        score = presentation["overall_score"]
        st.metric("Overall weighted score", f"{score:g}%" if score is not None else "Unavailable")
    for item in presentation["sections"]:
        section(item["title"])
        if not item["findings"]:
            st.caption("No findings available.")
        for finding in item["findings"]:
            section(finding["title"], level=3)
            if finding["kind"]:
                st.caption(finding["kind"])
            st.write(finding["text"])
            for value in finding["values"]:
                st.write(value)
            if finding["records"]:
                st.dataframe(finding["records"], use_container_width=True, hide_index=True)
            if finding["categories"]:
                st.caption("Categories: " + ", ".join(finding["categories"]))
        st.divider()
    if presentation["evaluations"]:
        section("Evaluation scorecard")
        st.dataframe(presentation["evaluations"], use_container_width=True, hide_index=True)
    for limitation in presentation["limitations"]:
        st.warning(limitation)
    if not report_only:
        with st.expander("Export report"):
            persist = st.checkbox("Store export in private Supabase Storage", key=prefix + "persist")
            format = st.radio("Export format", ["PDF", "JSON"], horizontal=True, key=prefix + "format")
            if st.button("Prepare export", key=prefix + "export"):
                content = api.get(
                    f"/sessions/{session_id}/runs/{run_id}/export",
                    params={"format": format.lower(), "persist": persist}, binary=True,
                )
                st.session_state[prefix + "download"] = {"bytes": content, "format": format}
            if prefix + "download" in st.session_state:
                data = st.session_state[prefix + "download"]
                st.download_button(
                    "Download " + data["format"], data["bytes"],
                    file_name=f"beatmate-{run_id}.{data['format'].lower()}",
                    mime="application/pdf" if data["format"] == "PDF" else "application/json",
                    key=prefix + "download_button",
                )

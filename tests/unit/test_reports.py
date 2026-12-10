
import pytest
from streamlit.testing.v1 import AppTest

from backend.app.core.analysis_policy import analysis_policy
from backend.app.services import report_presentation as presentation_service
from backend.app.services.reports import export_json, export_pdf
from frontend.services import api


@pytest.mark.parametrize("legacy", [False, True])
def test_transcript_viewer_needs_no_timestamps_and_preserves_speech_order(monkeypatch, evidence, legacy):
    package = evidence.model_dump(mode="json")
    if legacy:
        package["coverage_end_seconds"] = 1
        for segment in package["segments"]:
            segment.update(start_seconds=0, end_seconds=1)
            segment["original_text"] = "Saved original " + segment["segment_id"]
    else:
        package["segments"][0]["original_excerpt"] = "ரவை"
        package["segments"][0]["uncertainty_notes"] = "Product name is uncertain."

    def unexpected(*args, **kwargs):
        raise AssertionError("A supplied transcript must not fetch audio or evidence")

    monkeypatch.setattr(api, "get", unexpected)
    app = AppTest.from_string(
        "import streamlit as st\nfrom frontend.views.report import _conversation\n"
        "_conversation('session', 'test:', st.session_state['package'])"
    )
    app.session_state["package"] = package
    app.run()
    assert not app.exception
    rows = [m.value for m in app.markdown if 'class="bm-report-speech"' in m.value]
    assert len(rows) == len(package["segments"])
    for rendered, segment in zip(rows, package["segments"], strict=True):
        assert segment["translated_text"] in rendered
        assert "<small>" not in rendered
    if legacy:
        app.radio[0].set_value("Original").run()
        assert not app.exception
        rows = [m.value for m in app.markdown if 'class="bm-report-speech"' in m.value]
        assert all(segment["original_text"] in rendered
                   for rendered, segment in zip(rows, package["segments"], strict=True))
    else:
        assert not app.radio
        assert any("ரவை" in c.value for c in app.caption)
        assert any("Product name is uncertain." in c.value for c in app.caption)


@pytest.fixture
def report_payload(config, analysis):
    analysis.findings[0].kind = "explicit"
    analysis.findings[0].text = "The retailer requested more stock."
    result = analysis.model_dump(mode="json")
    definition = config.model_dump(mode="json")
    return {
        "session": {"is_test": True, "name": "Test recording", "salesperson": "Test Rep", "store": "Test Shop", "recording_date": "2026-12-02"},
        "run": {"config_snapshot": definition, "configuration_version": None, "created_at": "2026-12-02T12:00:00"},
        "analysis": result,
        "presentation": presentation_service.report_presentation(definition, result, None),
    }


def test_frozen_policy_controls_scope_and_presentation(report_payload):
    policy = analysis_policy()
    policy["modules"][1]["include_in_report"] = False
    policy["modules"][0]["name"] = "Backend summary"
    policy["presentation"]["show_scores"] = False
    policy["presentation"]["show_finding_kind"] = False
    definition = report_payload["run"]["config_snapshot"]
    definition["modules"][0]["name"] = "Ignored client title"
    definition["modules"][0]["include_in_report"] = False
    presentation = presentation_service.report_presentation(definition, report_payload["analysis"], 75, policy)
    assert presentation["sections"][0]["title"] == "Backend summary"
    assert "products" not in [section["id"] for section in presentation["sections"]]
    assert presentation["sections"][0]["findings"][0]["kind"] == ""
    assert not presentation["show_scores"]
    assert presentation["overall_score"] is None
    assert not presentation["evaluations"]


def test_exports_use_server_presentation_without_citations(report_payload):
    assert export_pdf(report_payload).startswith(b"%PDF")
    data = export_json(report_payload).decode()
    assert "The retailer requested more stock." in data
    assert "segment_ids" not in data
    assert "related_finding_ids" not in data
    assert "evidence_provenance" not in data
    assert "report" not in report_payload["run"]["config_snapshot"]


def test_original_legacy_topic_ids_survive_policy_changes(report_payload):
    definition = report_payload["run"]["config_snapshot"]
    definition["modules"][0]["topics"][0]["id"] = "overview.legacy"
    definition["modules"][0]["topics"][0]["name"] = "Original legacy heading"
    report_payload["analysis"]["findings"][0]["topic_id"] = "overview.legacy"
    presentation = presentation_service.report_presentation(definition, report_payload["analysis"], None)
    assert presentation["legacy"]
    assert presentation["sections"][0]["findings"][0]["title"] == "Original legacy heading"


@pytest.mark.parametrize("report_only", [True, False])
def test_report_ui_has_no_preferences_or_citations(report_payload, monkeypatch, report_only):
    paths = []

    def get(path, **kwargs):
        paths.append(path)
        return report_payload

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string(
        "from frontend.views.report import render_report\n"
        f"render_report('session', 'run', report_only={report_only!r})"
    ).run(timeout=10)
    assert not app.exception
    assert paths == ["/sessions/session/runs/run/report"]
    assert any("The retailer requested more stock." in item.value for item in app.markdown)
    assert not app.selectbox
    assert not any(item.label in ("Report display preferences", "Transcript & audio") for item in app.expander)
    assert not any("evidence" in button.label.lower() for button in app.button)
    assert bool(app.expander) is not report_only

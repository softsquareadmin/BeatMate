import copy

from streamlit.testing.v1 import AppTest

from frontend.services import api


def test_admin_load_and_model_switch_do_not_infer_until_test(monkeypatch):
    context = {
        "session_id": "saved-session", "session_name": "Saved visit", "source_run_id": "source-run",
        "evidence_id": "saved-evidence", "package": {"segments": [{"original_text": "TEST speech"}]},
    }
    calls = []

    def get(path, params=None):
        if path == "/platform/reasoning-test":
            assert params == {"session_id": "saved-session"}
            return copy.deepcopy(context)
        if path == "/platform/settings":
            return {"reasoning_model": "anthropic/test", "reasoning_effort": "high"}
        if path == "/platform/providers":
            return [{"id": p, "display_name": p} for p in ["anthropic", "openai"]]
        if path == "/platform/models":
            p = params["provider"]
            return {"models": [{"alias": p + "/test", "display_name": p + " Test",
                                "reasoning_efforts": ["low", "high"],
                                "reasoning_eligible": True, "credential_configured": True}]}
        raise AssertionError(path)

    def post(path, json):
        assert path == "/platform/reasoning-test"
        calls.append(copy.deepcopy(json))
        return {**json, "status": "validation_failed", "error": "Missing criterion", "elapsed_seconds": 1.0,
                "output": {"evaluations": []}, "metrics": {"input_tokens": 120, "output_tokens": 40}}

    monkeypatch.setattr(api, "get", get)
    monkeypatch.setattr(api, "post", post)
    app = AppTest.from_string(
        "import streamlit as st\nst.session_state['role'] = 'admin'\n"
        "from frontend.views.reasoning_test import render\nrender()", default_timeout=10,
    ).run()
    assert not app.exception
    assert not app.selectbox
    app.text_input[0].set_value("saved-session")
    next(b for b in app.button if b.label == "Load conversation").click().run()
    assert not app.exception
    assert not calls
    assert app.selectbox(key="reasoning_test_model:anthropic").value == "anthropic/test"
    assert app.selectbox(key="reasoning_test_effort:anthropic/test").value == "high"
    app.selectbox(key="reasoning_test_provider").set_value("openai").run()
    app.selectbox(key="reasoning_test_model:openai").set_value("openai/test").run()
    assert app.selectbox(key="reasoning_test_effort:openai/test").value is None
    app.selectbox(key="reasoning_test_effort:openai/test").set_value("low").run()
    assert not calls
    next(b for b in app.button if b.label == "Test").click().run()
    assert not app.exception
    assert calls == [{"session_id": "saved-session", "source_run_id": "source-run",
                      "evidence_id": "saved-evidence", "model_alias": "openai/test", "reasoning_effort": "low"}]
    assert app.session_state["reasoning_test_results"][0]["output"] == {"evaluations": []}
    assert any(e.value == "Missing criterion" for e in app.error)
    app.run()
    assert len(calls) == 1  # Reruns never submit another billable request.


def test_non_admin_cannot_open_model_test(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("No database or provider access for non-admin view")

    monkeypatch.setattr(api, "get", unexpected)
    monkeypatch.setattr(api, "post", unexpected)
    app = AppTest.from_string("from frontend.views.reasoning_test import render\nrender()").run()
    assert not app.exception
    assert any("Sign in as Admin" in e.value for e in app.error)
    assert not app.button


def test_missing_evidence_blocks_test_button(monkeypatch):
    def get(*args, **kwargs):
        raise api.APIError("This session has no saved first-pass evidence. No model was called.")

    monkeypatch.setattr(api, "get", get)
    app = AppTest.from_string(
        "import streamlit as st\nst.session_state['role'] = 'admin'\n"
        "from frontend.views.reasoning_test import render\nrender()"
    ).run()
    app.text_input[0].set_value("session-without-evidence")
    next(b for b in app.button if b.label == "Load conversation").click().run()
    assert not app.exception
    assert any("no saved first-pass evidence" in e.value for e in app.error)
    assert not any(b.label == "Test" for b in app.button)


def test_formatted_preview_and_save_are_explicit_and_survive_reruns(monkeypatch, config, evidence, business_analysis):
    from backend.app.ai.orchestration.corrections import combined_metrics
    from backend.app.core.analysis_policy import analysis_policy
    from backend.app.services.reasoning_tests import run_test
    from tests.unit.test_reasoning_tests import ReasoningOnlyClient

    context = {
        "session_id": "source-session", "source_run_id": "source-run", "evidence_id": "evidence",
        "config": config.model_dump(mode="json"), "policy": analysis_policy(),
        "knowledge": {"company": {}, "products": [], "schemes": []},
        "metadata": {"store": "Test Store", "salesperson": "Test Rep", "recording_date": "2026-12-09"},
        "package": evidence.model_dump(mode="json"),
    }
    client = ReasoningOnlyClient(business_analysis)
    result = run_test(context, "test/reasoning", client)
    assert result["status"] == "passed"
    assert len(client.calls) == 1
    # A previously generated preview can still carry historical retry usage.
    failed = copy.deepcopy(result["attempts"][0])
    failed.update(status="validation_failed", error="Historical validation error")
    failed["output"]["evaluations"] = []
    result["attempts"].insert(0, failed)
    result["metrics"] = combined_metrics(result["attempts"])
    calls = []

    def unexpected_get(*args, **kwargs):
        raise AssertionError("Preview must not fetch a persisted report or call a model")

    def save(path, json):
        assert path == "/platform/reasoning-test/save"
        assert json["context"] == context
        calls.append(path)
        return {"session_id": "new-session", "run_id": "new-run"}

    monkeypatch.setattr(api, "get", unexpected_get)
    monkeypatch.setattr(api, "post", save)
    app = AppTest.from_string("from frontend.views.reasoning_test import render\nrender()")
    app.session_state["role"] = "admin"
    app.session_state["reasoning_test_results"] = [result]
    app.run()
    assert not app.exception
    assert not calls
    assert not app.error
    assert any(e.label == "Validation correction attempts" for e in app.expander)
    attempt_table = next(d.value for d in app.dataframe if "Attempt" in d.value.columns)
    assert list(attempt_table["Status"]) == ["validation_failed", "passed"]
    assert any("Store Visit Intelligence" in m.value for m in app.markdown)
    sections = next(r for r in app.radio if r.label == "Report section")
    sections.set_value("products").run()
    assert not app.exception
    assert not calls
    next(b for b in app.button if b.label == "Save session").click().run()
    assert not app.exception
    assert calls == ["/platform/reasoning-test/save"]
    assert any("new-session" in s.value for s in app.success)
    app.run()
    assert not any(b.label == "Save session" for b in app.button)
    assert len(calls) == 1
    assert len(client.calls) == 1  # Preview/save/rerun cannot trigger more inference.


def test_revalidate_existing_failure_shows_preview_and_save_without_another_test(
    monkeypatch, config, evidence, business_analysis,
):
    from backend.app.core.analysis_policy import analysis_policy
    from backend.app.services.reasoning_tests import revalidate_result, run_test
    from tests.unit.test_reasoning_tests import ReasoningOnlyClient
    from tests.unit.test_scheme_reference_repair import CATALOGUE_ID, TRUNCATED_ID

    scheme = business_analysis.schemes[0]
    scheme.catalogue_scheme_id = CATALOGUE_ID
    scheme.approved_terms = "Approved offer terms"
    context = {
        "session_id": "saved-session", "source_run_id": "saved-run", "evidence_id": "saved-evidence",
        "config": config.model_dump(mode="json"), "policy": analysis_policy(), "metadata": {},
        "knowledge": {"schemes": [{"id": CATALOGUE_ID, "name": scheme.scheme_name, "terms": scheme.approved_terms}]},
        "package": evidence.model_dump(mode="json"),
    }
    client = ReasoningOnlyClient(business_analysis)
    result = run_test(context, "test/reasoning", client)
    result.update(status="validation_failed", error="Analysis references an unknown catalogue scheme")
    result.pop("report")
    result["output"]["schemes"][0]["catalogue_scheme_id"] = TRUNCATED_ID
    result["attempts"][0].update(status="validation_failed", error=result["error"])
    original = copy.deepcopy(result)
    calls = []

    def post(path, json):
        assert path == "/platform/reasoning-test/revalidate"
        calls.append(path)
        return revalidate_result(json, context)

    monkeypatch.setattr(api, "post", post)
    app = AppTest.from_string("from frontend.views.reasoning_test import render\nrender()", default_timeout=10)
    app.session_state["role"] = "admin"
    app.session_state["reasoning_test_results"] = [result]
    app.run()
    assert not app.exception
    assert not calls
    assert not any(b.label == "Save session" for b in app.button)
    next(b for b in app.button if b.label == "Revalidate response (no AI call)").click().run()
    assert not app.exception
    assert not app.error
    assert any("No AI call was made" in s.value for s in app.success)
    assert any("truncated catalogue scheme ID" in i.value for i in app.info)
    assert any(b.label == "Save session" for b in app.button)
    assert any("Store Visit Intelligence" in m.value for m in app.markdown)
    recovered = app.session_state["reasoning_test_results"][0]
    assert recovered["status"] == "passed"
    assert recovered["metrics"] == original["metrics"]
    assert recovered["attempts"] == original["attempts"]
    assert recovered["output"] == original["output"]
    app.run()
    assert not app.exception
    assert calls == ["/platform/reasoning-test/revalidate"]
    assert len(client.calls) == 1


def test_retained_429_explains_provider_limits_without_offering_revalidation_or_calling_provider(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("Displaying a failed request must not call a provider or database")

    monkeypatch.setattr(api, "get", unexpected)
    monkeypatch.setattr(api, "post", unexpected)
    result = {
        "test_id": "failed-rate-limit", "model_alias": "beatmate-reasoning", "session_id": "saved-session",
        "status": "failed", "error": "LiteLLM SDK inference failed (RateLimitError, HTTP 429).",
        "output": None, "elapsed_seconds": 1, "metrics": {"details": {"http_status": 429}},
    }
    app = AppTest.from_string("from frontend.views.reasoning_test import render\nrender()")
    app.session_state["role"] = "admin"
    app.session_state["reasoning_test_results"] = [result]
    app.run()
    assert not app.exception
    assert any("rate limits or quota" in i.value for i in app.info)
    assert any("Pass 2 only" in i.value for i in app.info)
    assert not any("Revalidate" in b.label or "Save session" in b.label for b in app.button)
    app.run()
    assert not app.exception

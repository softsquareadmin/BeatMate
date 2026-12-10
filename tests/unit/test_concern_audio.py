import copy
import io
import math
import struct
import wave
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from backend.app.ai.prompts import audio_understanding, business_analysis
from backend.app.ai.validation.business import validate_business
from backend.app.ai.validation.results import validate_evidence
from backend.app.core.database import get_db
from backend.app.core.errors import AppError
from backend.app.main import app
from backend.app.models.entities import AnalysisResult, AudioFile, EvidenceRow
from backend.app.schemas.evidence import EvidencePackage
from backend.app.services import concern_audio, media, reports
from frontend.services import api


def timed_package(evidence):
    package = evidence.model_dump(mode="json")
    package["segments"][0].update(start_seconds=0.25, end_seconds=0.5)
    package["segments"][1].update(start_seconds=2.1, end_seconds=2.6)
    return package


@pytest.mark.parametrize("times", [(-1, 2), (2, 1), (1, 1), (1, None), (None, 2), (0, float("inf"))])
def test_invalid_timestamp_pairs_are_rejected(evidence, times):
    package = evidence.model_dump()
    package["segments"][0].update(start_seconds=times[0], end_seconds=times[1])
    with pytest.raises(ValidationError):
        EvidencePackage.model_validate(package)


def test_pass_one_timing_and_pass_two_links_are_preserved(evidence, config, business_analysis):
    package = EvidencePackage.model_validate(timed_package(evidence))
    validate_evidence(package, config.model_dump()["roles"], 3)
    with pytest.raises(AppError, match="duration"):
        validate_evidence(package, config.model_dump()["roles"], 2)
    with pytest.raises(ValidationError, match="recording order"):
        EvidencePackage.model_validate({**timed_package(evidence), "segments": list(reversed(package.model_dump()["segments"]))})
    business_analysis.competitive_objections[0].concern_segment_ids = ["s1"]
    validate_business(business_analysis, config, {}, package)
    business_analysis.competitive_objections[0].concern_segment_ids = ["invented"]
    with pytest.raises(AppError, match="unknown conversation segments"):
        validate_business(business_analysis, config, {}, package)
    request = business_analysis_module_messages(config, package)
    assert '"start_seconds":0.25' in request[1]["content"]
    assert "concern_segment_ids" in request[0]["content"]
    assert "ORIGINAL recording" in audio_understanding.SYSTEM


def business_analysis_module_messages(config, package):
    return business_analysis.messages(config.model_dump(mode="json"), package.model_dump(), {}, {})


def test_ranges_deduplicate_merge_and_exclude_unrelated_speech(evidence):
    package = timed_package(evidence)
    objections = [{"concern_segment_ids": ["s2", "s1", "s1"]}]
    assert concern_audio.concern_ranges(objections, package, 3) == [(0.25, 0.5), (2.1, 2.6)]
    package["segments"][1].update(start_seconds=0.4, end_seconds=0.8)
    assert concern_audio.concern_ranges(objections, package, 3) == [(0.25, 0.8)]


@pytest.mark.parametrize("ids", [[], ["missing"], ["s1", "missing"]])
def test_missing_concern_links_never_guess_a_clip(evidence, ids):
    assert not concern_audio.concern_ranges([{"concern_segment_ids": ids}], timed_package(evidence), 3)


def test_untimed_or_partial_concerns_disable_playback(evidence):
    objections = [{"concern_segment_ids": ["s1"]}]
    assert not concern_audio.concern_ranges(objections, evidence.model_dump(), 3)
    assert not concern_audio.concern_ranges(objections, timed_package(evidence), 0.3)
    assert not concern_audio.concern_ranges([*objections, {"concern_segment_ids": []}], timed_package(evidence), 3)


def tone_recording():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * hz * i / 16000)))
                                 for hz in (440, 880, 1320) for i in range(16000)))
    return stream.getvalue()


def test_ffmpeg_cuts_exact_samples_and_joins_only_requested_parts():
    if not media.media_executable("ffmpeg") or not media.media_executable("ffprobe"):
        pytest.skip("FFmpeg is required for the real clipping test")
    original = tone_recording()
    clip = media.extract_audio_ranges(original, "recording.wav", [(0.25, 0.5), (2.1, 2.6)])
    with wave.open(io.BytesIO(clip)) as wav:
        assert wav.getframerate() == 16000
        assert wav.getnframes() == 12000  # 0.25s + 0.5s; the unrelated middle is excluded.
        samples = struct.unpack("<12000h", wav.readframes(12000))
    for values, hz in ((samples[:4000], 440), (samples[4000:], 1320)):
        crossings = sum(a <= 0 < b for a, b in zip(values, values[1:], strict=False))
        assert abs(crossings * 16000 / len(values) - hz) < 8
    assert original == tone_recording()
    with pytest.raises(AppError, match="outside"):
        media.extract_audio_ranges(original, "recording.wav", [(0, 4)])


def test_backend_clip_service_uses_stored_ranges_and_never_calls_ai(monkeypatch, evidence):
    sid, rid = UUID(int=1), UUID(int=2)
    row = {"row_id": "P1", "competitive_objections": [{"concern_segment_ids": ["s1"]}]}
    presentation = {"competitors": {"market_rows": [row]}}
    concern_audio.attach_concern_audio(presentation, timed_package(evidence), 3)
    monkeypatch.setattr(reports, "report_data", lambda db, session, run: {"presentation": presentation})
    audio = SimpleNamespace(bucket="private", object_path="recording", original_filename="recording.wav")
    db = SimpleNamespace(scalar=lambda query: audio)
    calls = []

    class Storage:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def download(self, bucket, path):
            calls.append((bucket, path))
            return b"original"

    monkeypatch.setattr(concern_audio, "extract_audio_ranges",
                        lambda data, name, ranges: (calls.append((data, name, ranges)) or b"clip"))
    monkeypatch.setattr("backend.app.integrations.litellm.client.llm.complete",
                        lambda *a, **kw: pytest.fail("Playback must never call AI"))
    assert concern_audio.concern_audio(db, sid, rid, "P1", Storage) == b"clip"
    assert calls[-1] == (b"original", "recording.wav", [(0.25, 0.5)])
    with pytest.raises(AppError, match="not found"):
        concern_audio.concern_audio(db, sid, rid, "someone-else", Storage)
    row["audio_available"] = False
    with pytest.raises(AppError):
        concern_audio.concern_audio(db, sid, rid, "P1", Storage)
    assert len(calls) == 2
    monkeypatch.setattr(reports, "report_data", lambda *args: (_ for _ in ()).throw(AppError("Not owned", 404)))
    with pytest.raises(AppError, match="Not owned"):
        concern_audio.concern_audio(db, sid, rid, "P1", Storage)
    assert len(calls) == 2


@pytest.mark.parametrize("same_session", [True, False])
def test_report_audio_uses_the_selected_runs_owned_evidence(monkeypatch, config, business_analysis, evidence, same_session):
    from backend.app.core.analysis_policy import analysis_policy

    sid, rid, eid = UUID(int=1), UUID(int=2), UUID(int=3)
    session = SimpleNamespace(id=sid, store="Store", salesperson="Rep", address="",
                              recording_date=datetime.now(timezone.utc))
    run = SimpleNamespace(id=rid, session_id=sid, config_snapshot=config.model_dump(mode="json"),
                          overall_score=None, analysis_policy_snapshot=analysis_policy(),
                          knowledge_snapshot={}, evidence_id=eid)
    business_analysis.competitive_objections[0].concern_segment_ids = ["s1"]
    result = SimpleNamespace(response=business_analysis.model_dump(mode="json"))
    stored = SimpleNamespace(session_id=sid if same_session else UUID(int=99), package=timed_package(evidence))
    gets = []

    def get(model, row_id):
        gets.append((model, row_id))
        return result if model == AnalysisResult else stored if model == EvidenceRow else None

    def scalar(query):
        return SimpleNamespace(duration_seconds=3) if query.column_descriptions[0]["entity"] == AudioFile else run

    monkeypatch.setattr(reports, "owned", lambda db, model, row_id: session)
    monkeypatch.setattr(reports, "row_dict", lambda row, **kwargs: {})
    report = reports.report_data(SimpleNamespace(get=get, scalar=scalar), sid, rid)
    row = report["presentation"]["competitors"]["market_rows"][0]
    assert row["audio_available"] == same_session
    assert row["audio_ranges"] == ([(0.25, 0.5)] if same_session else [])
    assert (EvidenceRow, eid) in gets


def test_http_and_direct_routes_serve_wav(monkeypatch):
    sid, rid = UUID(int=1), UUID(int=2)
    calls = []
    monkeypatch.setattr(concern_audio, "concern_audio",
                        lambda db, session, run, row: (calls.append((session, run, row)) or b"RIFFtest"))
    app.dependency_overrides[get_db] = lambda: None
    try:
        with TestClient(app) as client:
            response = client.get(f"/api/sessions/{sid}/runs/{rid}/concern-audio", params={"row_id": "P1"})
            assert response.status_code == 200
            assert response.headers["content-type"] == "audio/wav"
            assert response.content == b"RIFFtest"
            assert client.get(f"/api/sessions/{sid}/runs/{rid}/concern-audio").status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)

    @contextmanager
    def connection():
        yield None

    monkeypatch.setattr(api, "_db", connection)
    assert api.get(f"/sessions/{sid}/runs/{rid}/concern-audio", params={"row_id": "P1"}, binary=True) == b"RIFFtest"
    assert calls == [(sid, rid, "P1"), (sid, rid, "P1")]


def test_playback_ui_is_lazy_and_reuses_clip_bytes(monkeypatch, config, business_analysis, evidence):
    from backend.app.core.analysis_policy import analysis_policy
    from backend.app.services.business_report import build_business_report

    business_analysis.competitive_objections[0].concern_segment_ids = ["s1", "s2"]
    presentation = build_business_report(config, business_analysis, {}, analysis_policy())
    concern_audio.attach_concern_audio(presentation, timed_package(evidence), 3)
    calls = []

    def get(path, **kwargs):
        calls.append((path, kwargs))
        assert path.endswith("/concern-audio") and kwargs["binary"]
        return tone_recording()

    monkeypatch.setattr(api, "get", get)
    app_test = AppTest.from_string(
        "import streamlit as st\nfrom frontend.views.report import _competitors\n"
        "_competitors(st.session_state['presentation'], 'test:', True, 'session', 'run')"
    )
    app_test.session_state["presentation"] = copy.deepcopy(presentation)
    app_test.run()
    assert not app_test.exception and not calls
    play = app_test.button(key="test:concern_play:P1")
    assert not play.disabled
    play.click().run()
    assert not app_test.exception and len(calls) == 1
    assert len(app_test.get("audio")) == 1
    app_test.button(key="test:concern_play:P1").click().run()
    assert not app_test.exception and len(calls) == 1
    assert app_test.session_state["presentation"] == presentation

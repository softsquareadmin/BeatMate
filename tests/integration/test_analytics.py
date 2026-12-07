from datetime import datetime, timezone
from uuid import uuid4

import pytest

from backend.app.models.entities import (
    AIUsage,
    AnalysisResult,
    AnalysisRun,
    ConfigurationRow,
    Conversation,
    Organization,
)
from backend.app.repositories import analytics as repo
from backend.app.repositories.common import organization_id
from backend.app.schemas.analytics import AnalyticsFilters
from backend.app.services.analytics import SECTION_TOPICS, report
from backend.app.services.analytics_operations import operations

pytestmark = pytest.mark.integration


def test_analytics_selected_runs_filters_and_queries(db, config, business_analysis, monkeypatch):
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    configuration = ConfigurationRow(
        organization_id=organization_id(), name=config.name, definition=config.model_dump(mode="json")
    )
    db.add(configuration)
    db.flush()

    def add_session(org, test=False):
        session = Conversation(
            organization_id=org,
            idempotency_key=str(uuid4()),
            request_fingerprint="test",
            name="TEST MODE",
            salesperson="Rep",
            store="Shop",
            address="Address",
            language="English",
            conversation_type="Visit",
            territory="",
            recording_date=now,
            consent=False,
            is_test=test,
            status="completed",
        )
        db.add(session)
        db.flush()
        return session

    def add_run(session, status, completed, score):
        run = AnalysisRun(
            session_id=session.id,
            configuration_id=configuration.id,
            config_snapshot=config.model_dump(mode="json"),
            knowledge_snapshot={},
            settings_snapshot={},
            model_alias="TEST MODE",
            status=status,
            completed_at=completed,
            overall_score=score,
            created_at=now,
            visit_outcome="partial_commitment",
        )
        db.add(run)
        db.flush()
        if status == "completed":
            db.add(AnalysisResult(run_id=run.id, response=business_analysis.model_dump(mode="json")))
        return run

    session = add_session(organization_id())
    add_run(session, "completed", now.replace(hour=11), 40)
    latest = add_run(session, "completed", now, 80)
    add_run(session, "failed", None, None)
    test = add_session(organization_id(), True)
    add_run(test, "completed", now, 20)
    other_org = uuid4()
    db.add(Organization(id=other_org, profile={}))
    db.flush()
    other = add_session(other_org)
    add_run(other, "completed", now, 10)
    db.flush()
    filters = AnalyticsFilters(start="2026-12-07", end="2026-12-07")
    selected = repo.sessions(db, filters)
    assert selected["total"] == 1
    assert selected["rows"][0]["run_id"] == str(latest.id)
    baseline = repo.version(db)
    for section in SECTION_TOPICS:
        result = report(db, filters, section)
        assert result.metrics["conversations"].value == 1
        assert result.metrics["score"].value == 80
    assert len(repo.topic(db, filters, "products")) == 4
    product = repo.options(db, filters)["product"][0][0]
    narrowed = filters.model_copy(update={"product": product})
    assert len(repo.topic(db, narrowed, "products")) == 1
    assert len(repo.details(db, narrowed, "products")) == 1
    assert repo.conversations(db, filters)[0]["address"] == "Address"
    missing_territory = filters.model_copy(update={"territory_missing": True})
    assert repo.conversations(db, filters)[0]["commercial_assessable"] == 1
    for recorded, identified in (
        ("", False),
        (" n/a ", False),
        ("UnAsSiGnEd", False),
        ("North", True),
        ("north", True),
    ):
        session.territory = recorded
        db.flush()
        assert repo.sessions(db, missing_territory)["total"] == (0 if identified else 1)
        assert len(repo.details(db, missing_territory, "products")) == (0 if identified else 4)
        territory_report = report(db, filters, "territories")
        assert territory_report.metrics["territories"].value == int(identified)
        assert territory_report.datasets["territory_context"][0]["unassigned_conversations"] == (
            0 if identified else 1
        )
        assert territory_report.datasets["territory_ranked"] == []
    session.territory = ""
    db.flush()
    retailer_insights = repo.topic(db, filters, "retailer_insights")
    concern = retailer_insights[0]["item"]["category"]
    concern_filter = filters.model_copy(update={"concern": concern})
    assert repo.sessions(db, concern_filter)["total"] == 1
    assert all(r["item"]["category"] == concern for r in repo.topic(db, concern_filter, "retailer_insights"))
    assert all(
        r["item"]["category"] == concern for r in repo.details(db, concern_filter, "retailer_insights")
    )
    schemes = repo.topic(db, filters, "schemes")
    scheme_key = "unmatched:" + " ".join(schemes[0]["item"]["scheme_name"].lower().split())
    scoped_scheme = filters.model_copy(update={"scheme": scheme_key})
    assert len(repo.topic(db, scoped_scheme, "schemes")) == 1
    assert len(repo.details(db, scoped_scheme, "schemes")) == 1
    assert repo.details(db, scoped_scheme, "schemes")[0]["related_products"]
    from copy import deepcopy

    saved = db.get(AnalysisResult, latest.id)
    response = deepcopy(saved.response)
    response["schemes"][0].update(eligibility_status="eligible", accuracy="mismatch")
    response["missed_schemes"].append(
        {
            "missed_scheme_id": "MISSED_ONLY",
            "catalogue_scheme_id": "missed-only-catalogue",
            "product_ids": [],
            "eligibility_status": "eligible",
            "reason": "TEST MODE eligible offer was not communicated",
        }
    )
    # Multiple brands and unlinked objections in the same visit must not leak
    # into a selected competitor's profile or a product–competitor cell.
    second_competitor = deepcopy(response["competitors"][0])
    second_competitor.update(competitor_id="C2", competitor_name="Other Rival", own_product_id="P2")
    alias_competitor = deepcopy(response["competitors"][0])
    alias_competitor.update(competitor_id="C3", competitor_name="Test Alternate", own_product_id="P3")
    response["competitors"].extend([second_competitor, alias_competitor])
    second_objection = deepcopy(response["competitive_objections"][0])
    second_objection.update(objection_id="CO2", competitor_id="C2", product_id="P2", resolution="unresolved")
    unlinked_objection = deepcopy(second_objection)
    unlinked_objection.update(objection_id="CO3", competitor_id=None, product_id=None, resolution="unknown")
    response["competitive_objections"].extend([second_objection, unlinked_objection])
    saved.response = response
    latest.knowledge_snapshot = {
        "schemes": [{"id": "missed-only-catalogue", "name": "Approved test promotion"}]
    }
    db.flush()
    from backend.app.services import analytics as analytics_service

    with monkeypatch.context() as patch:
        rules = {**analytics_service.policy(), "competitor_aliases": {"test alternate": "test competitor"}}
        patch.setattr(analytics_service, "policy", lambda: rules)
        competitor_filter = filters.model_copy(update={"competitor": "test competitor"})
        assert len(repo.topic(db, competitor_filter, "competitors")) == 2
        competitor_details = repo.details(db, competitor_filter, "competitors")
        assert len(competitor_details) == 2
        assert all(r["own_product_name"] for r in competitor_details)
        assert len(repo.topic(db, competitor_filter, "competitive_objections")) == 1
        objection_details = repo.details(db, competitor_filter, "competitive_objections")
        assert len(objection_details) == 1
        assert objection_details[0]["linked_competitor_name"] == "Test Competitor"
        assert repo.conversations(db, filters)[0]["competitor_assessable"] == 1
        products = repo.topic(db, filters, "products")
        rava_key = next(r["product_key"] for r in products if r["item"]["product_id"] == "P1")
        maida_key = next(r["product_key"] for r in products if r["item"]["product_id"] == "P2")
        assert repo.sessions(db, competitor_filter.model_copy(update={"product": maida_key}))["total"] == 0
        pair = competitor_filter.model_copy(update={"product": rava_key})
        assert repo.sessions(db, pair)["total"] == 1
        assert len(repo.details(db, pair, "competitors")) == 1
        assert len(repo.details(db, pair, "competitive_objections")) == 1
        assert report(db, filters, "competitors").metrics["brands"].value == 2
    missed_filter = filters.model_copy(update={"scheme": "missed-only-catalogue", "scheme_gap": "missed"})
    assert repo.sessions(db, missed_filter)["total"] == 1
    assert repo.topic(db, missed_filter, "schemes") == []
    missed_rows = repo.topic(db, missed_filter, "missed_schemes")
    assert len(missed_rows) == 1
    assert missed_rows[0]["catalogue_scheme_name"] == "Approved test promotion"
    assert (
        repo.details(db, missed_filter, "missed_schemes")[0]["catalogue_scheme_name"]
        == "Approved test promotion"
    )
    mismatch_filter = filters.model_copy(update={"scheme_gap": "mismatch"})
    assert len(repo.topic(db, mismatch_filter, "schemes")) == 1
    assert repo.details(db, mismatch_filter, "missed_schemes") == []
    assert repo.sessions(db, filters.model_copy(update={"territory": "Missing"}))["total"] == 0
    assert (
        repo.sessions(
            db,
            filters.model_copy(
                update={"start": filters.start.replace(day=8), "end": filters.end.replace(day=8)}
            ),
        )["total"]
        == 0
    )
    assert repo.sessions(db, filters, page=2)["total"] == 1
    ops = operations(db, filters)
    assert ops["latency"]["runs"] == 3
    assert ops["latency"]["completed"] == 2
    assert ops["costs"] == []
    db.add(
        AIUsage(
            session_id=session.id,
            run_id=latest.id,
            stage="pass2",
            model_alias="TEST MODE",
            cost=None,
            input_tokens=None,
            output_tokens=None,
            duration_seconds=1,
            retry_count=1,
            status="failed",
            details={"cost_type": "unavailable"},
            created_at=now,
        )
    )
    db.flush()
    ops = operations(db, filters)
    assert ops["costs"][0]["cost"] is None
    assert ops["costs"][0]["input_tokens"] is None
    assert ops["costs"][0]["retried"] == 1
    from fastapi.testclient import TestClient

    from backend.app.core.database import get_db
    from backend.app.main import app

    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            for section in SECTION_TOPICS:
                response = client.get(f"/api/analytics/{section}?start=2026-12-07&end=2026-12-07")
                assert response.status_code == 200
                assert response.json()["metrics"]["conversations"]["value"] == 1
            unassigned = client.get(
                "/api/analytics/territories?start=2026-12-07&end=2026-12-07&territory_missing=true"
            )
            assert unassigned.status_code == 200
            assert unassigned.json()["metrics"]["territories"]["value"] == 0
            assert unassigned.json()["datasets"]["territory_context"][0]["unassigned_conversations"] == 1
    finally:
        app.dependency_overrides.clear()
    latest.status = "failed"
    db.flush()
    assert repo.version(db) != baseline

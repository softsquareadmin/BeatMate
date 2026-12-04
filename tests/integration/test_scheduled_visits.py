from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from backend.app.models.entities import ScheduledVisit
from backend.app.repositories.common import organization_id
from scripts.setup_visits import apply_setup

pytestmark = pytest.mark.integration


def test_setup_preserves_manual_status_edits_and_rejects_invalid_modes(db, pg_engine):
    day = date(2026, 12, 4)
    db.commit()
    with pg_engine.begin() as connection:
        assert len(apply_setup(connection, organization_id(), day)) == 6
    rows = list(db.scalars(select(ScheduledVisit).order_by(ScheduledVisit.visit_time)))
    assert len(rows) == 6
    assert [row.status for row in rows] == ["completed", "completed"] + ["pending"] * 4
    db.execute(text("UPDATE scheduled_visits SET status='completed' WHERE id=:id"), {"id": rows[2].id})
    db.commit()
    with pg_engine.begin() as connection:
        assert apply_setup(connection, organization_id(), day) == []
    db.expire_all()
    assert db.get(ScheduledVisit, rows[2].id).status == "completed"
    rows[2].session_mode = "invalid"
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

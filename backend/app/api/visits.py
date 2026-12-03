from datetime import date

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.models.entities import ScheduledVisit
from backend.app.repositories.common import organization_id, row_dict

router = APIRouter(prefix="/visits", tags=["Scheduled visits"])


@router.get("")
def visits(visit_date: date, db: Session = Depends(get_db)):
    rows = db.scalars(select(ScheduledVisit).where(
        ScheduledVisit.organization_id == organization_id(), ScheduledVisit.visit_date == visit_date,
    ).order_by(ScheduledVisit.created_at, ScheduledVisit.id))
    return [row_dict(row) for row in rows]

from uuid import UUID

from sqlalchemy import func, select, true
from sqlalchemy.orm import Session

from backend.app.core.errors import AppError
from backend.app.core.settings import get_settings
from backend.app.models.entities import Conversation, PlatformRow, ScheduledVisit


def organization_id():
    return get_settings().active_organization_id


def demo_mode_expression():
    saved = select(PlatformRow.settings["demo_mode"].as_boolean()).where(
        PlatformRow.organization_id == organization_id(),
    ).scalar_subquery()
    return func.coalesce(saved, true())


def get_demo_mode(db):
    return db.scalar(select(demo_mode_expression()))


def demo_scope(model):
    return model.is_demo == demo_mode_expression()


def owned(db: Session, model, row_id: UUID, lock=False):
    query = select(model).where(model.id == row_id, model.organization_id == organization_id())
    if model in (Conversation, ScheduledVisit):
        query = query.where(demo_scope(model))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = db.scalar(query)
    if not row:
        raise AppError("Record not found", 404, "not_found")
    return row


def row_dict(row, exclude=()):
    return {
        column.name: getattr(row, column.name)
        for column in row.__table__.columns
        if column.name not in exclude
    }

from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.app.integrations.litellm.client import LLMError, llm
from backend.app.models.entities import GatewayFile, utcnow


def cleanup(engine):
    """Retry pending cleanup and files abandoned by an interrupted worker."""
    with Session(engine) as db:
        rows = db.scalars(
            select(GatewayFile)
            .where(
                or_(
                    GatewayFile.status == "pending",
                    (GatewayFile.status == "active")
                    & (GatewayFile.created_at < utcnow() - timedelta(hours=1)),
                )
            )
            .with_for_update(skip_locked=True)
            .limit(10)
        ).all()
        for row in rows:
            try:
                llm.delete_file(row.file_id)
                row.status = "deleted"
            except LLMError:
                row.status = "pending"
        db.commit()

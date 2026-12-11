"""Dry run by default; --apply deletes eligible sessions and storage objects."""

import argparse
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import engine
from backend.app.models.entities import Conversation, utcnow
from backend.app.repositories.common import demo_scope, organization_id
from backend.app.services.sessions import delete_session, platform_settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Permanently delete expired data")
    args = parser.parse_args()
    with Session(engine(), expire_on_commit=False) as db:
        cutoff = utcnow() - timedelta(days=platform_settings(db).retention_days)
        ids = db.scalars(
            select(Conversation.id).where(
                Conversation.organization_id == organization_id(), demo_scope(Conversation),
                Conversation.created_at < cutoff,
            )
        ).all()
        print(
            f"{len(ids)} expired sessions. {'Applying deletion.' if args.apply else 'Dry run; add --apply to delete.'}"
        )
        for session_id in ids:
            print(session_id)
            if args.apply:
                try:
                    delete_session(db, session_id)
                except Exception as error:
                    db.rollback()
                    print(
                        f"  Deferred ({type(error).__name__}); retry after active jobs finish or Storage is restored."
                    )


if __name__ == "__main__":
    main()

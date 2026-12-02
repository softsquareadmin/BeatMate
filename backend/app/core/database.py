from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.core.errors import AppError
from backend.app.core.settings import get_settings


@lru_cache
def engine():
    url = get_settings().database_url
    if not url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise AppError(
            "Configure DATABASE_URL with your Supabase PostgreSQL connection, then run the SQL setup scripts.",
            503,
            "database_not_configured",
        )
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(
        url, pool_pre_ping=True, pool_size=5, max_overflow=5, connect_args={"connect_timeout": 10}
    )


def get_db():
    with Session(engine(), expire_on_commit=False) as db:
        yield db

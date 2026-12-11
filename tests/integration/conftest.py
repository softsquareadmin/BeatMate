import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend.app.core.settings import get_settings
from backend.app.models.entities import Base, Organization, PlatformRow
from backend.app.repositories.common import organization_id


@pytest.fixture(scope="session")
def pg_engine():
    url = os.environ.get("BEATMATE_TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set BEATMATE_TEST_DATABASE_URL to a disposable PostgreSQL database; SQLite is never used"
        )
    if not url.startswith("postgresql"):
        pytest.fail("Integration tests require PostgreSQL")
    schema = "beatmate_test_" + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    instance = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})
    Base.metadata.create_all(instance)
    yield instance
    instance.dispose()
    # Delete only the UUID-named test schema we created, never public or application tables.
    assert schema.startswith("beatmate_test_") and len(schema) == len("beatmate_test_") + 32
    with admin.begin() as conn:
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    admin.dispose()


@pytest.fixture
def db(pg_engine):
    # Separate tests use real committed transactions, required for worker claim/recovery tests.
    with Session(pg_engine, expire_on_commit=False) as session:
        if not session.get(Organization, organization_id()):
            session.add(
                Organization(
                    id=organization_id(),
                    profile={
                        "name": "TEST MODE organization",
                        "industry": "FMCG",
                        "business_type": "Test",
                        "aliases": [],
                        "context": "Synthetic integration test",
                        "report_language": "English",
                    },
                )
            )
            session.commit()
        defaults = get_settings()
        session.add(PlatformRow(organization_id=organization_id(), settings={
            "audio_model": defaults.default_audio_model_alias,
            "reasoning_model": defaults.default_reasoning_model_alias,
            "demo_mode": False, "analytics_data_source": "Live data",
        }))
        session.commit()
        yield session
        session.rollback()
        # Test data only, in the isolated schema.
        for table in reversed(Base.metadata.sorted_tables):
            session.execute(table.delete())
        session.commit()

from pathlib import Path

import pytest
from sqlalchemy import select, text

from backend.app.models.entities import ConfigurationRow, ConfigVersion

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]


def test_setup_scripts_repeat_without_overwriting_edits(db, pg_engine):
    # Supabase provides these roles. Plain PostgreSQL test clusters may not.
    roles = set(db.scalars(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")))
    schema = (ROOT / "database/schema.sql").read_text(encoding="utf-8")
    if roles != {"anon", "authenticated"}:
        schema = "\n".join(line for line in schema.splitlines() if not line.startswith("REVOKE ALL ON TABLE"))
    seed = (ROOT / "database/seed.sql").read_text(encoding="utf-8")
    db.commit()
    with pg_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        for _ in range(2):
            connection.exec_driver_sql(schema)
            connection.exec_driver_sql(seed)
    row = db.scalar(select(ConfigurationRow))
    row.name = "Administrator-edited configuration"
    db.commit()
    with pg_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql(seed)
    db.expire_all()
    assert db.get(ConfigurationRow, row.id).name == "Administrator-edited configuration"
    version = ConfigVersion(configuration_id=row.id, version=1, definition=row.definition)
    db.add(version)
    db.commit()
    with pytest.raises(Exception, match="immutable"):
        db.execute(text("UPDATE configuration_versions SET version=2 WHERE id=:id"), {"id": version.id})
        db.commit()
    db.rollback()

from copy import deepcopy

from sqlalchemy import func, select

from backend.app.core.errors import AppError
from backend.app.models.entities import AnalysisRun, ConfigurationRow, ConfigVersion, utcnow
from backend.app.repositories.common import organization_id, owned, row_dict
from backend.app.schemas.configuration import Configuration


def configuration_payload(row):
    data = row_dict(row)
    data["definition"] = Configuration.model_validate(row.definition).model_dump(mode="json")
    return data


def create(db, definition: Configuration):
    row = ConfigurationRow(
        organization_id=organization_id(), name=definition.name, definition=definition.model_dump(mode="json")
    )
    db.add(row)
    db.commit()
    return configuration_payload(row)


def update(db, config_id, payload):
    row = owned(db, ConfigurationRow, config_id, lock=True)
    if row.revision != payload.expected_revision:
        raise AppError(
            "This configuration changed in another window. Reload before saving.", 409, "revision_conflict"
        )
    row.definition = payload.definition.model_dump(mode="json")
    row.name = payload.definition.name
    row.revision += 1
    row.updated_at = utcnow()
    db.commit()
    return configuration_payload(row)


def publish(db, config_id, expected_revision):
    row = owned(db, ConfigurationRow, config_id, lock=True)
    if row.revision != expected_revision:
        raise AppError("Save or reload the latest draft before publishing.", 409)
    config = Configuration.model_validate(row.definition)
    issues = config.publish_issues()
    if issues:
        raise AppError(" ".join(issues))
    latest = db.scalar(
        select(ConfigVersion)
        .where(ConfigVersion.configuration_id == row.id)
        .order_by(ConfigVersion.version.desc())
        .limit(1)
    )
    if latest and latest.definition == row.definition:
        return row_dict(latest)
    row.published_version += 1
    version = ConfigVersion(
        configuration_id=row.id, version=row.published_version, definition=deepcopy(row.definition)
    )
    db.add(version)
    db.commit()
    return row_dict(version)


def delete(db, config_id):
    row = owned(db, ConfigurationRow, config_id, lock=True)
    if db.scalar(select(func.count()).select_from(AnalysisRun).where(AnalysisRun.configuration_id == row.id)):
        raise AppError("This configuration is referenced by historical reports and cannot be deleted.", 409)
    db.delete(row)
    db.commit()

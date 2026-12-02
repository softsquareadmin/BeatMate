from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.models.entities import ConfigurationRow, ConfigVersion
from backend.app.repositories.common import organization_id, owned, row_dict
from backend.app.schemas.configuration import Configuration, ConfigWrite, StrictModel
from backend.app.services import configurations as service
from backend.app.services.defaults import default_configuration

router = APIRouter(prefix="/configurations", tags=["Configurations"])


class NewConfiguration(StrictModel):
    name: str = "New configuration"


class PublishRequest(StrictModel):
    expected_revision: int


@router.get("")
def list_configurations(published_only: bool = False, db: Session = Depends(get_db)):
    query = (
        select(ConfigurationRow)
        .where(ConfigurationRow.organization_id == organization_id())
        .order_by(ConfigurationRow.updated_at.desc())
    )
    if published_only:
        query = query.where(ConfigurationRow.published_version > 0)
    rows = db.scalars(query).all()
    return [service.configuration_payload(row) for row in rows]


@router.post("", status_code=201)
def create(payload: NewConfiguration, db: Session = Depends(get_db)):
    return service.create(db, default_configuration(payload.name))


@router.post("/validate")
def validate(definition: Configuration):
    issues = definition.publish_issues()
    return {"valid": not issues, "issues": issues}


@router.get("/{configuration_id}")
def get(configuration_id: UUID, db: Session = Depends(get_db)):
    return service.configuration_payload(owned(db, ConfigurationRow, configuration_id))


@router.put("/{configuration_id}")
def update(configuration_id: UUID, payload: ConfigWrite, db: Session = Depends(get_db)):
    return service.update(db, configuration_id, payload)


@router.delete("/{configuration_id}")
def delete(configuration_id: UUID, db: Session = Depends(get_db)):
    service.delete(db, configuration_id)
    return {"deleted": True}


@router.post("/{configuration_id}/duplicate", status_code=201)
def duplicate(configuration_id: UUID, definition: Configuration | None = None, db: Session = Depends(get_db)):
    row = owned(db, ConfigurationRow, configuration_id)
    definition = definition or Configuration.model_validate(row.definition)
    definition.name += " (copy)"
    return service.create(db, definition)


@router.post("/{configuration_id}/publish")
def publish(configuration_id: UUID, payload: PublishRequest, db: Session = Depends(get_db)):
    return service.publish(db, configuration_id, payload.expected_revision)


@router.get("/{configuration_id}/versions")
def versions(configuration_id: UUID, db: Session = Depends(get_db)):
    owned(db, ConfigurationRow, configuration_id)
    return [
        row_dict(v)
        for v in db.scalars(
            select(ConfigVersion)
            .where(ConfigVersion.configuration_id == configuration_id)
            .order_by(ConfigVersion.version.desc())
        )
    ]

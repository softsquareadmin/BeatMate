from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.integrations.litellm.client import llm
from backend.app.models.entities import PlatformRow
from backend.app.repositories.common import organization_id
from backend.app.schemas.configuration import PlatformSettings
from backend.app.services.sessions import platform_settings

router = APIRouter(prefix="/platform", tags=["Platform Administration"])


@router.get("/models")
def models(refresh: bool = False):
    return llm.discover(refresh)


@router.get("/llm-status")
def status():
    return llm.discover()


@router.get("/settings")
def settings(db: Session = Depends(get_db)):
    return platform_settings(db)


@router.put("/settings")
def save(payload: PlatformSettings, db: Session = Depends(get_db)):
    llm.require_model(payload.audio_model, "pass1")
    llm.require_model(payload.reasoning_model, "pass2")
    row = db.get(PlatformRow, organization_id())
    if not row:
        row = PlatformRow(organization_id=organization_id(), settings=payload.model_dump())
        db.add(row)
    else:
        row.settings = payload.model_dump()
    db.commit()
    return payload

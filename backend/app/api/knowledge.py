from uuid import UUID

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.errors import AppError
from backend.app.models.entities import Organization, utcnow
from backend.app.repositories.common import organization_id, owned, row_dict
from backend.app.schemas.knowledge import Company, Product, Scheme
from backend.app.services.knowledge import CATALOGUES, csv_export, parse_csv

router = APIRouter(prefix="/knowledge", tags=["Business Knowledge"])


def catalogue(kind):
    if kind not in CATALOGUES:
        raise AppError("Unknown catalogue", 404)
    return CATALOGUES[kind]


@router.get("/company")
def company(db: Session = Depends(get_db)):
    row = db.get(Organization, organization_id())
    if not row:
        raise AppError("Active organization is missing; run database/seed.sql.", 503)
    return row.profile


@router.put("/company")
def save_company(payload: Company, db: Session = Depends(get_db)):
    row = db.get(Organization, organization_id())
    if not row:
        raise AppError("Active organization is missing; run database/seed.sql.", 503)
    row.profile, row.updated_at = payload.model_dump(mode="json"), utcnow()
    db.commit()
    return row.profile


@router.get("/{kind}")
def list_records(kind: str, db: Session = Depends(get_db)):
    model, _ = catalogue(kind)
    return [
        row_dict(row)
        for row in db.scalars(
            select(model).where(model.organization_id == organization_id()).order_by(model.name)
        )
    ]


@router.post("/products", status_code=201)
def add_product(payload: Product, db: Session = Depends(get_db)):
    return add_record("products", payload, db)


@router.post("/schemes", status_code=201)
def add_scheme(payload: Scheme, db: Session = Depends(get_db)):
    return add_record("schemes", payload, db)


def add_record(kind, payload, db):
    model, _ = catalogue(kind)
    row = model(organization_id=organization_id(), name=payload.name, data=payload.model_dump(mode="json"))
    db.add(row)
    db.commit()
    return row_dict(row)


@router.put("/products/{record_id}")
def update_product(record_id: UUID, payload: Product, db: Session = Depends(get_db)):
    return update_record("products", record_id, payload, db)


@router.put("/schemes/{record_id}")
def update_scheme(record_id: UUID, payload: Scheme, db: Session = Depends(get_db)):
    return update_record("schemes", record_id, payload, db)


def update_record(kind, record_id, payload, db):
    model, _ = catalogue(kind)
    row = owned(db, model, record_id, lock=True)
    row.name, row.data = payload.name, payload.model_dump(mode="json")
    db.commit()
    return row_dict(row)


@router.delete("/{kind}/{record_id}")
def delete_record(kind: str, record_id: UUID, db: Session = Depends(get_db)):
    model, _ = catalogue(kind)
    db.delete(owned(db, model, record_id, lock=True))
    db.commit()
    return {"deleted": True}


@router.get("/{kind}/csv/export")
def export(kind: str, db: Session = Depends(get_db)):
    model, schema = catalogue(kind)
    rows = db.scalars(
        select(model).where(model.organization_id == organization_id()).order_by(model.name)
    ).all()
    return Response(
        csv_export(rows, schema),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{kind}.csv"'},
    )


@router.post("/{kind}/csv/import")
def import_csv(kind: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    model, schema = catalogue(kind)
    records = parse_csv(file.file.read(5 * 1024 * 1024 + 1), schema)
    # Atomic append. Identity-based edits use CRUD, never guess that duplicate names are the same SKU.
    for record in records:
        db.add(
            model(organization_id=organization_id(), name=record.name, data=record.model_dump(mode="json"))
        )
    db.commit()
    return {"imported": len(records), "mode": "append"}

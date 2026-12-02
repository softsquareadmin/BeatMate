import csv
import io
from datetime import date

from pydantic import ValidationError
from sqlalchemy import select

from backend.app.core.errors import AppError
from backend.app.models.entities import Organization, ProductRow, SchemeRow
from backend.app.repositories.common import organization_id
from backend.app.schemas.knowledge import Product, Scheme

CATALOGUES = {"products": (ProductRow, Product), "schemes": (SchemeRow, Scheme)}


def snapshot(db, recording_date: date, territory=""):
    org = db.get(Organization, organization_id())
    if not org:
        raise AppError("Active organization is missing. Run database/seed.sql in Supabase.", 503)
    products = [
        {**r.data, "id": str(r.id)}
        for r in db.scalars(
            select(ProductRow).where(ProductRow.organization_id == org.id).order_by(ProductRow.id)
        )
    ]
    schemes = []
    for row in db.scalars(
        select(SchemeRow).where(SchemeRow.organization_id == org.id).order_by(SchemeRow.id)
    ):
        item = Scheme.model_validate(row.data)
        if item.start_date and item.start_date > recording_date:
            continue
        if item.end_date and item.end_date < recording_date:
            continue
        if item.territory and (not territory or item.territory.casefold() != territory.casefold()):
            continue
        schemes.append({**row.data, "id": str(row.id)})
    return {
        "company": org.profile,
        "products": products,
        "schemes": schemes,
        "as_of": recording_date.isoformat(),
        "territory": territory,
        "scheme_scope_note": "Territory-specific schemes are excluded when session territory is unknown. Unverified spoken offers cannot be judged as accurate or inaccurate.",
    }


def csv_export(rows, schema):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(schema.model_fields))
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                k: csv_safe(" | ".join(v) if isinstance(v, list) else (v if v is not None else ""))
                for k, v in row.data.items()
            }
        )
    return stream.getvalue().encode("utf-8-sig")


def csv_safe(value):
    # Prevent formula execution when CSVs are opened in spreadsheets.
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def parse_csv(content: bytes, schema):
    if len(content) > 5 * 1024 * 1024:
        raise AppError("CSV imports are limited to 5 MB")
    try:
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
        if not reader.fieldnames or "name" not in reader.fieldnames:
            raise AppError("CSV requires a name column")
        if set(reader.fieldnames) - set(schema.model_fields):
            raise AppError("CSV contains unknown columns. Download an export for the expected headings.")
        records = []
        for number, row in enumerate(reader, 2):
            if number > 10001:
                raise AppError("CSV imports are limited to 10,000 rows")
            if None in row or any(v is None for v in row.values()):
                raise AppError(f"CSV row {number} has an incorrect number of fields")
            for field in ("aliases", "packs"):
                if field in row:
                    row[field] = [v.strip() for v in row[field].split("|") if v.strip()]
            for field in ("start_date", "end_date"):
                if field in row and not row[field]:
                    row[field] = None
            try:
                records.append(schema.model_validate(row))
            except ValidationError as error:
                raise AppError(f"CSV row {number}: " + "; ".join(e["msg"] for e in error.errors())) from error
        if not records:
            raise AppError("CSV has no records")
        return records
    except UnicodeDecodeError as error:
        raise AppError("Use a UTF-8 encoded CSV file") from error

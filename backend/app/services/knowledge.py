import csv
import io
from datetime import date, datetime
from zipfile import BadZipFile, ZipFile

from pydantic import ValidationError
from sqlalchemy import select

from backend.app.core.errors import AppError
from backend.app.models.entities import Organization, ProductRow, SchemeRow
from backend.app.repositories.common import organization_id, owned
from backend.app.schemas.knowledge import Product, Scheme
from backend.app.services.outlets import outlet_type as normalize_outlet_type
from backend.app.services.outlets import scheme_outlets

CATALOGUES = {"products": (ProductRow, Product), "schemes": (SchemeRow, Scheme)}


def delete_schemes(db, selection):
    record_ids = sorted(set(selection.ids), key=str)
    rows = [owned(db, SchemeRow, record_id, lock=True) for record_id in record_ids]
    for row in rows:
        db.delete(row)
    db.commit()
    return {"deleted": len(rows)}


def snapshot(db, recording_date: date, territory="", outlet_type="retailer"):
    selected_outlet = normalize_outlet_type(outlet_type)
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
        applicable_outlets = scheme_outlets(item)
        if selected_outlet not in applicable_outlets:
            continue
        schemes.append({**row.data, "id": str(row.id), "applicable_outlet_types": list(applicable_outlets)})
    return {
        "company": org.profile,
        "products": products,
        "schemes": schemes,
        "as_of": recording_date.isoformat(),
        "territory": territory,
        "outlet_type": selected_outlet,
        "scheme_scope_note": "Schemes are filtered by recording date, territory and the selected outlet type. Prorated (whole slabs) applies to wholesalers; Cascade slab applies to retailers; Slab applies to both. Territory-specific schemes are excluded when session territory is unknown. Unverified spoken offers cannot be judged as accurate or inaccurate.",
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


def validate_import_headers(headers, schema, file_type):
    if not headers or "name" not in headers:
        raise AppError(f"{file_type} requires a name column")
    if len(set(headers)) != len(headers):
        raise AppError(f"{file_type} contains duplicate column headings")
    if set(headers) - set(schema.model_fields):
        raise AppError(f"{file_type} contains unknown columns. Download an export for the expected headings.")


def validate_import_record(row, number, schema, file_type):
    for field in ("aliases", "packs"):
        if field in row:
            row[field] = [value.strip() for value in row[field].split("|") if value.strip()]
    for field in ("start_date", "end_date"):
        if field in row and not row[field]:
            row[field] = None
    try:
        return schema.model_validate(row)
    except ValidationError as error:
        messages = []
        for detail in error.errors():
            field = ".".join(str(part) for part in detail["loc"])
            message = (f"column '{field}': " if field else "") + detail["msg"]
            if detail["type"] == "string_too_long" and isinstance(detail.get("input"), str):
                message += f" (received {len(detail['input'])} characters)"
            messages.append(message)
        raise AppError(f"{file_type} row {number}: " + "; ".join(messages)) from error


def parse_csv(content: bytes, schema):
    if len(content) > 5 * 1024 * 1024:
        raise AppError("CSV imports are limited to 5 MB")
    try:
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
        validate_import_headers(reader.fieldnames, schema, "CSV")
        records = []
        for number, row in enumerate(reader, 2):
            if number > 10001:
                raise AppError("CSV imports are limited to 10,000 rows")
            if None in row or any(v is None for v in row.values()):
                raise AppError(f"CSV row {number} has an incorrect number of fields")
            records.append(validate_import_record(row, number, schema, "CSV"))
        if not records:
            raise AppError("CSV has no records")
        return records
    except UnicodeDecodeError as error:
        raise AppError("Use a UTF-8 encoded CSV file") from error


def parse_excel(content: bytes, schema):
    from openpyxl import load_workbook

    if len(content) > 5 * 1024 * 1024:
        raise AppError("Excel imports are limited to 5 MB")
    try:
        with ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 50 * 1024 * 1024:
                raise AppError("Excel workbook contents are too large to import")
    except BadZipFile as error:
        raise AppError("Unable to read Excel file. Upload a valid .xlsx workbook.") from error
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False)
    except Exception as error:
        raise AppError("Unable to read Excel file. Upload a valid .xlsx workbook.") from error
    try:
        if not workbook.worksheets:
            raise AppError("Excel file requires a worksheet")
        sheet = workbook.worksheets[0]
        rows = sheet.iter_rows()
        header_cells = next(rows, ())
        headers = [str(cell.value).strip() if cell.value is not None else "" for cell in header_cells]
        while headers and not headers[-1]:
            headers.pop()
        validate_import_headers(headers, schema, "Excel")
        records = []
        for number, cells in enumerate(rows, 2):
            if number > 10001:
                raise AppError("Excel imports are limited to 10,000 rows")
            if all(cell.value is None or cell.value == "" for cell in cells):
                continue
            if any(cell.value is not None for cell in cells[len(headers):]):
                raise AppError(f"Excel row {number} has data without a column heading")
            row = {}
            for field, cell in zip(headers, cells[:len(headers)], strict=True):
                if cell.data_type == "f":
                    raise AppError(f"Excel row {number}: replace formulas with values before importing")
                value = cell.value
                if field in ("start_date", "end_date") and isinstance(value, (date, datetime)):
                    value = value.date() if isinstance(value, datetime) else value
                    value = value.isoformat()
                row[field] = "" if value is None else str(value)
            records.append(validate_import_record(row, number, schema, "Excel"))
        if not records:
            raise AppError("Excel file has no records")
        return records
    except AppError:
        raise
    except Exception as error:
        raise AppError("Unable to read Excel file. Upload a valid .xlsx workbook.") from error
    finally:
        workbook.close()

import io
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import httpx
import pytest
from openpyxl import Workbook
from pydantic import ValidationError

from backend.app.core.errors import AppError
from backend.app.core.settings import Settings
from backend.app.integrations.supabase.storage import CHUNK, Storage
from backend.app.repositories import common
from backend.app.schemas.knowledge import Product, Scheme, SchemeSelection
from backend.app.services.knowledge import csv_export, csv_safe, delete_schemes, parse_csv, parse_excel
from backend.app.services.media import inspect_audio


def storage(handler):
    settings = Settings(
        _env_file=None, supabase_url="https://test.supabase.co", supabase_service_role_key="TEST-SERVICE-KEY"
    )
    return Storage(settings, httpx.Client(transport=httpx.MockTransport(handler)))


def test_valid_audio_metadata(wav_bytes):
    info = inspect_audio(io.BytesIO(wav_bytes), "recording.wav", 100000)
    assert info["duration_seconds"] == 1
    assert len(info["checksum"]) == 64


def test_forged_extension_rejected():
    with pytest.raises(AppError, match="contents"):
        inspect_audio(io.BytesIO(b"not a wav file"), "fake.wav", 100000)


def test_size_checked_server_side(wav_bytes):
    with pytest.raises(AppError, match="limit"):
        inspect_audio(io.BytesIO(wav_bytes), "recording.wav", 100)


def test_private_bucket_required():
    with storage(lambda _: httpx.Response(200, json={"public": True})) as client:
        with pytest.raises(AppError, match="private"):
            client.effective_limit("recordings")


def test_bucket_limit_is_respected():
    with storage(lambda _: httpx.Response(200, json={"public": False, "file_size_limit": 500})) as client:
        with pytest.raises(AppError, match="bucket limit"):
            client.upload("recordings", "safe/path.wav", io.BytesIO(b"a" * 600), 600, "audio/wav")


def test_large_upload_uses_tus_with_chunk_offsets():
    offsets = []

    def handler(request):
        if "/bucket/" in request.url.path:
            return httpx.Response(200, json={"public": False, "file_size_limit": 20000000})
        if request.method == "POST":
            assert "Upload-Metadata" in request.headers
            return httpx.Response(
                201, headers={"location": "https://test.supabase.co/storage/v1/upload/resumable/test"}
            )
        offset = int(request.headers["upload-offset"])
        offsets.append(offset)
        return httpx.Response(204, headers={"upload-offset": str(offset + len(request.content))})

    with storage(handler) as client:
        size = CHUNK + 200
        client.upload(
            "recordings", "org/session/original/recording.mp3", io.BytesIO(b"a" * size), size, "audio/mpeg"
        )
    assert offsets == [0, CHUNK]


def test_signed_url_has_short_expiry():
    def handler(request):
        assert b'"expiresIn":300' in request.content
        return httpx.Response(200, json={"signedURL": "/object/sign/recordings/path?token=TEST"})

    with storage(handler) as client:
        assert client.signed_url("recordings", "path").startswith(
            "https://test.supabase.co/storage/v1/object/sign/"
        )


def test_csv_atomic_validation():
    with pytest.raises(AppError, match="row 3"):
        parse_csv(b"name,brand\nRava,Naga\n,Naga\n", Product)
    result = parse_csv(b"name,aliases,packs\nRava,Ravai | Sooji,500g | 1kg\n", Product)
    assert result[0].aliases == ["Ravai", "Sooji"]
    assert csv_safe("=SUM(A1)").startswith("'")


def test_scheme_date_validation():
    with pytest.raises(AppError, match="end date"):
        parse_csv(b"name,start_date,end_date\nOffer,2026-12-05,2026-12-01\n", Scheme)


def test_scheme_outlet_type_is_optional_and_round_trips_through_csv():
    assert Scheme(name="Existing scheme").outlet_type == ""
    payload = b"name,product,scheme_type,terms,start_date,end_date,outlet_type\nOffer,Rava,Discount,5% off,2026-12-01,2026-12-31,Grocery stores\n"
    scheme = parse_csv(payload, Scheme)[0]
    assert scheme.outlet_type == "Grocery stores"
    exported = csv_export([SimpleNamespace(data=scheme.model_dump(mode="json"))], Scheme)
    assert parse_csv(exported, Scheme)[0] == scheme


def excel_bytes(rows):
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def test_excel_scheme_import_handles_native_dates_blanks_and_outlet_type():
    content = excel_bytes([
        ["name", "product", "scheme_type", "terms", "start_date", "end_date", "outlet_type", None],
        ["December offer", "Rava", "Discount", "5% off", datetime(2026, 12, 1), date(2026, 12, 31), "Grocery stores"],
        [None] * 8,
        ["January offer", "Maida", "Free goods", "Buy 10 get 1", "2027-01-01", "2027-01-31", "Supermarkets"],
    ])
    records = parse_excel(content, Scheme)
    assert len(records) == 2
    assert records[0].start_date == date(2026, 12, 1)
    assert records[0].end_date == date(2026, 12, 31)
    assert records[0].outlet_type == "Grocery stores"
    assert records[1].start_date == date(2027, 1, 1)


def test_scheme_import_preserves_long_product_and_outlet_descriptions():
    product = "Applicable product and pack description. " * 30
    outlet_type = "Eligible grocery stores and supermarkets. " * 30
    rows = [["name", "product", "outlet_type"], ["Offer", product, outlet_type]]
    excel_record = parse_excel(excel_bytes(rows), Scheme)[0]
    csv_record = parse_csv(("name,product,outlet_type\nOffer," + product + "," + outlet_type + "\n").encode(), Scheme)[0]
    assert excel_record.product == product.strip() and excel_record.outlet_type == outlet_type.strip()
    assert csv_record == excel_record


def test_import_error_identifies_row_column_and_character_count():
    rows = [["name"], *[[f"Offer {number}"] for number in range(5)], ["x" * 201]]
    with pytest.raises(AppError, match="Excel row 7: column 'name':.*at most 200.*received 201 characters"):
        parse_excel(excel_bytes(rows), Scheme)
    content = ("name\n" + "\n".join(row[0] for row in rows[1:])).encode()
    with pytest.raises(AppError, match="CSV row 7: column 'name':.*at most 200.*received 201 characters"):
        parse_csv(content, Scheme)


def test_excel_product_import_handles_list_fields_and_numeric_skus():
    records = parse_excel(excel_bytes([
        ["name", "sku", "packs", "aliases"],
        ["Rava", 1234, "500g | 1kg", "Ravai | Sooji"],
    ]), Product)
    assert records[0].sku == "1234"
    assert records[0].packs == ["500g", "1kg"]
    assert records[0].aliases == ["Ravai", "Sooji"]


@pytest.mark.parametrize(("rows", "message"), [
    ([], "requires a name column"),
    ([["product"], ["Rava"]], "requires a name column"),
    ([["name", "unknown_field"], ["Offer", "value"]], "unknown columns"),
    ([["name", "name"], ["Offer", "Duplicate"]], "duplicate column"),
    ([["name"]], "no records"),
    ([["name", "start_date", "end_date"], ["Offer", "2026-12-31", "2026-12-01"]], "Excel row 2.*end date"),
    ([["name", "terms"], ["Offer", "=1+1"]], "replace formulas with values"),
    ([["name"], ["Offer", "Unexpected extra value"]], "data without a column heading"),
    ([["name", "product"], ["First", "Rava"], [None, "Maida"]], "Excel row 3"),
])
def test_excel_import_rejects_invalid_sheets_with_clear_errors(rows, message):
    with pytest.raises(AppError, match=message):
        parse_excel(excel_bytes(rows), Scheme)


def test_excel_import_rejects_invalid_files_and_enforces_limits():
    with pytest.raises(AppError, match="valid .xlsx"):
        parse_excel(b"not an Excel workbook", Scheme)
    with pytest.raises(AppError, match="5 MB"):
        parse_excel(b"x" * (5 * 1024 * 1024 + 1), Scheme)
    with pytest.raises(AppError, match="10,000 rows"):
        parse_excel(excel_bytes([["name"], *[["Offer"] for _ in range(10001)]]), Scheme)


def test_excel_import_uses_first_worksheet():
    workbook = Workbook()
    workbook.active.append(["name"])
    workbook.active.append(["First worksheet offer"])
    workbook.create_sheet("Notes").append(["Not scheme data"])
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    assert [row.name for row in parse_excel(stream.getvalue(), Scheme)] == ["First worksheet offer"]


def test_excel_import_rejects_workbook_xml_entities():
    content = excel_bytes([["name"], ["Offer"]])
    stream = io.BytesIO()
    with ZipFile(io.BytesIO(content)) as source, ZipFile(stream, "w", ZIP_DEFLATED) as target:
        for member in source.infolist():
            value = source.read(member)
            if member.filename == "xl/workbook.xml":
                value = b'<!DOCTYPE workbook [<!ENTITY example "blocked">]>' + value
            target.writestr(member, value)
    with pytest.raises(AppError, match="valid .xlsx"):
        parse_excel(stream.getvalue(), Scheme)


def test_bulk_scheme_delete_locks_owned_rows_and_commits_once(monkeypatch):
    org = uuid4()
    monkeypatch.setattr(common, "organization_id", lambda: org)
    ids = [uuid4(), uuid4()]
    db = Mock()
    rows = [SimpleNamespace(id=record_id) for record_id in sorted(ids, key=str)]
    db.scalar.side_effect = rows
    assert delete_schemes(db, SchemeSelection(ids=[*ids, ids[0]])) == {"deleted": 2}
    assert db.delete.call_args_list == [((row,),) for row in rows]
    db.commit.assert_called_once_with()
    for call in db.scalar.call_args_list:
        query = call.args[0]
        assert query._for_update_arg is not None
        assert org in query.compile().params.values()


def test_bulk_scheme_delete_missing_or_unowned_row_deletes_nothing():
    db = Mock()
    db.scalar.side_effect = [SimpleNamespace(id=uuid4()), None]
    with pytest.raises(AppError, match="Record not found"):
        delete_schemes(db, SchemeSelection(ids=[uuid4(), uuid4()]))
    db.delete.assert_not_called()
    db.commit.assert_not_called()
    for ids in ([], ["invalid-id"]):
        with pytest.raises(ValidationError):
            SchemeSelection(ids=ids)

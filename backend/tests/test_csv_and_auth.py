from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.ingest.csv_import import CsvImportError, parse_csv
from app.main import app

client = TestClient(app)


def test_shopify_style_headers_and_currency():
    data = (
        "Date,Variant SKU,Net quantity,Sessions,On hand,Price,Cost per item\n"
        '2026-12-01,TEE-1,4,120,40,"$1,024.00",£6\n'
        "02/12/2026,TEE-1,5,130,35,24,6\n"
    ).encode()
    events = parse_csv(data)
    assert len(events) == 2
    assert events[0].price == 1024.0 and events[0].unit_cost == 6.0
    assert events[1].timestamp.day == 2 and events[1].timestamp.month == 12
    assert events[0].conversions == 4  # orders default to units when absent


def test_missing_columns_are_named():
    with pytest.raises(CsvImportError) as err:
        parse_csv(b"date,sku,units\n2026-12-01,A,4\n")
    assert "inventory" in err.value.errors[0] and "price" in err.value.errors[0]


def test_bad_rows_report_line_numbers():
    data = b"date,sku,units,on_hand,price\n2026-12-01,A,4,10,5\nnot-a-date,A,4,10,5\n2026-12-03,A,-1,10,5\n"
    with pytest.raises(CsvImportError) as err:
        parse_csv(data)
    assert err.value.errors[0].startswith("Row 3")
    assert err.value.errors[1].startswith("Row 4")


def test_template_round_trips_through_import(fresh_engine):
    template = client.get("/api/catalog/template.csv")
    assert template.headers["content-type"].startswith("text/csv")
    r = client.post("/api/catalog/import", files={"file": ("t.csv", template.content, "text/csv")})
    assert r.status_code == 200
    assert r.json()["skus"] == 1


def test_import_errors_are_422(fresh_engine):
    r = client.post("/api/catalog/import", files={"file": ("t.csv", b"a,b\n1,2\n", "text/csv")})
    assert r.status_code == 422
    assert r.json()["detail"]["errors"]


def test_api_key_guards_writes_only(fresh_engine, monkeypatch):
    from app.api import routes

    monkeypatch.setenv("OPS_API_KEY", "k-123")
    routes.get_engine.cache_clear()
    try:
        assert client.get("/api/dashboard").status_code == 200
        assert client.post("/api/demo/seed").status_code == 401
        assert client.post("/api/demo/seed", headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.post("/api/demo/seed", headers={"X-API-Key": "k-123"}).status_code == 200
        assert client.get("/api/health").json()["auth_required"] is True
    finally:
        routes.get_engine().store.close()
        routes.get_engine.cache_clear()


def test_bundled_sample_csv_imports(fresh_engine):
    from pathlib import Path

    sample = Path(__file__).resolve().parents[2] / "data" / "sample_catalog.csv"
    r = client.post("/api/catalog/import", files={"file": ("s.csv", sample.read_bytes(), "text/csv")})
    assert r.status_code == 200
    assert r.json()["skus"] == 6

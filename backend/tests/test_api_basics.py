from __future__ import annotations

from fastapi.testclient import TestClient

from app import __version__
from app.main import app

client = TestClient(app)


def test_health_reports_version_and_capabilities():
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert {"catalog_scan", "csv_import", "outcomes"} <= set(body["capabilities"])


def test_request_id_is_echoed_and_bounded():
    r = client.get("/api/health", headers={"X-Request-ID": "custom-trace-abc"})
    assert r.headers["x-request-id"] == "custom-trace-abc"
    r = client.get("/api/health", headers={"X-Request-ID": "x" * 500})
    assert len(r.headers["x-request-id"]) == 128


def test_forecast_empty_and_trending():
    empty = client.post("/api/forecast/predict", json={"recent_sales": []}).json()
    assert empty["predicted_sales"] == 0.0 and empty["confidence"] == 0.2

    rising = [10, 12, 14, 16, 18, 20, 22, 24, 26, 28]
    body = client.post("/api/forecast/predict", json={"recent_sales": rising, "horizon": 5}).json()
    assert len(body["points"]) == 5
    assert body["points"][0] > 26
    assert all(lo <= p <= hi for lo, p, hi in zip(body["lower"], body["points"], body["upper"], strict=True))


def test_dashboard_shape(fresh_engine):
    body = client.get("/api/dashboard").json()
    assert {"impact", "catalog", "pending_approvals", "decisions", "server_time"} <= set(body)
    assert body["impact"]["total_decisions"] == 0
    assert body["decisions"]["items"] == []


def test_legacy_demo_cycle_still_runs(fresh_engine):
    r = client.post("/api/cycle/demo")
    assert r.status_code == 200
    body = r.json()
    assert body["decision"]["trace_id"] == body["trace_id"]
    assert body["situation"]["product_id"] == "MUG-CER-01"
    assert client.post("/api/cycle/demo?sku=NOPE").status_code == 404

from __future__ import annotations

from fastapi.testclient import TestClient

from app import demo
from app.core.settings import Settings
from app.main import app
from app.services.engine import DecisionCycleEngine
from tests.helpers import rows

client = TestClient(app)
REVIEW = {"reviewer": "Asha", "note": "Supplier confirmed"}


def _demo_payload(autonomous: bool = True) -> dict:
    return {"events": [e.model_dump(mode="json") for e in demo.history()], "autonomous_mode": autonomous}


def test_catalog_scan_ranks_skus_by_risk(fresh_engine):
    body = client.post("/api/catalog/scan", json=_demo_payload()).json()
    assert body["skus"] == 6
    risks = [i["risk_score"] for i in body["items"]]
    assert risks == sorted(risks, reverse=True)
    assert body["items"][0]["issue_type"] == "inventory_risk"
    assert body["summary"]["revenue_at_risk"] > 0

    catalog = client.get("/api/catalog").json()
    assert catalog["count"] == 6
    assert all(len(item["history"]) == 14 for item in catalog["items"])


def test_cycle_run_rejects_mixed_skus(fresh_engine):
    events = rows("A", [5] * 5, 100) + rows("B", [5] * 5, 100)
    r = client.post("/api/cycle/run", json={"events": events})
    assert r.status_code == 422
    assert "/api/catalog/scan" in r.json()["detail"]


def test_approval_queue_survives_restart(fresh_engine):
    client.post("/api/catalog/scan", json=_demo_payload(autonomous=False))
    pending = client.get("/api/approvals").json()["items"]
    assert pending, "review mode should queue every active action"
    target = pending[0]["decision_id"]

    # A new engine on the same database still sees the queue and can act on it.
    restarted = DecisionCycleEngine(Settings.from_env())
    assert target in {p["decision_id"] for p in restarted.list_pending_approvals()}
    result = restarted.approve_decision(target, "Asha")
    assert result["status"] == "executed"
    restarted.store.close()


def test_review_transitions(fresh_engine):
    client.post("/api/catalog/scan", json=_demo_payload(autonomous=False))
    first, second = [p["decision_id"] for p in client.get("/api/approvals").json()["items"][:2]]

    ok = client.post(f"/api/approvals/{first}/approve", json=REVIEW).json()
    assert ok["status"] == "executed" and ok["reviewer"] == "Asha"
    assert client.post(f"/api/approvals/{first}/approve", json=REVIEW).status_code == 409

    rejected = client.post(f"/api/approvals/{second}/reject", json=REVIEW).json()
    assert rejected["status"] == "rejected"
    assert client.post(f"/api/approvals/{second}/approve", json=REVIEW).status_code == 409

    assert client.post("/api/approvals/nope/approve", json=REVIEW).status_code == 404
    assert client.post(f"/api/approvals/{first}/approve", json={"reviewer": ""}).status_code == 422

    detail = client.get(f"/api/decisions/{first}").json()
    assert detail["decision"]["reviewer"] == "Asha"
    assert detail["decision"]["review_note"] == "Supplier confirmed"
    assert detail["outcome"]["effectiveness"] == "pending"


def test_outcomes_are_measured_against_forecast(fresh_engine):
    body = client.post("/api/demo/seed").json()
    assert body["measured"] >= 3
    items = {i["product_id"]: i for i in body["items"]}

    sock = items["SOCK-3PK"]
    assert sock["action"] == "restock" and sock["status"] == "executed"
    outcome = client.get(f"/api/decisions/{sock['decision_id']}").json()["outcome"]
    assert outcome["measured"] is True
    assert outcome["post_kpis"]["in_stock_rate"] == 1.0
    assert outcome["effectiveness"] == "positive"

    mug = client.get(f"/api/decisions/{items['MUG-CER-01']['decision_id']}").json()
    assert mug["decision"]["chosen_action"]["action_type"] == "send_alert"
    assert mug["outcome"]["effectiveness"] == "positive"

    impact = client.get("/api/impact-summary").json()
    assert impact["measured_count"] == body["measured"]
    assert 0 < impact["positive_outcome_rate"] <= 1


def test_pending_decision_cannot_be_measured(fresh_engine):
    client.post("/api/catalog/scan", json=_demo_payload(autonomous=False))
    pending = client.get("/api/approvals").json()["items"][0]["decision_id"]
    events = [e.model_dump(mode="json") for e in demo.after()]
    r = client.post(f"/api/decisions/{pending}/outcome", json={"events": events})
    assert r.status_code == 409


def test_outcome_needs_rows_after_the_decision(fresh_engine):
    scan = client.post("/api/catalog/scan", json=_demo_payload()).json()
    executed = next(i for i in scan["items"] if i["status"] == "executed")
    old_rows = [e.model_dump(mode="json") for e in demo.history() if e.product_id == executed["product_id"]]
    r = client.post(f"/api/decisions/{executed['decision_id']}/outcome", json={"events": old_rows})
    assert r.status_code == 422


def test_learning_loop_feeds_history_score(fresh_engine):
    client.post("/api/demo/seed")
    # The first restock is still on its way, which rules out a second one. Cancel it.
    order = next(o for o in client.get("/api/orders").json()["items"] if o["product_id"] == "SOCK-3PK")
    assert client.post(f"/api/orders/{order['decision_id']}/close", json=REVIEW).status_code == 200
    second = client.post("/api/catalog/scan", json=_demo_payload()).json()
    sock = next(i for i in second["items"] if i["product_id"] == "SOCK-3PK")
    detail = client.get(f"/api/decisions/{sock['decision_id']}").json()["decision"]
    restock = next(o for o in detail["options"] if o["action_type"] == "restock")
    assert restock["history_score"] > 0.5

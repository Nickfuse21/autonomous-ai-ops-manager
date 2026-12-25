"""Stock on order: one shortage is one purchase order, however often you scan."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.ingest.csv_import import parse_csv
from app.main import app
from app.schemas.contracts import BusinessEvent
from tests.helpers import START

client = TestClient(app)
REVIEW = {"reviewer": "Asha", "note": "Supplier cancelled"}


class Shop:
    """One SKU selling 10 a day, exported in full every evening."""

    def __init__(self, engine, stock: float, lead: float = 7.0, autonomous: bool = True) -> None:
        self.engine, self.stock, self.lead, self.autonomous = engine, stock, lead, autonomous
        self.events: list[BusinessEvent] = []

    def day(self, delivered: float = 0, sold: float = 10, on_order: float | None = None) -> None:
        sold = min(sold, self.stock + delivered)
        self.stock += delivered - sold
        self.events.append(
            BusinessEvent(
                timestamp=START + timedelta(days=len(self.events)),
                product_id="A",
                sales=sold,
                traffic=200,
                conversions=sold,
                inventory=self.stock,
                price=20,
                unit_cost=6,
                lead_time_days=self.lead,
                on_order=on_order,
            )
        )

    def scan(self) -> dict:
        return self.engine.scan("t", self.events, self.autonomous)["items"][0]

    def until_order(self) -> dict:
        for _ in range(60):
            self.day()
            item = self.scan()
            if item["action"] == "restock":
                return item
        raise AssertionError("never ordered")

    def orders(self, status: str | None = None) -> list[dict]:
        return self.engine.store.orders(status=status)

    def context(self, item: dict) -> dict:
        return self.engine.get_decision(item["decision_id"])["decision"]["report"]["context"]


@pytest.fixture()
def shop(fresh_engine) -> Shop:
    return Shop(fresh_engine, stock=200)


def test_daily_scans_place_one_order_per_shortage(shop):
    first = shop.until_order()
    for _ in range(6):
        shop.day()
        item = shop.scan()
        assert item["action"] != "restock"
        assert item["on_order"] == first["params"]["quantity"]
    assert len(shop.orders()) == 1


def test_scanning_the_same_file_twice_orders_once(shop):
    shop.until_order()
    assert shop.scan()["action"] != "restock"
    assert len(shop.orders()) == 1


def test_two_months_of_daily_scans_keep_stock_healthy(shop):
    """Orders arrive on time: no stock-out, and no more bought than sold plus one order."""
    arrivals: dict[int, float] = {}
    for n in range(60):
        shop.day(delivered=arrivals.pop(n, 0))
        item = shop.scan()
        if item["action"] == "restock":
            arrivals[n + 7] = item["params"]["quantity"]
    bought = sum(o["quantity"] for o in shop.orders())
    assert bought <= 60 * 10 - 200 + 150
    assert len(shop.orders("open")) <= 1
    assert sum(1 for e in shop.events if e.inventory <= 0) <= 2


def test_delivery_is_recognised_from_the_next_export(shop):
    qty = shop.until_order()["params"]["quantity"]
    for _ in range(6):
        shop.day()
        shop.scan()
    shop.day(delivered=qty)
    assert shop.scan()["on_order"] == 0
    assert shop.orders()[0]["status"] == "received"


def test_delivery_is_recognised_when_scans_were_skipped(shop):
    qty = shop.until_order()["params"]["quantity"]
    shop.day()
    shop.day(delivered=qty)
    shop.day()
    shop.events = shop.events[-1:]  # only the newest day is exported, after the delivery
    shop.scan()
    assert shop.orders()[0]["status"] == "received"


def test_part_delivery_leaves_the_rest_on_order(shop):
    qty = shop.until_order()["params"]["quantity"]
    shop.day(delivered=40)
    item = shop.scan()
    assert item["on_order"] == qty - 40
    assert shop.scan()["on_order"] == qty - 40, "reading the same export again must not count it twice"
    shop.day(delivered=qty - 40)
    assert shop.scan()["on_order"] == 0


def test_a_small_stock_correction_is_not_a_delivery(shop):
    qty = shop.until_order()["params"]["quantity"]
    shop.day(delivered=3)
    assert shop.scan()["on_order"] == qty


def test_late_delivery_alerts_the_buyer_and_does_not_reorder(fresh_engine):
    shop = Shop(fresh_engine, stock=200, lead=3)
    shop.until_order()
    for _ in range(5):
        shop.day()
        item = shop.scan()
        assert item["action"] != "restock"
    assert item["issue_type"] == "inventory_risk"
    assert item["action"] == "send_alert"
    assert "2 day(s) late" in item["params"]["message"]
    assert item["revenue_at_risk"] > 0


def test_running_out_before_the_delivery_asks_for_a_faster_delivery(shop):
    shop.until_order()
    shop.stock -= 40  # breakage found in a stock count
    shop.day()
    item = shop.scan()
    assert item["action"] == "send_alert"
    assert "faster delivery" in item["params"]["message"]


def test_closing_a_cancelled_order_lets_the_next_scan_reorder(shop):
    order_id = shop.until_order()["decision_id"]
    body = client.post(f"/api/orders/{order_id}/close", json=REVIEW).json()
    assert (body["status"], body["closed_by"], body["close_note"]) == ("closed", "Asha", "Supplier cancelled")
    assert client.post(f"/api/orders/{order_id}/close", json=REVIEW).status_code == 409
    assert client.post("/api/orders/nope/close", json=REVIEW).status_code == 404
    shop.day()
    assert shop.scan()["action"] == "restock"
    assert client.get("/api/orders?order_status=open").json()["count"] == 1


def test_on_order_column_counts_orders_placed_elsewhere(fresh_engine):
    shop = Shop(fresh_engine, stock=200)
    for _ in range(16):
        shop.day(on_order=100)
    item = shop.scan()
    assert item["on_order"] == 100
    assert item["action"] != "restock"
    shop.events[-1] = shop.events[-1].model_copy(update={"on_order": None})
    assert shop.scan()["action"] == "restock"


def test_tracked_and_exported_orders_are_not_added_together(shop):
    qty = shop.until_order()["params"]["quantity"]
    shop.day(on_order=qty)
    assert shop.scan()["on_order"] == qty


def test_new_scan_replaces_the_pending_order(fresh_engine):
    shop = Shop(fresh_engine, stock=200, autonomous=False)
    first = shop.until_order()
    shop.day()
    second = shop.scan()
    pending = client.get("/api/approvals").json()["items"]
    assert [p["decision_id"] for p in pending] == [second["decision_id"]]
    assert fresh_engine.get_decision(first["decision_id"])["decision"]["status"] == "superseded"
    stale = client.post(f"/api/approvals/{first['decision_id']}/approve", json=REVIEW)
    assert stale.status_code == 409

    assert not shop.orders(), "nothing is on order until someone signs it off"
    client.post(f"/api/approvals/{second['decision_id']}/approve", json=REVIEW)
    assert len(shop.orders("open")) == 1
    shop.day()
    assert shop.scan()["action"] != "restock"


def test_an_older_export_does_not_replace_a_newer_pending_order(fresh_engine):
    shop = Shop(fresh_engine, stock=200, autonomous=False)
    newest = shop.until_order()
    fresh_engine.scan("old", shop.events[:-1], False)
    assert newest["decision_id"] in {p["decision_id"] for p in client.get("/api/approvals").json()["items"]}


def test_failed_webhook_does_not_count_as_ordered(shop):
    shop.engine.action_agent.deliver = lambda *a: (False, "webhook", 400, "HTTP 400", 0)
    assert shop.until_order()["status"] == "failed"
    assert not shop.orders()


def test_csv_reads_shopify_incoming_column():
    head = "Date,Variant SKU,Net quantity,On hand,Price,Incoming\n"
    events = parse_csv((head + "2026-12-01,A,5,20,10.00,60\n2026-12-02,A,5,15,10.00,\n").encode())
    assert [e.on_order for e in events] == [60, None]
    assert events[0].timestamp == datetime(2026, 12, 1)

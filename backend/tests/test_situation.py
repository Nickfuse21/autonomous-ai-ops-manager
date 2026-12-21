from __future__ import annotations

from collections import defaultdict

from app import demo
from app.agents.awareness_agent import SituationAwarenessAgent
from app.core.settings import Settings
from app.models.forecast import SalesForecaster
from app.schemas.contracts import BusinessEvent, IssueType
from tests.helpers import rows


def agent() -> SituationAwarenessAgent:
    return SituationAwarenessAgent(Settings.from_env(), SalesForecaster())


def events(data: list[dict]) -> list[BusinessEvent]:
    return [BusinessEvent.model_validate(r) for r in data]


def test_demo_catalogue_covers_each_situation():
    by_sku = defaultdict(list)
    for e in demo.history():
        by_sku[e.product_id].append(e)
    issues = {sku: agent().run(ev).issue_type for sku, ev in by_sku.items()}
    assert issues == {
        "TEE-BLK-M": IssueType.INVENTORY_RISK,
        "MUG-CER-01": IssueType.CONVERSION_DROP,
        "HOOD-GRY-L": IssueType.OVERSTOCK,
        "CAP-NVY": IssueType.SALES_DROP,
        "BTL-STEEL": IssueType.NORMAL,
        "SOCK-3PK": IssueType.INVENTORY_RISK,
    }


def test_reorder_point_uses_lead_time_and_safety_stock():
    data = rows("A", [20] * 14, [400] * 13 + [100], lead=7)
    report = agent().run(events(data))
    ctx = report.context
    assert report.issue_type == IssueType.INVENTORY_RISK
    assert ctx["reorder_point"] >= 7 * ctx["daily_demand"]
    assert ctx["days_of_cover"] < 7
    assert ctx["revenue_at_risk"] > 0


def test_stockout_is_not_read_as_falling_demand():
    # Sold 30 a day until stock ran out; zero-sales days are a supply problem.
    units = [30] * 10 + [12, 0, 0]
    inventory = [400 - 30 * (i + 1) for i in range(10)] + [0, 0, 0]
    report = agent().run(events(rows("B", units, inventory)))
    assert report.issue_type == IssueType.INVENTORY_RISK
    assert IssueType.SALES_DROP not in report.issues
    assert report.context["days_of_cover"] == 0.0
    assert report.context["daily_demand"] > 20  # censored days left out of demand


def test_no_stock_and_no_sales_is_not_overstock():
    report = agent().run(events(rows("C", [0] * 10, 0)))
    assert report.issue_type != IssueType.OVERSTOCK


def test_short_history_is_low_confidence():
    report = agent().run(events(rows("D", [5, 6], 50)))
    assert report.issue_type == IssueType.NORMAL
    assert report.confidence < 0.6

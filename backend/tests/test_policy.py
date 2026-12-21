from __future__ import annotations

from app.agents.awareness_agent import SituationAwarenessAgent
from app.agents.decision_agent import DecisionAgent
from app.core.settings import Settings
from app.models.forecast import SalesForecaster
from app.policy.rules import PolicyEngine
from app.schemas.contracts import ActionType, BusinessEvent, CandidateAction, DecisionStatus, IssueType
from tests.helpers import rows


def report_for(data):
    settings = Settings.from_env()
    return SituationAwarenessAgent(settings, SalesForecaster()).run([BusinessEvent.model_validate(r) for r in data])


def decide(data, autonomous=True, priors=None):
    settings = Settings.from_env()
    return DecisionAgent(PolicyEngine(), settings).decide("t", report_for(data), priors or {}, autonomous)


def sales_drop(unit_cost=6.0, inventory=900.0):
    units = [40] * 14 + [24] * 7
    return rows("SD", units, inventory, unit_cost=unit_cost, traffic=[1000] * 14 + [600] * 7)


def test_margin_floor_blocks_deep_discount():
    report = report_for(sales_drop(unit_cost=17.5))  # price 20, almost no margin
    action = CandidateAction(action_type=ActionType.REDUCE_PRICE, params={"discount_pct": 0.1})
    allowed, _, checks, _ = PolicyEngine().evaluate_action(report, action)
    assert not allowed
    assert any(c.rule == "margin_floor" and c.result == "block" for c in checks)


def test_discount_is_sized_to_stay_above_margin_floor():
    record = decide(sales_drop(unit_cost=15.0))
    price_cut = next(o for o in record.options if o.action_type == ActionType.REDUCE_PRICE)
    d = price_cut.params["discount_pct"]
    assert (20 * (1 - d) - 15) / (20 * (1 - d)) >= 0.15


def test_scarce_stock_blocks_demand_levers():
    record = decide(sales_drop(inventory=30.0))
    for option in record.options:
        if option.action_type in {ActionType.REDUCE_PRICE, ActionType.RUN_DISCOUNT_CAMPAIGN}:
            assert not option.allowed
    assert record.chosen_action.allowed


def test_blocked_action_is_never_chosen():
    # Low confidence blocks every active action; only passive ones may win.
    data = rows("LC", [10, 30, 5], [10, 5, 2])
    record = decide(data)
    assert record.chosen_action.action_type in {ActionType.HOLD, ActionType.SEND_ALERT}


def test_large_purchase_order_waits_for_approval():
    units = [200] * 14
    record = decide(rows("PO", units, [3000] * 13 + [600], unit_cost=10.0, lead=10))
    assert record.report.issue_type == IssueType.INVENTORY_RISK
    assert record.chosen_action.action_type == ActionType.RESTOCK
    assert record.status == DecisionStatus.NEEDS_HUMAN_APPROVAL
    assert any(c.rule == "purchase_approval" for c in record.chosen_action.checks)


def test_review_mode_holds_every_action():
    record = decide(rows("RM", [20] * 14, [400] * 13 + [60], unit_cost=2.0), autonomous=False)
    assert record.chosen_action.action_type != ActionType.HOLD
    assert record.status == DecisionStatus.NEEDS_HUMAN_APPROVAL


def test_measured_history_moves_scores():
    data = sales_drop()
    neutral = decide(data)
    learned = decide(data, priors={"run_discount_campaign": (-0.8, 12)})
    before = next(o for o in neutral.options if o.action_type == ActionType.RUN_DISCOUNT_CAMPAIGN)
    after = next(o for o in learned.options if o.action_type == ActionType.RUN_DISCOUNT_CAMPAIGN)
    assert after.history_score < before.history_score
    assert after.total_score < before.total_score

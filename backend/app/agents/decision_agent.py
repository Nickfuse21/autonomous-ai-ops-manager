from __future__ import annotations

import math

from app.core.settings import Settings
from app.models.forecast import VERSION as FORECAST_VERSION
from app.policy.rules import PolicyEngine
from app.schemas.contracts import (
    ActionType,
    CandidateAction,
    DecisionRecord,
    DecisionStatus,
    IssueType,
    PolicyCheck,
    SituationReport,
)

# How well each action suits each situation before any numbers are looked at.
FIT: dict[IssueType, dict[ActionType, float]] = {
    IssueType.INVENTORY_RISK: {ActionType.RESTOCK: 0.9, ActionType.SEND_ALERT: 0.6, ActionType.HOLD: 0.2},
    IssueType.CONVERSION_DROP: {
        ActionType.SEND_ALERT: 0.85,
        ActionType.REDUCE_PRICE: 0.6,
        ActionType.RUN_DISCOUNT_CAMPAIGN: 0.45,
        ActionType.HOLD: 0.3,
    },
    IssueType.SALES_DROP: {
        ActionType.RUN_DISCOUNT_CAMPAIGN: 0.75,
        ActionType.REDUCE_PRICE: 0.65,
        ActionType.SEND_ALERT: 0.5,
        ActionType.HOLD: 0.35,
    },
    IssueType.OVERSTOCK: {ActionType.REDUCE_PRICE: 0.8, ActionType.SEND_ALERT: 0.45, ActionType.HOLD: 0.4},
    IssueType.TRAFFIC_SPIKE: {ActionType.RESTOCK: 0.7, ActionType.SEND_ALERT: 0.6, ActionType.HOLD: 0.5},
    IssueType.NORMAL: {ActionType.HOLD: 0.9},
}

WEIGHTS = {"rule": 0.35, "impact": 0.3, "fit": 0.2, "history": 0.15}

CONVERSION_CHECKLIST = [
    "Checkout and payment success rate for the last 72 hours",
    "Price against the two closest competitors",
    "New negative reviews, missing images or a broken variant on the product page",
]


class DecisionAgent:
    def __init__(self, policy_engine: PolicyEngine, settings: Settings) -> None:
        self.policy_engine = policy_engine
        self.settings = settings
        self.model_versions = {
            "forecast": FORECAST_VERSION,
            "policy": "guardrails-1.0",
            "scoring": "weighted-1.0",
        }

    # -- candidate generation -------------------------------------------------

    def _discount(self, report: SituationReport, wanted: float) -> float:
        ctx = report.context
        price, unit_cost = float(ctx.get("price") or 0), ctx.get("unit_cost")
        if unit_cost and price:
            floor = self.policy_engine.config.min_margin_pct
            safe = 1 - float(unit_cost) / (price * (1 - floor))
            safe = math.floor(safe * 100) / 100
            if safe >= 0.02:
                return round(min(wanted, safe), 2)
        return wanted

    def _price_impact(self, report: SituationReport, d: float) -> tuple[float, str]:
        ctx = report.context
        weekly_units = float(ctx.get("daily_demand", 0.0)) * 7
        price, unit_cost = float(ctx.get("price") or 0), ctx.get("unit_cost")
        new_units = weekly_units * (1 - self.settings.price_elasticity * d)
        if unit_cost:
            c = float(unit_cost)
            impact = new_units * (price * (1 - d) - c) - weekly_units * (price - c)
            return impact, "weekly gross margin change"
        return new_units * price * (1 - d) - weekly_units * price, "weekly revenue change"

    def _build_candidates(self, report: SituationReport) -> list[CandidateAction]:
        ctx = report.context
        issue = report.issue_type
        weekly = float(ctx.get("weekly_revenue", 0.0))
        at_risk = float(ctx.get("revenue_at_risk", 0.0))
        out: list[CandidateAction] = []

        on_order = float(ctx.get("on_order", 0.0))
        position = float(ctx.get("inventory", 0.0)) + on_order
        restock_qty = math.ceil(float(ctx.get("order_up_to", 0.0)) - position)
        cover = float(ctx.get("days_of_cover", 999.0))
        lead = float(ctx.get("lead_time_days", 0.0))
        review = self.settings.review_period_days
        demand = float(ctx.get("daily_demand", 0.0))
        position_cover = position / demand if demand > 0 else cover
        surge = issue == IssueType.TRAFFIC_SPIKE and position_cover < lead + review
        if issue == IssueType.INVENTORY_RISK or surge:
            if restock_qty > 0 and (surge or ctx.get("needs_order", True)):
                out.append(
                    CandidateAction(
                        action_type=ActionType.RESTOCK,
                        params={"quantity": restock_qty, "lead_time_days": lead},
                        expected_impact=round(at_risk, 2),
                        impact_basis="sales protected before the order lands",
                        rationale=(
                            f"Order {restock_qty} units to bring stock up to {ctx.get('order_up_to', 0):.0f}: "
                            "demand over lead time and review period plus safety stock"
                            + (f", after counting {on_order:g} already on order." if on_order else ".")
                        ),
                    )
                )
            message, rationale = (
                "Stock will run out before restock.",
                ("Tell the buyer so the order can be expedited or split."),
            )
            if on_order and not ctx.get("needs_order", True):
                rationale = "Enough is already on order. Chasing that delivery helps; ordering again does not."
                if ctx.get("days_late"):
                    message = f"A delivery is {ctx['days_late']} day(s) late. Chase the supplier, or close the order."
                else:
                    message = f"{on_order:g} units are on order but stock runs out first. Ask for a faster delivery."
            out.append(
                CandidateAction(
                    action_type=ActionType.SEND_ALERT,
                    params={"severity": "high", "audience": "buying", "message": message},
                    rationale=rationale,
                )
            )

        if issue in {IssueType.CONVERSION_DROP, IssueType.SALES_DROP}:
            drop = float(ctx.get("sales_drop_pct", 0.0))
            d = self._discount(report, 0.05 if drop < 0.3 else 0.1)
            impact, basis = self._price_impact(report, d)
            out.append(
                CandidateAction(
                    action_type=ActionType.REDUCE_PRICE,
                    params={"discount_pct": d},
                    expected_impact=round(impact, 2),
                    impact_basis=basis,
                    rationale=f"Cut price {d:.0%} to win back price-sensitive buyers.",
                )
            )
            gap = weekly * drop / max(1 - drop, 0.05)
            # Budget sized for a ~3.5x return on spend, typical for retargeting email.
            budget = float(min(5000.0, max(100.0, round(0.1 * gap, -1))))
            margin = 1.0
            if ctx.get("unit_cost") and ctx.get("price"):
                margin = 1 - float(ctx["unit_cost"]) / float(ctx["price"])
            out.append(
                CandidateAction(
                    action_type=ActionType.RUN_DISCOUNT_CAMPAIGN,
                    params={"budget": budget, "channel": "email", "audience": "recent viewers"},
                    expected_impact=round(0.35 * gap * margin - budget, 2),
                    impact_basis="recovered margin minus spend" if margin < 1 else "recovered revenue minus spend",
                    rationale="Retarget people who viewed but did not buy.",
                )
            )
            out.append(
                CandidateAction(
                    action_type=ActionType.SEND_ALERT,
                    params={
                        "severity": "medium",
                        "audience": "merchandising",
                        "message": "Conversion fell while traffic held.",
                        "checklist": CONVERSION_CHECKLIST,
                    },
                    rationale="A sudden conversion drop with steady traffic is often a broken page, not price.",
                )
            )

        if issue == IssueType.OVERSTOCK:
            d = self._discount(report, 0.15)
            impact, basis = self._price_impact(report, d)
            out.append(
                CandidateAction(
                    action_type=ActionType.REDUCE_PRICE,
                    params={"discount_pct": d, "reason": "clearance"},
                    expected_impact=round(impact, 2),
                    impact_basis=basis,
                    rationale=f"Mark down {d:.0%} to turn {cover:.0f} days of stock back into cash.",
                )
            )
            out.append(
                CandidateAction(
                    action_type=ActionType.SEND_ALERT,
                    params={"severity": "low", "audience": "buying", "message": "Pause reorders for this SKU."},
                    rationale="Stop the next purchase order before adding more stock.",
                )
            )

        if issue == IssueType.TRAFFIC_SPIKE and not any(c.action_type == ActionType.SEND_ALERT for c in out):
            out.append(
                CandidateAction(
                    action_type=ActionType.SEND_ALERT,
                    params={"severity": "low", "audience": "marketing", "message": "Traffic surge on this SKU."},
                    rationale="Let marketing know the SKU is trending.",
                )
            )

        hold_impact = -at_risk if issue == IssueType.INVENTORY_RISK else 0.0
        out.append(
            CandidateAction(
                action_type=ActionType.HOLD,
                expected_impact=round(hold_impact, 2),
                impact_basis="sales lost by waiting" if hold_impact else "",
                rationale="Change nothing and keep watching." if issue != IssueType.NORMAL else "The SKU is healthy.",
            )
        )
        return out

    # -- scoring ---------------------------------------------------------------

    def decide(
        self,
        trace_id: str,
        report: SituationReport,
        priors: dict[str, tuple[float, int]],
        autonomous_mode: bool,
    ) -> DecisionRecord:
        candidates = self._build_candidates(report)
        weekly = float(report.context.get("weekly_revenue", 0.0))
        scale = max(weekly * 0.2, 1.0)
        fit_table = FIT.get(report.issue_type, {})

        for c in candidates:
            allowed, approval, checks, rule = self.policy_engine.evaluate_action(report, c)
            c.allowed, c.needs_approval, c.checks, c.rule_score = allowed, approval, checks, round(rule, 4)
            c.impact_score = round(0.5 + 0.5 * math.tanh(c.expected_impact / scale), 4)
            c.fit_score = fit_table.get(c.action_type, 0.3)
            mean, count = priors.get(c.action_type.value, (0.0, 0))
            weight = count / (count + 3)
            c.history_score = round((1 - weight) * 0.5 + weight * (0.5 + 0.5 * mean), 4)
            total = (
                WEIGHTS["rule"] * c.rule_score
                + WEIGHTS["impact"] * c.impact_score
                + WEIGHTS["fit"] * c.fit_score
                + WEIGHTS["history"] * c.history_score
            )
            c.total_score = round(min(1.0, total), 4) if allowed else 0.0

        candidates.sort(key=lambda c: (c.allowed, c.total_score), reverse=True)
        chosen = candidates[0]
        notes = list(chosen.checks)

        status = DecisionStatus.APPROVED
        if chosen.action_type != ActionType.HOLD:
            threshold = self.policy_engine.config.autonomous_threshold
            if chosen.needs_approval:
                status = DecisionStatus.NEEDS_HUMAN_APPROVAL
            elif chosen.total_score < threshold:
                status = DecisionStatus.NEEDS_HUMAN_APPROVAL
                notes.append(_check("autonomy_threshold", f"Score {chosen.total_score:.2f} is below {threshold:.2f}."))
            elif not autonomous_mode:
                status = DecisionStatus.NEEDS_HUMAN_APPROVAL
                notes.append(_check("autonomous_mode", "Autonomous mode is off; every action waits for review."))

        return DecisionRecord(
            trace_id=trace_id,
            product_id=report.product_id,
            report=report,
            options=candidates,
            chosen_action=chosen,
            status=status,
            policy_checks=notes,
            model_versions=self.model_versions,
        )


def _check(rule: str, detail: str) -> PolicyCheck:
    return PolicyCheck(rule=rule, result="approval", detail=detail)

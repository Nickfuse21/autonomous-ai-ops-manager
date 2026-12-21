from __future__ import annotations

from dataclasses import dataclass

from app.schemas.contracts import ActionType, CandidateAction, PolicyCheck, SituationReport


@dataclass(frozen=True)
class PolicyConfig:
    max_discount_pct: float = 0.2
    auto_discount_pct: float = 0.1  # deeper discounts need a person
    min_margin_pct: float = 0.15  # gross margin floor after a discount
    max_campaign_budget: float = 5000.0
    auto_campaign_budget: float = 1500.0
    auto_restock_value: float = 5000.0  # purchase orders above this need a person
    confidence_threshold: float = 0.6
    autonomous_threshold: float = 0.62


class PolicyEngine:
    """Hard guardrails. A blocked action can never be chosen, whatever it scores."""

    def __init__(self, config: PolicyConfig | None = None) -> None:
        self.config = config or PolicyConfig()

    def evaluate_action(
        self, report: SituationReport, action: CandidateAction
    ) -> tuple[bool, bool, list[PolicyCheck], float]:
        """Return (allowed, needs_approval, checks, rule_score)."""
        cfg = self.config
        ctx = report.context
        checks: list[PolicyCheck] = []
        allowed, approval, score = True, False, 1.0

        def block(rule: str, detail: str, penalty: float = 1.0) -> None:
            nonlocal allowed, score
            allowed = False
            score -= penalty
            checks.append(PolicyCheck(rule=rule, result="block", detail=detail))

        def needs(rule: str, detail: str) -> None:
            nonlocal approval, score
            approval = True
            score -= 0.15
            checks.append(PolicyCheck(rule=rule, result="approval", detail=detail))

        def ok(rule: str, detail: str) -> None:
            checks.append(PolicyCheck(rule=rule, result="pass", detail=detail))

        passive = action.action_type in {ActionType.HOLD, ActionType.SEND_ALERT}
        if report.confidence < cfg.confidence_threshold and not passive:
            block("confidence", f"Signal confidence {report.confidence:.2f} is below {cfg.confidence_threshold:.2f}.")

        cover = float(ctx.get("days_of_cover", 999.0))
        lead = float(ctx.get("lead_time_days", 0.0))
        price = float(ctx.get("price") or 0.0)
        unit_cost = ctx.get("unit_cost")

        if action.action_type == ActionType.REDUCE_PRICE:
            d = float(action.params.get("discount_pct", 0.0))
            if d <= 0 or d > cfg.max_discount_pct:
                block("discount_cap", f"Discount {d:.0%} is outside 0-{cfg.max_discount_pct:.0%}.")
            else:
                ok("discount_cap", f"Discount {d:.0%} is within the {cfg.max_discount_pct:.0%} cap.")
            if unit_cost and price:
                new_price = price * (1 - d)
                margin = (new_price - float(unit_cost)) / new_price
                if margin < cfg.min_margin_pct:
                    block(
                        "margin_floor",
                        f"Margin after discount would be {margin:.0%}, below {cfg.min_margin_pct:.0%}.",
                    )
                else:
                    ok("margin_floor", f"Margin after discount stays at {margin:.0%}.")
            else:
                checks.append(
                    PolicyCheck(
                        rule="margin_floor", result="pass", detail="No unit cost supplied; margin floor not checked."
                    )
                )
            if lead and cover < lead:
                block("scarce_stock", f"Only {cover:.1f} days of stock left; discounting would speed up a stockout.")
            if allowed and d > cfg.auto_discount_pct:
                needs("discount_approval", f"Discounts above {cfg.auto_discount_pct:.0%} need sign-off.")

        if action.action_type == ActionType.RUN_DISCOUNT_CAMPAIGN:
            budget = float(action.params.get("budget", 0.0))
            if budget <= 0 or budget > cfg.max_campaign_budget:
                block("campaign_cap", f"Budget {budget:,.0f} is outside 1-{cfg.max_campaign_budget:,.0f}.")
            else:
                ok("campaign_cap", f"Budget {budget:,.0f} is within the cap.")
            if lead and cover < lead:
                block("scarce_stock", "Driving demand to a SKU that will run out before restock arrives.")
            if allowed and budget > cfg.auto_campaign_budget:
                needs("campaign_approval", f"Campaigns above {cfg.auto_campaign_budget:,.0f} need sign-off.")

        if action.action_type == ActionType.RESTOCK:
            qty = float(action.params.get("quantity", 0.0))
            if qty <= 0:
                block("restock_quantity", "Restock quantity must be positive.")
            else:
                value = qty * float(unit_cost or price * 0.6)
                ok("restock_quantity", f"Order of {qty:,.0f} units (about {value:,.0f} at cost).")
                if value > cfg.auto_restock_value:
                    needs("purchase_approval", f"Purchase orders above {cfg.auto_restock_value:,.0f} need sign-off.")

        if action.action_type == ActionType.HOLD:
            ok("hold", "No change is made.")

        costly = {ActionType.REDUCE_PRICE, ActionType.RUN_DISCOUNT_CAMPAIGN}
        if allowed and not approval and action.action_type in costly and action.expected_impact < 0:
            needs("negative_impact", f"Expected {action.impact_basis or 'impact'} is {action.expected_impact:,.0f}.")

        return allowed, approval, checks, max(0.0, min(1.0, score))

from __future__ import annotations

from datetime import UTC, datetime

from app.schemas.contracts import ActionType, BusinessEvent, DecisionRecord, OutcomeReport, utcnow


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


class OutcomeEvaluatorAgent:
    """Measures what an action actually did, once data from after it exists.

    The comparison is against the forecast made at decision time (what would
    have happened anyway), not against the slump that triggered the action.
    """

    def pending(self, decision: DecisionRecord) -> OutcomeReport:
        ctx = decision.report.context
        return OutcomeReport(
            decision_id=decision.decision_id,
            trace_id=decision.trace_id,
            measured=False,
            pre_kpis={
                "forecast_daily_units": float(ctx.get("daily_demand") or 0.0),
                "price": float(ctx.get("price") or 0.0),
                "conversion_rate": float(ctx.get("recent_conversion_rate") or 0.0),
                "days_of_cover": float(ctx.get("days_of_cover") or 0.0),
            },
            effectiveness="pending",
            notes=["Post the following days of trading data to measure this action against its forecast."],
        )

    def measure(self, decision: DecisionRecord, events: list[BusinessEvent]) -> OutcomeReport:
        ctx = decision.report.context
        as_of = ctx.get("as_of")
        rows = [e for e in events if e.product_id == decision.product_id]
        if as_of:
            cutoff = datetime.fromisoformat(as_of)
            rows = [e for e in rows if _naive(e.timestamp) > _naive(cutoff)]
        rows.sort(key=lambda e: e.timestamp)
        if not rows:
            raise ValueError("No rows for this SKU dated after the decision's data.")

        days = len(rows)
        forecast = decision.report.forecast.points[:days] or [float(ctx.get("daily_demand") or 0.0)] * days
        expected_units = _avg(forecast)
        actual_units = _avg([e.sales for e in rows])
        pre_price = float(ctx.get("price") or rows[0].price)
        unit_cost = ctx.get("unit_cost")
        action = decision.chosen_action

        pre = {"expected_daily_units": round(expected_units, 3), "price": pre_price}
        post = {
            "daily_units": round(actual_units, 3),
            "avg_price": round(_avg([e.price for e in rows]), 3),
            "in_stock_rate": round(sum(1 for e in rows if e.inventory > 0) / days, 4),
            "conversion_rate": round(_avg([e.conversions / max(e.traffic, 1.0) for e in rows]), 5),
        }
        notes: list[str] = []

        if action.action_type == ActionType.RESTOCK:
            score = 2 * post["in_stock_rate"] - 1
            notes.append(f"In stock on {post['in_stock_rate']:.0%} of the {days} days measured.")
        elif action.action_type in {ActionType.REDUCE_PRICE, ActionType.RUN_DISCOUNT_CAMPAIGN}:
            c = float(unit_cost) if unit_cost else 0.0
            actual = _avg([e.sales * (e.price - c) for e in rows])
            expected = expected_units * (pre_price - c)
            if action.action_type == ActionType.RUN_DISCOUNT_CAMPAIGN:
                actual -= float(action.params.get("budget", 0.0)) / 7
            basis = "gross margin" if c else "revenue"
            lift = actual / expected - 1 if expected > 0 else 0.0
            pre[f"expected_daily_{basis.replace(' ', '_')}"] = round(expected, 2)
            post[f"daily_{basis.replace(' ', '_')}"] = round(actual, 2)
            score = lift
            notes.append(f"Daily {basis} {lift:+.1%} against what the forecast expected without the action.")
        elif action.action_type == ActionType.SEND_ALERT:
            base_cr = float(ctx.get("recent_conversion_rate") or 0.0)
            pre["conversion_rate"] = base_cr
            score = post["conversion_rate"] / base_cr - 1 if base_cr > 0 else 0.0
            notes.append(f"Conversion rate {score:+.1%} since the alert.")
        else:
            score = actual_units / expected_units - 1 if expected_units > 0 else 0.0
            notes.append(f"Units {score:+.1%} against forecast with no action taken.")

        score = max(-1.0, min(1.0, score))
        effectiveness = "positive" if score > 0.03 else "negative" if score < -0.03 else "neutral"
        shared = set(pre) & set(post)
        return OutcomeReport(
            decision_id=decision.decision_id,
            trace_id=decision.trace_id,
            measured=True,
            pre_kpis=pre,
            post_kpis=post,
            deltas={k: round(post[k] - pre[k], 4) for k in shared},
            effectiveness=effectiveness,
            score=round(score, 4),
            notes=notes,
            measured_at=utcnow(),
        )


def _naive(ts: datetime) -> datetime:
    return ts.astimezone(UTC).replace(tzinfo=None) if ts.tzinfo else ts

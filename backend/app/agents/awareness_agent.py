from __future__ import annotations

import math

from app.core.settings import Settings
from app.models.forecast import SalesForecaster
from app.schemas.contracts import BusinessEvent, ForecastBand, IssueType, SituationReport
from app.services.inbound import InboundStock, naive

# Which issue leads when several are true at once. Running out of stock costs sales
# immediately and cannot be fixed by any demand lever, so it always comes first.
PRIORITY = [
    IssueType.INVENTORY_RISK,
    IssueType.CONVERSION_DROP,
    IssueType.SALES_DROP,
    IssueType.OVERSTOCK,
    IssueType.TRAFFIC_SPIKE,
]


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


class SituationAwarenessAgent:
    """Reads one SKU's history and says what, if anything, needs attention."""

    def __init__(self, settings: Settings, forecaster: SalesForecaster) -> None:
        self.settings = settings
        self.forecaster = forecaster

    def run(self, events: list[BusinessEvent], inbound: InboundStock | None = None) -> SituationReport:
        inbound = inbound or InboundStock()
        product_id = events[-1].product_id if events else ""
        if len(events) < 3:
            return SituationReport(
                product_id=product_id,
                issue_type=IssueType.NORMAL,
                confidence=0.3,
                observations=["Fewer than three periods of data; not enough to judge this SKU."],
                risk_score=0.1,
            )

        n = len(events)
        window = 3 if n < 14 else 7
        recent, baseline = events[-window:], events[:-window]
        latest = events[-1]

        units = [e.sales for e in events]
        # Days that ended with no stock only show what was available, not what
        # people wanted (censored demand). Leave them out of the demand estimate.
        in_stock_units = [e.sales for e in events if e.inventory > 0]
        demand_series = in_stock_units if len(in_stock_units) >= 3 else units
        lead = latest.lead_time_days or self.settings.default_lead_time_days
        review = self.settings.review_period_days
        horizon = int(min(28, max(7, math.ceil(lead + review))))
        fc = self.forecaster.forecast(demand_series, horizon=horizon)
        daily = max(fc.daily_mean, 0.0)

        sigma = fc.residual_std or _std(demand_series)
        safety = self.settings.service_level_z * sigma * math.sqrt(lead)
        reorder_point = daily * lead + safety
        order_up_to = daily * (lead + review) + safety
        inventory = latest.inventory
        if inventory <= 0:
            cover = 0.0
        else:
            cover = min(inventory / daily, 999.0) if daily > 0 else 999.0

        stockout_days = sum(1 for e in recent if e.inventory <= 0)
        stock_constrained = stockout_days > 0

        # Orders are sized on the stock position (on hand plus on order). On hand
        # alone would place the same order again on every scan until it arrives.
        on_order = inbound.quantity
        position = inventory + on_order
        sold_out = inventory <= 0 and stockout_days > 0 and on_order <= 0
        needs_order = sold_out or (daily > 0 and position <= reorder_point)
        late = inbound.late_quantity > 0 and inbound.next_arrival is None
        days_to_arrival: float | None = None
        if on_order > 0 and not late:
            # Stock on order that only the export knows about has no date; assume a full lead time.
            days_to_arrival = (
                float((inbound.next_arrival.date() - naive(latest.timestamp).date()).days)
                if inbound.next_arrival
                else lead
            )
        # Under a day short is within forecast error and not worth a phone call.
        runs_out_first = on_order > 0 and inventory <= reorder_point and (late or cover + 1 <= (days_to_arrival or 0.0))

        wait = lead if days_to_arrival is None else days_to_arrival
        units_short = max(0.0, daily * wait - inventory)
        if needs_order:
            units_short = max(units_short, daily * lead - position)
        revenue_at_risk = units_short * latest.price

        base_units = _avg([e.sales for e in baseline])
        recent_units = _avg([e.sales for e in recent])
        sales_drop = 1 - recent_units / base_units if base_units > 0 else 0.0
        base_cr = _avg([e.conversions / max(e.traffic, 1.0) for e in baseline])
        recent_cr = _avg([e.conversions / max(e.traffic, 1.0) for e in recent])
        conv_drop = 1 - recent_cr / base_cr if base_cr > 0 else 0.0
        base_traffic = _avg([e.traffic for e in baseline])
        recent_traffic = _avg([e.traffic for e in recent])
        traffic_change = recent_traffic / base_traffic - 1 if base_traffic > 0 else 0.0

        observations = [
            f"Forecast demand {daily:.1f} units/day; {inventory:g} on hand covers {cover:.1f} days "
            f"against a {lead:g}-day lead time.",
            f"Recent units {_pct(-sales_drop)} and conversion rate {_pct(-conv_drop)} versus the prior period; "
            f"traffic {_pct(traffic_change)}.",
        ]

        issues: list[IssueType] = []
        if on_order > 0:
            if late:
                due = f"{inbound.days_late} day(s) late"
            elif inbound.next_arrival:
                due = f"next delivery expected {inbound.next_arrival.date().isoformat()}"
            else:
                due = "no delivery date in the export"
            observations.append(f"{on_order:g} units are already on order ({due}).")
        if needs_order or runs_out_first:
            issues.append(IssueType.INVENTORY_RISK)
        if needs_order:
            subject = "Stock including what is on order" if on_order > 0 else "Stock"
            observations.append(
                f"{subject} is at or below the reorder point "
                f"({reorder_point:.0f} units incl. {safety:.0f} safety stock)."
            )
        elif runs_out_first:
            observations.append("Enough is on order, but the shelf is likely to be empty before it arrives.")
        elif on_order > 0 and inventory <= reorder_point:
            observations.append("What is on order covers the reorder point, so no new order is needed.")
        if stock_constrained:
            observations.append(
                f"Out of stock on {stockout_days} recent day(s): the drop in sales is a supply problem, "
                "so demand levers are held back."
            )
        if not stock_constrained and sales_drop > 0.2 and conv_drop > 0.15 and traffic_change > -0.1:
            issues.append(IssueType.CONVERSION_DROP)
            observations.append(
                "Visitors are still arriving but fewer buy: check price, reviews, the page and checkout."
            )
        elif not stock_constrained and sales_drop > 0.2:
            issues.append(IssueType.SALES_DROP)
            observations.append("Demand fell with traffic; this looks like a demand or visibility problem.")
        if n >= 7 and cover > self.settings.overstock_days and IssueType.INVENTORY_RISK not in issues:
            issues.append(IssueType.OVERSTOCK)
            observations.append(
                f"{cover:.0f} days of cover is above the {self.settings.overstock_days:g}-day overstock line; "
                "cash is tied up in stock."
            )
        if traffic_change >= 0.5:
            issues.append(IssueType.TRAFFIC_SPIKE)
            observations.append("Traffic is up by half or more; make sure stock and ads can absorb it.")

        issue = next((i for i in PRIORITY if i in issues), IssueType.NORMAL)
        if issue == IssueType.INVENTORY_RISK:
            risk = 0.55 + 0.45 * _clamp(1 - cover / max(lead, 1e-6))
        elif issue == IssueType.CONVERSION_DROP:
            risk = min(0.9, 0.4 + 0.6 * sales_drop + 0.2 * conv_drop)
        elif issue == IssueType.SALES_DROP:
            risk = min(0.85, 0.35 + 0.7 * sales_drop)
        elif issue == IssueType.OVERSTOCK:
            over = (cover - self.settings.overstock_days) / self.settings.overstock_days
            risk = 0.35 + min(0.3, over * 0.3)
        elif issue == IssueType.TRAFFIC_SPIKE:
            risk = 0.3
        else:
            risk = 0.1
            observations.append("Nothing needs action today.")

        confidence = _clamp(0.4 + 0.3 * min(n, 21) / 21 + 0.25 * fc.confidence, 0.0, 0.95)
        return SituationReport(
            product_id=product_id,
            issue_type=issue,
            issues=issues,
            confidence=round(confidence, 4),
            observations=observations,
            risk_score=round(_clamp(risk), 4),
            context={
                "periods": n,
                "as_of": latest.timestamp.isoformat(),
                "price": latest.price,
                "unit_cost": latest.unit_cost,
                "inventory": inventory,
                "lead_time_days": lead,
                "daily_demand": round(daily, 3),
                "demand_std": round(sigma, 3),
                "safety_stock": round(safety, 2),
                "reorder_point": round(reorder_point, 2),
                "order_up_to": round(order_up_to, 2),
                "days_of_cover": round(cover, 2),
                "on_order": round(on_order, 2),
                "needs_order": needs_order,
                "next_arrival": inbound.next_arrival.date().isoformat() if inbound.next_arrival else None,
                "days_to_arrival": days_to_arrival,
                "days_late": inbound.days_late,
                "revenue_at_risk": round(revenue_at_risk, 2),
                "weekly_revenue": round(daily * 7 * latest.price, 2),
                "sales_drop_pct": round(sales_drop, 4),
                "conversion_drop_pct": round(conv_drop, 4),
                "traffic_change_pct": round(traffic_change, 4),
                "stockout_days": stockout_days,
                "recent_conversion_rate": round(recent_cr, 5),
            },
            forecast=ForecastBand(
                history=[round(u, 3) for u in units[-28:]],
                points=fc.points,
                lower=fc.lower,
                upper=fc.upper,
                daily_mean=round(daily, 3),
                version=fc.version,
            ),
        )


def _std(values: list[float]) -> float:
    m = _avg(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values))


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _pct(value: float) -> str:
    return f"{value * 100:+.1f}%"

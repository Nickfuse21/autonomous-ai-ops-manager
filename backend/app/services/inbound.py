"""Stock that has been ordered but has not arrived yet.

A reorder decision has to look at on hand plus on order. Looking at on hand
alone places the same order again on every scan until the delivery lands.

All dates here are dates in the trading data, not the wall clock, so replaying
or importing last month's export behaves the same as running live.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import mean, median

from app.schemas.contracts import BusinessEvent, DecisionRecord, utcnow
from app.storage.sqlite_store import DecisionStore

# A delivery that is a few units short or miscounted still closes its order.
SHORT_DELIVERY_TOLERANCE = 0.05
# Smaller rises in stock are counting corrections, not deliveries.
MIN_DELIVERY_SHARE = 0.1


@dataclass(frozen=True)
class InboundStock:
    quantity: float = 0.0
    next_arrival: datetime | None = None  # earliest delivery that is not late
    late_quantity: float = 0.0
    days_late: int = 0  # of the oldest late order


def naive(ts: datetime) -> datetime:
    return ts.astimezone(UTC).replace(tzinfo=None) if ts.tzinfo else ts


def _typical_step(events: list[BusinessEvent]) -> timedelta:
    """Usual spacing between rows: a day for most exports, a week for weekly ones."""
    stamps = [naive(e.timestamp) for e in events]
    gaps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:], strict=False) if b > a]
    return timedelta(seconds=median(gaps)) if gaps else timedelta(days=1)


class InboundTracker:
    def __init__(self, store: DecisionStore) -> None:
        self.store = store

    def place(self, decision: DecisionRecord, quantity: float, lead_time_days: float) -> None:
        """Record an order that was just sent.

        Sign-off can come days after the scan, so the time spent waiting is added
        to the date of the data the decision was based on.
        """
        as_of = datetime.fromisoformat(decision.report.context["as_of"])
        placed_at = naive(as_of) + max(utcnow() - decision.timestamp, timedelta(0))
        expected_at = placed_at + timedelta(days=lead_time_days)
        self.store.add_order(decision.decision_id, decision.product_id, quantity, placed_at, expected_at)

    def update(self, events: list[BusinessEvent]) -> InboundStock:
        """Match rises in stock to open orders, then say what is still to come.

        ``events`` is one SKU's history, oldest first.
        """
        latest = events[-1]
        sku, as_of = latest.product_id, naive(latest.timestamp)
        self._receive(sku, events)
        orders = self.store.orders(status="open", product_id=sku)
        due = [(o["quantity"] - o["received"], datetime.fromisoformat(o["expected_at"])) for o in orders]
        late = [(qty, at) for qty, at in due if at.date() < as_of.date()]
        on_time = [at for _, at in due if at.date() >= as_of.date()]
        tracked = sum(qty for qty, _ in due)
        # The export may list orders placed elsewhere, or miss ones sent from here.
        # They usually overlap, so take the larger figure instead of adding them.
        quantity = max(tracked, latest.on_order or 0.0)
        next_arrival = min(on_time) if on_time else None
        return InboundStock(
            quantity=quantity,
            next_arrival=next_arrival,
            late_quantity=sum(qty for qty, _ in late),
            days_late=max(((as_of.date() - at.date()).days for _, at in late), default=0),
        )

    def _receive(self, sku: str, events: list[BusinessEvent]) -> None:
        latest = events[-1]
        seen = self.store.stock_seen(sku)
        if seen and naive(latest.timestamp) <= seen[0]:
            return  # this export has been read already, or is older than the last one
        orders = self.store.orders(status="open", product_id=sku)
        if orders and seen:
            seen_at, stock = seen
            previous = seen_at
            step = _typical_step(events)
            unseen_rate = mean(e.sales for e in events)
            for event in events:
                ts = naive(event.timestamp)
                if ts <= seen_at:
                    continue
                arrived = event.inventory - stock + event.sales
                # Periods missing from the export also sold stock. Estimate it, or a
                # delivery that landed in the gap looks smaller than it was.
                unseen = max(0.0, (ts - previous) / step - 1) * unseen_rate
                stock, previous = event.inventory, ts
                waiting = [
                    o for o in orders if datetime.fromisoformat(o["placed_at"]) < ts and o["quantity"] > o["received"]
                ]
                if not waiting:
                    continue
                first_open = waiting[0]["quantity"] - waiting[0]["received"]
                if arrived <= event.sales or arrived < MIN_DELIVERY_SHARE * first_open:
                    continue
                arrived += unseen
                for order in waiting:  # oldest first
                    taken = min(arrived, order["quantity"] - order["received"])
                    order["received"] += taken
                    arrived -= taken
                    if arrived <= 0:
                        break
            for order in orders:
                done = order["quantity"] - order["received"] <= SHORT_DELIVERY_TOLERANCE * order["quantity"]
                self.store.update_order(order["decision_id"], order["received"], "received" if done else "open")
        self.store.set_stock_seen(sku, naive(latest.timestamp), latest.inventory)

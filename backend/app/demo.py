"""A small, deterministic catalogue used by the demo endpoint and the tests.

Each SKU has four weeks of history that shows one typical situation, plus a week
of "after" data used to measure whatever action was taken.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from app.schemas.contracts import BusinessEvent

START = datetime(2026, 11, 16, 9, 0)
HISTORY_DAYS = 28
AFTER_DAYS = 7

# sku: (price, unit_cost, lead_time_days, opening_inventory)
CATALOG = {
    "TEE-BLK-M": (24.0, 6.0, 10, 1690),
    "MUG-CER-01": (18.0, 5.0, 7, 1750),
    "HOOD-GRY-L": (55.0, 21.0, 21, 680),
    "CAP-NVY": (22.0, 7.0, 7, 700),
    "BTL-STEEL": (30.0, 11.0, 10, 520),
    "SOCK-3PK": (14.0, 3.5, 14, 1170),
}


def _day(i: int) -> datetime:
    return START + timedelta(days=i)


def _shape(sku: str, i: int, rng: random.Random) -> tuple[float, float]:
    """Return (traffic, conversion rate) for day i of history (0..27) or after (28..)."""
    jitter = rng.uniform(0.93, 1.07)
    if sku == "TEE-BLK-M":  # selling faster every week: will stock out before the order lands
        return 900 * (1 + i * 0.02) * jitter, 0.045
    if sku == "MUG-CER-01":  # visitors keep coming, buyers stop: broken page or price gap
        cr = 0.042 if i < 21 else 0.024
        if i >= HISTORY_DAYS:
            cr = 0.039  # recovers after the page is fixed
        return 1000 * jitter, cr
    if sku == "HOOD-GRY-L":  # slow mover with a big buy behind it
        return 140 * jitter, 0.022
    if sku == "CAP-NVY":  # traffic falls away: demand or visibility problem
        traffic = 650 if i < 21 else 420
        return traffic * jitter, 0.03
    if sku == "SOCK-3PK":  # trending: traffic up sharply in the last week
        traffic = 700 if i < 21 else 1250
        return traffic * jitter, 0.034
    return 500 * jitter, 0.024  # BTL-STEEL: steady


def generate(include_after: bool = False) -> list[BusinessEvent]:
    rng = random.Random(21)
    events: list[BusinessEvent] = []
    days = HISTORY_DAYS + (AFTER_DAYS if include_after else 0)
    for sku, (price, unit_cost, lead, opening) in CATALOG.items():
        inventory = float(opening)
        for i in range(days):
            traffic, cr = _shape(sku, i, rng)
            sale_price = price
            conversions = round(traffic * cr)
            units = float(conversions)
            if i == HISTORY_DAYS and sku in {"TEE-BLK-M", "SOCK-3PK"}:
                inventory += 900  # the restock arrives
            units = min(units, inventory)
            inventory -= units
            events.append(
                BusinessEvent(
                    timestamp=_day(i),
                    product_id=sku,
                    sales=units,
                    traffic=round(traffic),
                    conversions=conversions,
                    inventory=inventory,
                    price=sale_price,
                    unit_cost=unit_cost,
                    lead_time_days=lead,
                )
            )
    return events


def history() -> list[BusinessEvent]:
    return generate(include_after=False)


def after() -> list[BusinessEvent]:
    return [e for e in generate(include_after=True) if e.timestamp >= _day(HISTORY_DAYS)]

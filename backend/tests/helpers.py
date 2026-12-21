from __future__ import annotations

from datetime import datetime, timedelta

START = datetime(2026, 11, 1, 9, 0)


def rows(
    sku: str,
    units: list[float],
    inventory: list[float] | float,
    price: float = 20.0,
    unit_cost: float | None = 6.0,
    traffic: list[float] | float = 1000.0,
    lead: float | None = 7.0,
    start: datetime = START,
) -> list[dict]:
    out = []
    for i, u in enumerate(units):
        inv = inventory[i] if isinstance(inventory, list) else inventory
        tr = traffic[i] if isinstance(traffic, list) else traffic
        row = {
            "timestamp": (start + timedelta(days=i)).isoformat(),
            "product_id": sku,
            "sales": u,
            "traffic": tr,
            "conversions": u,
            "inventory": inv,
            "price": price,
            "lead_time_days": lead,
        }
        if unit_cost is not None:
            row["unit_cost"] = unit_cost
        out.append(row)
    return out

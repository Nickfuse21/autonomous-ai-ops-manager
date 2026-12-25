"""Read daily SKU exports from Shopify, WooCommerce or a spreadsheet.

Column names vary by tool, so common aliases are accepted. Only date, SKU, units
sold, stock on hand and price are required.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime

from pydantic import ValidationError

from app.schemas.contracts import BusinessEvent

ALIASES: dict[str, tuple[str, ...]] = {
    "timestamp": ("timestamp", "date", "day", "period"),
    "product_id": ("product_id", "sku", "variant_sku", "item", "product"),
    "sales": ("sales", "units", "units_sold", "quantity", "qty_sold", "net_quantity"),
    "traffic": ("traffic", "sessions", "visits", "views", "visitors"),
    "conversions": ("conversions", "orders", "orders_count"),
    "inventory": ("inventory", "on_hand", "stock", "available", "inventory_on_hand", "ending_inventory"),
    "price": ("price", "unit_price", "selling_price"),
    "unit_cost": ("unit_cost", "cost_per_item", "cogs", "landed_cost"),
    "lead_time_days": ("lead_time_days", "lead_time", "supplier_lead_time"),
    "on_order": ("on_order", "incoming", "inbound", "units_on_order"),
    "cost": ("cost", "operating_cost"),
}
REQUIRED = ("timestamp", "product_id", "sales", "inventory", "price")
MAX_ROWS = 50_000

TEMPLATE = (
    "date,sku,units_sold,sessions,orders,on_hand,price,unit_cost,lead_time_days,on_order\n"
    "2026-12-01,TEE-BLK-M,42,930,42,610,24.00,6.00,10,0\n"
    "2026-12-02,TEE-BLK-M,47,960,47,563,24.00,6.00,10,0\n"
)


class CsvImportError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors[:3]))
        self.errors = errors


def _norm(name: str) -> str:
    return name.strip().lower().replace(" ", "_").replace("-", "_")


def _number(raw: str) -> float | None:
    raw = (raw or "").strip().replace(",", "")
    for sym in ("$", "£", "€", "₹"):
        raw = raw.replace(sym, "")
    return float(raw) if raw else None


def _date(raw: str) -> datetime:
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def parse_csv(data: bytes) -> list[BusinessEvent]:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise CsvImportError(["The file is empty or has no header row."])

    headers = {_norm(h): h for h in reader.fieldnames if h}
    mapping: dict[str, str] = {}
    for field, names in ALIASES.items():
        for name in names:
            if name in headers:
                mapping[field] = headers[name]
                break
    missing = [f for f in REQUIRED if f not in mapping]
    if missing:
        wanted = ", ".join(f"{m} (or {', '.join(ALIASES[m][1:3])})" for m in missing)
        raise CsvImportError([f"Missing column(s): {wanted}."])

    events: list[BusinessEvent] = []
    errors: list[str] = []
    for line, row in enumerate(reader, start=2):
        if line - 1 > MAX_ROWS:
            errors.append(f"More than {MAX_ROWS:,} rows; split the file.")
            break
        if not any((v or "").strip() for v in row.values()):
            continue
        try:
            values = {f: row.get(col, "") for f, col in mapping.items()}
            units = _number(values["sales"]) or 0.0
            event = BusinessEvent(
                timestamp=_date(values["timestamp"]),
                product_id=values["product_id"],
                sales=units,
                traffic=_number(values.get("traffic", "")) or 0.0,
                conversions=_number(values.get("conversions", "")) or units,
                inventory=_number(values["inventory"]) or 0.0,
                price=_number(values["price"]) or 0.0,
                unit_cost=_number(values.get("unit_cost", "")),
                lead_time_days=_number(values.get("lead_time_days", "")),
                on_order=_number(values.get("on_order", "")),
                cost=_number(values.get("cost", "")) or 0.0,
            )
            events.append(event)
        except (ValueError, ValidationError) as exc:
            detail = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
            errors.append(f"Row {line}: {detail}")
        if len(errors) >= 20:
            break
    if errors:
        raise CsvImportError(errors)
    if not events:
        raise CsvImportError(["No data rows found."])
    return events

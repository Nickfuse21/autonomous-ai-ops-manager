from __future__ import annotations

from collections import defaultdict
from statistics import mean, median

from app.schemas.contracts import BusinessEvent, IngestionResult


class IngestionAgent:
    """Orders, de-duplicates and sanity-checks raw trading rows.

    Rows are sorted by time per SKU. When two rows share a SKU and timestamp the
    later one wins (re-sent exports are common). Outliers are flagged with a
    median-absolute-deviation test per SKU, which is not skewed by the very spike
    it is trying to find, unlike a mean and standard deviation test.
    """

    def run(self, events: list[BusinessEvent]) -> IngestionResult:
        anomalies: list[str] = []
        latest: dict[tuple[str, str], BusinessEvent] = {}
        for event in events:
            key = (event.product_id, event.timestamp.isoformat())
            if key in latest:
                anomalies.append(f"Duplicate row for {event.product_id} at {key[1]}; kept the last one.")
            latest[key] = event

        cleaned = sorted(latest.values(), key=lambda e: (e.product_id, e.timestamp))
        for event in cleaned:
            if event.conversions > event.traffic > 0:
                anomalies.append(
                    f"{event.product_id} on {event.timestamp.date()}: more conversions than visits; check the export."
                )

        by_sku: dict[str, list[BusinessEvent]] = defaultdict(list)
        for event in cleaned:
            by_sku[event.product_id].append(event)
        for sku, rows in by_sku.items():
            if len(rows) < 5:
                continue
            values = [r.sales for r in rows]
            center = median(values)
            mad = median(abs(v - center) for v in values)
            if mad == 0:
                continue
            for row in rows:
                if abs(row.sales - center) / (1.4826 * mad) > 3.5:
                    anomalies.append(f"Unusual sales for {sku} on {row.timestamp.date()}: {row.sales:g} units.")

        if cleaned:
            summary = {
                "rows": float(len(cleaned)),
                "skus": float(len(by_sku)),
                "avg_sales": round(mean(e.sales for e in cleaned), 2),
                "avg_traffic": round(mean(e.traffic for e in cleaned), 2),
                "avg_conversion_rate": round(mean(e.conversions / max(e.traffic, 1.0) for e in cleaned), 4),
                "avg_inventory": round(mean(e.inventory for e in cleaned), 2),
            }
        else:
            summary = {
                "rows": 0.0,
                "skus": 0.0,
                "avg_sales": 0.0,
                "avg_traffic": 0.0,
                "avg_conversion_rate": 0.0,
                "avg_inventory": 0.0,
            }
        return IngestionResult(cleaned_events=cleaned, anomalies=anomalies, summary=summary)

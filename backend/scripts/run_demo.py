"""Scan the sample catalogue and print what the engine decided for each SKU."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def main() -> None:
    client = TestClient(app)
    resp = client.post("/api/demo/seed")
    resp.raise_for_status()
    body = resp.json()
    print(f"{'SKU':<12} {'issue':<16} {'cover':>6} {'action':<22} {'status':<21} {'impact':>9}")
    for item in body["items"]:
        cover = item["days_of_cover"]
        print(
            f"{item['product_id']:<12} {item['issue_type']:<16} {cover:>6.1f} {item['action']:<22} "
            f"{item['status']:<21} {item['expected_impact']:>9,.0f}"
        )
    s = body["summary"]
    print(
        f"\nRevenue at risk {s['revenue_at_risk']:,.0f}; {s['awaiting_approval']} waiting for approval; "
        f"{body['measured']} outcomes measured."
    )


if __name__ == "__main__":
    main()

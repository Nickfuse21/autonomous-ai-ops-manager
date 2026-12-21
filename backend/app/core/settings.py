"""Runtime configuration, read from environment variables.

Everything has a safe local default so the service runs with no setup. Values are
read when the engine is built, which lets tests point the service at a temporary
data directory before the first request.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _origins() -> list[str]:
    raw = os.environ.get("CORS_ORIGINS", "*").strip()
    if raw == "*":
        return ["*"]
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    return origins or ["*"]


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    api_key: str
    webhook_url: str
    webhook_secret: str
    webhook_timeout_s: float
    default_lead_time_days: float
    review_period_days: float
    service_level_z: float
    price_elasticity: float
    overstock_days: float
    auto_po_limit: float
    cors_origins: list[str] = field(default_factory=lambda: ["*"])

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = Path(os.environ.get("OPS_DATA_DIR") or _BACKEND_ROOT / "storage")
        db_path = Path(os.environ.get("OPS_DB_PATH") or data_dir / "ops.db")
        return cls(
            data_dir=data_dir,
            db_path=db_path,
            api_key=os.environ.get("OPS_API_KEY", "").strip(),
            webhook_url=os.environ.get("OPS_ACTION_WEBHOOK_URL", "").strip(),
            webhook_secret=os.environ.get("OPS_WEBHOOK_SECRET", "").strip(),
            webhook_timeout_s=_float("OPS_WEBHOOK_TIMEOUT_S", 5.0),
            default_lead_time_days=_float("OPS_DEFAULT_LEAD_TIME_DAYS", 7.0),
            review_period_days=_float("OPS_REVIEW_PERIOD_DAYS", 7.0),
            # 1.65 is roughly a 95% cycle service level.
            service_level_z=_float("OPS_SERVICE_LEVEL_Z", 1.65),
            # Units change per unit of relative price change. -1.5 is a common
            # starting point for discretionary e-commerce goods.
            price_elasticity=_float("OPS_PRICE_ELASTICITY", -1.5),
            overstock_days=_float("OPS_OVERSTOCK_DAYS", 90.0),
            auto_po_limit=_float("OPS_AUTO_PO_LIMIT", 5000.0),
            cors_origins=_origins(),
        )

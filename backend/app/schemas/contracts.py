from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


class IssueType(str, Enum):
    INVENTORY_RISK = "inventory_risk"
    SALES_DROP = "sales_drop"
    CONVERSION_DROP = "conversion_drop"
    TRAFFIC_SPIKE = "traffic_spike"
    OVERSTOCK = "overstock"
    NORMAL = "normal"


class ActionType(str, Enum):
    RESTOCK = "restock"
    REDUCE_PRICE = "reduce_price"
    RUN_DISCOUNT_CAMPAIGN = "run_discount_campaign"
    SEND_ALERT = "send_alert"
    HOLD = "hold"


class DecisionStatus(str, Enum):
    APPROVED = "approved"
    NEEDS_HUMAN_APPROVAL = "needs_human_approval"
    REJECTED = "rejected"
    REJECTED_BY_POLICY = "rejected_by_policy"
    SUPERSEDED = "superseded"  # a newer scan replaced it before anyone signed it off
    EXECUTED = "executed"
    FAILED = "failed"


class BusinessEvent(BaseModel):
    """One day (or period) of trading data for one SKU.

    ``sales`` is units sold in the period. ``cost`` is the period's operating cost
    and is kept for older clients; margin guardrails use ``unit_cost``.
    """

    timestamp: datetime
    product_id: str = Field(min_length=1, max_length=120)
    sales: float = Field(ge=0)
    traffic: float = Field(ge=0)
    conversions: float = Field(ge=0)
    cost: float = Field(default=0.0, ge=0)
    inventory: float = Field(ge=0)
    price: float = Field(gt=0)
    unit_cost: float | None = Field(default=None, gt=0)
    lead_time_days: float | None = Field(default=None, gt=0, le=365)
    on_order: float | None = Field(default=None, ge=0, description="Units ordered from the supplier, not yet received")

    @field_validator("product_id")
    @classmethod
    def _strip_sku(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("product_id cannot be blank")
        return value


class IngestionResult(BaseModel):
    cleaned_events: list[BusinessEvent]
    anomalies: list[str]
    summary: dict[str, float]


class ForecastBand(BaseModel):
    history: list[float] = Field(default_factory=list)
    points: list[float] = Field(default_factory=list)
    lower: list[float] = Field(default_factory=list)
    upper: list[float] = Field(default_factory=list)
    daily_mean: float = 0.0
    version: str = ""


class SituationReport(BaseModel):
    product_id: str = ""
    issue_type: IssueType
    issues: list[IssueType] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    observations: list[str]
    risk_score: float = Field(ge=0, le=1)
    context: dict[str, Any] = Field(default_factory=dict)
    forecast: ForecastBand = Field(default_factory=ForecastBand)


class PolicyCheck(BaseModel):
    rule: str
    result: str  # "pass", "block" or "approval"
    detail: str


class CandidateAction(BaseModel):
    action_type: ActionType
    params: dict[str, Any] = Field(default_factory=dict)
    expected_impact: float = 0.0
    impact_basis: str = ""
    rule_score: float = Field(default=0.0, ge=0, le=1)
    impact_score: float = Field(default=0.0, ge=0, le=1)
    fit_score: float = Field(default=0.0, ge=0, le=1)
    history_score: float = Field(default=0.5, ge=0, le=1)
    total_score: float = Field(default=0.0, ge=0, le=1)
    allowed: bool = True
    needs_approval: bool = False
    checks: list[PolicyCheck] = Field(default_factory=list)
    rationale: str = ""


class DecisionRecord(BaseModel):
    decision_id: str = Field(default_factory=lambda: str(uuid4()))
    trace_id: str
    product_id: str = ""
    timestamp: datetime = Field(default_factory=utcnow)
    report: SituationReport
    options: list[CandidateAction]
    chosen_action: CandidateAction
    status: DecisionStatus
    policy_checks: list[PolicyCheck] = Field(default_factory=list)
    model_versions: dict[str, str] = Field(default_factory=dict)
    reviewer: str | None = None
    review_note: str | None = None
    reviewed_at: datetime | None = None


class ActionExecutionResult(BaseModel):
    action_id: str = Field(default_factory=lambda: str(uuid4()))
    decision_id: str
    trace_id: str
    action_type: ActionType
    success: bool
    idempotency_key: str
    retries: int = 0
    delivery: str = "simulated"  # "simulated", "webhook" or "skipped"
    details: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class OutcomeReport(BaseModel):
    decision_id: str
    trace_id: str
    measured: bool = False
    pre_kpis: dict[str, float] = Field(default_factory=dict)
    post_kpis: dict[str, float] = Field(default_factory=dict)
    deltas: dict[str, float] = Field(default_factory=dict)
    effectiveness: str = "pending"
    score: float = Field(default=0.0, ge=-1, le=1)
    notes: list[str] = Field(default_factory=list)
    measured_at: datetime | None = None


class DecisionCycleRequest(BaseModel):
    events: list[BusinessEvent]
    autonomous_mode: bool = True


class DecisionCycleResponse(BaseModel):
    trace_id: str
    ingestion: IngestionResult
    situation: SituationReport
    decision: DecisionRecord
    execution: ActionExecutionResult | None
    outcome: OutcomeReport | None
    memory_matches: list[dict[str, Any]] = Field(default_factory=list)


class CatalogScanRequest(BaseModel):
    events: list[BusinessEvent] = Field(min_length=1)
    autonomous_mode: bool = True


class ReviewRequest(BaseModel):
    reviewer: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=500)


class OutcomeMeasureRequest(BaseModel):
    events: list[BusinessEvent] = Field(min_length=1)


class ForecastPredictRequest(BaseModel):
    recent_sales: list[float] = Field(default_factory=list, description="Units per period, oldest first")
    horizon: int = Field(default=7, ge=1, le=60)
    # Accepted for compatibility with 0.x clients; the forecaster no longer uses them.
    traffic: float = Field(default=0.0, ge=0)
    conversions: float = Field(default=0.0, ge=0)


class ForecastPredictResponse(BaseModel):
    predicted_sales: float
    confidence: float
    version: str
    points: list[float] = Field(default_factory=list)
    lower: list[float] = Field(default_factory=list)
    upper: list[float] = Field(default_factory=list)

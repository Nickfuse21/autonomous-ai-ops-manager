from __future__ import annotations

import hmac
from datetime import UTC, datetime
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse

from app import __version__, demo
from app.core.logging import get_trace_id
from app.core.settings import Settings
from app.ingest.csv_import import TEMPLATE, CsvImportError, parse_csv
from app.schemas.contracts import (
    CatalogScanRequest,
    DecisionCycleRequest,
    DecisionCycleResponse,
    ForecastPredictRequest,
    ForecastPredictResponse,
    OutcomeMeasureRequest,
    OutcomeReport,
    ReviewRequest,
)
from app.services.engine import DecisionCycleEngine, DecisionNotFound, InvalidTransition, OrderNotFound

router = APIRouter(prefix="/api", tags=["ops-manager"])
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


@lru_cache(maxsize=1)
def get_engine() -> DecisionCycleEngine:
    return DecisionCycleEngine(Settings.from_env())


def require_key(x_api_key: str | None = Header(default=None)) -> None:
    """Writes need X-API-Key when OPS_API_KEY is set. Reads stay open for dashboards."""
    expected = get_engine().settings.api_key
    if expected and not hmac.compare_digest(x_api_key or "", expected):
        raise HTTPException(status_code=401, detail="Missing or invalid X-API-Key.")


def _not_found(exc: DecisionNotFound) -> HTTPException:
    return HTTPException(status_code=404, detail=f"Decision not found: {exc.args[0]}")


@router.get("/health")
def health() -> dict:
    engine = get_engine()
    return {
        "status": "ok",
        "service": "ops-manager",
        "version": __version__,
        "capabilities": ["catalog_scan", "csv_import", "forecast", "approvals", "orders", "outcomes", "webhooks"],
        "webhook_configured": bool(engine.settings.webhook_url),
        "auth_required": bool(engine.settings.api_key),
    }


@router.post("/forecast/predict", response_model=ForecastPredictResponse)
def predict_sales_forecast(payload: ForecastPredictRequest) -> ForecastPredictResponse:
    result = get_engine().predict_sales(payload.recent_sales, payload.horizon)
    return ForecastPredictResponse(
        predicted_sales=result.predicted_sales,
        confidence=result.confidence,
        version=result.version,
        points=result.points,
        lower=result.lower,
        upper=result.upper,
    )


@router.get("/dashboard")
def dashboard(
    limit: int = Query(default=20, ge=0, le=500),
    decision_status: str | None = Query(default=None),
) -> dict:
    """Everything the console needs in one round trip."""
    engine = get_engine()
    items, total = engine.store.summaries(limit=limit, status=decision_status)
    pending = engine.list_pending_approvals()
    return {
        "impact": engine.get_impact_summary(),
        "catalog": engine.store.latest_per_sku(),
        "pending_approvals": {"count": len(pending), "items": pending},
        "decisions": {"items": items, "total_count": total, "count": len(items)},
        "server_time": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


@router.get("/catalog")
def catalog() -> dict:
    items = get_engine().store.latest_per_sku()
    return {"count": len(items), "items": items}


@router.post("/catalog/scan", dependencies=[Depends(require_key)])
def scan_catalog(payload: CatalogScanRequest) -> dict:
    return get_engine().scan(get_trace_id(), payload.events, payload.autonomous_mode)


@router.post("/catalog/import", dependencies=[Depends(require_key)])
async def import_catalog(file: UploadFile = File(...), autonomous_mode: bool = Query(default=True)) -> dict:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="CSV is larger than 5 MB.")
    try:
        events = parse_csv(data)
    except CsvImportError as exc:
        raise HTTPException(
            status_code=422, detail={"message": "Could not read the CSV.", "errors": exc.errors}
        ) from exc
    return get_engine().scan(get_trace_id(), events, autonomous_mode)


@router.get("/catalog/template.csv", response_class=PlainTextResponse)
def csv_template() -> PlainTextResponse:
    return PlainTextResponse(
        TEMPLATE, media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="ops-template.csv"'}
    )


@router.post("/demo/seed", dependencies=[Depends(require_key)])
def seed_demo() -> dict:
    """Scan the sample catalogue, then measure executed actions with the week that followed."""
    engine = get_engine()
    result = engine.scan(get_trace_id(), demo.history(), autonomous_mode=True)
    measured = 0
    after = demo.after()
    for item in result["items"]:
        if item["status"] == "executed":
            engine.measure_outcome(item["decision_id"], after)
            measured += 1
    result["measured"] = measured
    return result


@router.post("/cycle/run", response_model=DecisionCycleResponse, dependencies=[Depends(require_key)])
def run_cycle(payload: DecisionCycleRequest) -> DecisionCycleResponse:
    if not payload.events:
        raise HTTPException(status_code=400, detail="events cannot be empty")
    try:
        return get_engine().run_cycle(get_trace_id(), payload.events, payload.autonomous_mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/cycle/demo", response_model=DecisionCycleResponse, dependencies=[Depends(require_key)])
def run_demo_cycle(
    autonomous_mode: bool = Query(default=True),
    sku: str = Query(default="MUG-CER-01", description="A SKU from the sample catalogue"),
) -> DecisionCycleResponse:
    events = [e for e in demo.history() if e.product_id == sku]
    if not events:
        raise HTTPException(status_code=404, detail=f"No sample SKU {sku}. Try one of: {', '.join(demo.CATALOG)}.")
    return get_engine().run_cycle(get_trace_id(), events, autonomous_mode)


@router.get("/decisions")
def list_decisions(
    limit: int = Query(default=0, ge=0, le=500),
    decision_status: str | None = Query(default=None),
    product_id: str | None = Query(default=None),
) -> dict:
    items, total = get_engine().store.summaries(limit=limit, status=decision_status, product_id=product_id)
    return {"count": len(items), "total_count": total, "items": items}


@router.get("/decisions/{decision_id}")
def get_decision(decision_id: str) -> dict:
    try:
        return get_engine().get_decision(decision_id)
    except DecisionNotFound as exc:
        raise _not_found(exc) from exc


@router.post("/decisions/{decision_id}/outcome", response_model=OutcomeReport, dependencies=[Depends(require_key)])
def measure_outcome(decision_id: str, payload: OutcomeMeasureRequest) -> OutcomeReport:
    try:
        return get_engine().measure_outcome(decision_id, payload.events)
    except DecisionNotFound as exc:
        raise _not_found(exc) from exc
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/approvals")
def list_pending_approvals() -> dict:
    items = get_engine().list_pending_approvals()
    return {"count": len(items), "items": items}


@router.post("/approvals/{decision_id}/approve", dependencies=[Depends(require_key)])
def approve_pending_decision(decision_id: str, payload: ReviewRequest) -> dict:
    try:
        return get_engine().approve_decision(decision_id, payload.reviewer, payload.note)
    except DecisionNotFound as exc:
        raise _not_found(exc) from exc
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/approvals/{decision_id}/reject", dependencies=[Depends(require_key)])
def reject_pending_decision(decision_id: str, payload: ReviewRequest) -> dict:
    try:
        return get_engine().reject_decision(decision_id, payload.reviewer, payload.note)
    except DecisionNotFound as exc:
        raise _not_found(exc) from exc
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/orders")
def list_orders(order_status: Literal["open", "received", "closed"] | None = Query(default=None)) -> dict:
    """Purchase orders sent from here, with what has arrived so far."""
    items = get_engine().store.orders(status=order_status)
    return {"count": len(items), "items": items}


@router.post("/orders/{decision_id}/close", dependencies=[Depends(require_key)])
def close_order(decision_id: str, payload: ReviewRequest) -> dict:
    try:
        return get_engine().close_order(decision_id, payload.reviewer, payload.note)
    except OrderNotFound as exc:
        raise HTTPException(status_code=404, detail=f"Order not found: {decision_id}") from exc
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/deliveries")
def deliveries(limit: int = Query(default=50, ge=1, le=500)) -> dict:
    items = get_engine().store.deliveries(limit)
    return {"count": len(items), "items": items}


@router.get("/impact-summary")
def impact_summary() -> dict:
    return get_engine().get_impact_summary()

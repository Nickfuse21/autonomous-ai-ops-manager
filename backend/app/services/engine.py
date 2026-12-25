from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

from app.agents.action_agent import ActionAgent
from app.agents.awareness_agent import SituationAwarenessAgent
from app.agents.decision_agent import DecisionAgent
from app.agents.ingestion_agent import IngestionAgent
from app.agents.outcome_agent import OutcomeEvaluatorAgent
from app.core.logging import get_logger
from app.core.settings import Settings
from app.models.forecast import ForecastResult, SalesForecaster
from app.policy.rules import PolicyConfig, PolicyEngine
from app.schemas.contracts import (
    ActionExecutionResult,
    ActionType,
    BusinessEvent,
    DecisionCycleResponse,
    DecisionRecord,
    DecisionStatus,
    IngestionResult,
    OutcomeReport,
    utcnow,
)
from app.services.inbound import InboundTracker, naive
from app.storage.sqlite_store import DecisionStore


class DecisionNotFound(KeyError):
    pass


class InvalidTransition(ValueError):
    pass


class OrderNotFound(KeyError):
    pass


class DecisionCycleEngine:
    """Runs detect -> decide -> guard -> act -> measure for each SKU."""

    def __init__(self, settings: Settings | None = None, transport=None) -> None:
        self.settings = settings or Settings.from_env()
        self.store = DecisionStore(self.settings.db_path)
        self.forecaster = SalesForecaster()
        self.policy_engine = PolicyEngine(PolicyConfig(auto_restock_value=self.settings.auto_po_limit))
        self.ingestion_agent = IngestionAgent()
        self.awareness_agent = SituationAwarenessAgent(self.settings, self.forecaster)
        self.decision_agent = DecisionAgent(self.policy_engine, self.settings)
        self.action_agent = ActionAgent(self.settings, self.store, transport=transport)
        self.outcome_agent = OutcomeEvaluatorAgent()
        self.inbound = InboundTracker(self.store)

    def predict_sales(self, recent_sales: list[float], horizon: int = 7) -> ForecastResult:
        return self.forecaster.forecast(recent_sales, horizon=horizon)

    # -- cycles ----------------------------------------------------------------

    def _cycle(
        self, trace_id: str, ingestion: IngestionResult, events: list[BusinessEvent], autonomous_mode: bool
    ) -> DecisionCycleResponse:
        logger = get_logger(trace_id)
        situation = self.awareness_agent.run(events, self.inbound.update(events))
        priors = self.store.priors(situation.issue_type.value)
        matches = self.store.similar(situation.issue_type.value)
        decision = self.decision_agent.decide(trace_id, situation, priors, autonomous_mode)
        logger.info(
            "sku=%s issue=%s action=%s score=%.3f status=%s",
            decision.product_id,
            situation.issue_type.value,
            decision.chosen_action.action_type.value,
            decision.chosen_action.total_score,
            decision.status.value,
        )

        execution = outcome = None
        if decision.status == DecisionStatus.NEEDS_HUMAN_APPROVAL:
            self.action_agent.deliver(decision, "ops.approval_requested")
        else:
            execution = self._execute(decision)
            outcome = self.outcome_agent.pending(decision)
        self._supersede_pending(decision)
        self.store.save(decision, execution, outcome)
        return DecisionCycleResponse(
            trace_id=trace_id,
            ingestion=ingestion,
            situation=situation,
            decision=decision,
            execution=execution,
            outcome=outcome,
            memory_matches=matches,
        )

    def _execute(self, decision: DecisionRecord) -> ActionExecutionResult:
        execution = self.action_agent.execute(decision)
        decision.status = DecisionStatus.EXECUTED if execution.success else DecisionStatus.FAILED
        action = decision.chosen_action
        if execution.success and action.action_type == ActionType.RESTOCK:
            self.inbound.place(decision, float(action.params["quantity"]), float(action.params["lead_time_days"]))
        return execution

    def _supersede_pending(self, decision: DecisionRecord) -> None:
        """Retire older decisions for this SKU that nobody signed off.

        They were sized on older data, and approving two of them would act twice.
        """
        as_of = decision.report.context.get("as_of")
        for row in self.store.pending(decision.product_id):
            old, _, _ = self._load(row["decision_id"])
            old_as_of = old.report.context.get("as_of")
            if as_of and old_as_of and naive(datetime.fromisoformat(as_of)) < naive(datetime.fromisoformat(old_as_of)):
                continue  # an older export was imported; the newer decision stands
            old.status = DecisionStatus.SUPERSEDED
            old.review_note = "Replaced by a newer scan."
            self.store.save(old)

    def run_cycle(
        self, trace_id: str, events: list[BusinessEvent], autonomous_mode: bool = True
    ) -> DecisionCycleResponse:
        skus = {e.product_id for e in events}
        if len(skus) != 1:
            raise ValueError(f"/cycle/run takes one SKU at a time; got {len(skus)}. Use /api/catalog/scan for several.")
        ingestion = self.ingestion_agent.run(events)
        return self._cycle(trace_id, ingestion, ingestion.cleaned_events, autonomous_mode)

    def scan(self, trace_id: str, events: list[BusinessEvent], autonomous_mode: bool = True) -> dict[str, Any]:
        ingestion = self.ingestion_agent.run(events)
        by_sku: dict[str, list[BusinessEvent]] = defaultdict(list)
        for event in ingestion.cleaned_events:
            by_sku[event.product_id].append(event)

        results = []
        for sku in sorted(by_sku):
            sku_ingestion = IngestionResult(cleaned_events=[], anomalies=[], summary={})
            res = self._cycle(f"{trace_id}:{sku}", sku_ingestion, by_sku[sku], autonomous_mode)
            ctx = res.situation.context
            results.append(
                {
                    "product_id": sku,
                    "decision_id": res.decision.decision_id,
                    "issue_type": res.situation.issue_type.value,
                    "risk_score": res.situation.risk_score,
                    "action": res.decision.chosen_action.action_type.value,
                    "params": res.decision.chosen_action.params,
                    "status": res.decision.status.value,
                    "expected_impact": res.decision.chosen_action.expected_impact,
                    "revenue_at_risk": ctx.get("revenue_at_risk", 0.0),
                    "days_of_cover": ctx.get("days_of_cover"),
                    "on_order": ctx.get("on_order", 0.0),
                }
            )
        results.sort(key=lambda r: r["risk_score"], reverse=True)
        return {
            "trace_id": trace_id,
            "skus": len(results),
            "anomalies": ingestion.anomalies,
            "summary": {
                "revenue_at_risk": round(sum(r["revenue_at_risk"] or 0 for r in results), 2),
                "needs_attention": sum(1 for r in results if r["issue_type"] != "normal"),
                "awaiting_approval": sum(1 for r in results if r["status"] == "needs_human_approval"),
                "executed": sum(1 for r in results if r["status"] == "executed" and r["action"] != "hold"),
            },
            "items": results,
        }

    # -- review ----------------------------------------------------------------

    def _load(self, decision_id: str):
        found = self.store.get(decision_id)
        if not found:
            raise DecisionNotFound(decision_id)
        return found

    def approve_decision(self, decision_id: str, reviewer: str, note: str = "") -> dict[str, Any]:
        decision, _, _ = self._load(decision_id)
        if decision.status != DecisionStatus.NEEDS_HUMAN_APPROVAL:
            raise InvalidTransition(f"Decision is already {decision.status.value}.")
        decision.status = DecisionStatus.APPROVED
        decision.reviewer, decision.review_note, decision.reviewed_at = reviewer, note or None, utcnow()
        execution = self._execute(decision)
        outcome = self.outcome_agent.pending(decision)
        self.store.save(decision, execution, outcome)
        return {
            "decision_id": decision_id,
            "status": decision.status.value,
            "execution_success": execution.success,
            "delivery": execution.delivery,
            "error": execution.error,
            "reviewer": reviewer,
        }

    def reject_decision(self, decision_id: str, reviewer: str, note: str = "") -> dict[str, Any]:
        decision, _, _ = self._load(decision_id)
        if decision.status != DecisionStatus.NEEDS_HUMAN_APPROVAL:
            raise InvalidTransition(f"Decision is already {decision.status.value}.")
        decision.status = DecisionStatus.REJECTED
        decision.reviewer, decision.review_note, decision.reviewed_at = reviewer, note or None, utcnow()
        self.store.save(decision)
        return {"decision_id": decision_id, "status": decision.status.value, "reviewer": reviewer}

    def measure_outcome(self, decision_id: str, events: list[BusinessEvent]) -> OutcomeReport:
        decision, execution, _ = self._load(decision_id)
        if decision.status != DecisionStatus.EXECUTED:
            raise InvalidTransition(f"Only executed decisions can be measured; this one is {decision.status.value}.")
        outcome = self.outcome_agent.measure(decision, events)
        self.store.save(decision, execution, outcome)
        return outcome

    def get_decision(self, decision_id: str) -> dict[str, Any]:
        decision, execution, outcome = self._load(decision_id)
        return {
            "decision": decision.model_dump(mode="json"),
            "execution": execution.model_dump(mode="json") if execution else None,
            "outcome": outcome.model_dump(mode="json") if outcome else None,
        }

    # -- purchase orders -------------------------------------------------------

    def close_order(self, decision_id: str, reviewer: str, note: str = "") -> dict[str, Any]:
        """Stop counting an order that was cancelled, or that arrived unnoticed."""
        found = self.store.orders(decision_id=decision_id)
        if not found:
            raise OrderNotFound(decision_id)
        if not self.store.close_order(decision_id, reviewer, note):
            raise InvalidTransition(f"Order is already {found[0]['status']}.")
        return self.store.orders(decision_id=decision_id)[0]

    # -- reporting -------------------------------------------------------------

    def list_pending_approvals(self) -> list[dict[str, Any]]:
        return self.store.pending()

    def get_impact_summary(self) -> dict[str, Any]:
        s = self.store.stats()
        measured = int(s["measured"] or 0)
        skus = self.store.latest_per_sku()
        return {
            "total_decisions": int(s["total"] or 0),
            "executed_count": int(s["executed"] or 0),
            "pending_approval_count": int(s["pending"] or 0),
            "rejected_count": int(s["rejected"] or 0),
            "avg_decision_score": round(float(s["avg_score"] or 0.0), 4),
            "measured_count": measured,
            "positive_outcome_rate": round(int(s["wins"] or 0) / measured, 4) if measured else 0.0,
            "revenue_protected": round(float(s["protected"] or 0.0), 2),
            "skus_tracked": len(skus),
            "skus_at_risk": sum(1 for r in skus if r["issue_type"] == "inventory_risk"),
            "open_revenue_at_risk": round(
                sum(float(r["revenue_at_risk"] or 0) for r in skus if r["decision_status"] != "executed"), 2
            ),
        }

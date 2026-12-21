from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import httpx

from app.core.settings import Settings
from app.schemas.contracts import ActionExecutionResult, ActionType, DecisionRecord, DecisionStatus, utcnow
from app.storage.sqlite_store import DecisionStore


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """Stripe-style signature: HMAC-SHA256 over "<timestamp>.<body>"."""
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={mac}"


def verify(secret: str, header: str, body: bytes, tolerance_s: int = 300) -> bool:
    """Receiver-side check, shipped so integrators can copy it."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts = parts["t"]
        if abs(time.time() - int(ts)) > tolerance_s:
            return False
        return hmac.compare_digest(sign(secret, ts, body), header)
    except (KeyError, ValueError):
        return False


class ActionAgent:
    """Turns an approved decision into an outbound, signed, idempotent instruction.

    With OPS_ACTION_WEBHOOK_URL set, each action is POSTed there (Shopify Flow,
    n8n, Zapier, an ERP adapter...). Without it, actions are recorded in the
    outbox table only, which is what the demo uses. Either way every attempt is
    logged in the deliveries table.
    """

    def __init__(self, settings: Settings, store: DecisionStore, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self.store = store
        self._transport = transport
        self._done: dict[str, ActionExecutionResult] = {}

    def _payload(self, decision: DecisionRecord, event: str) -> dict[str, Any]:
        action = decision.chosen_action
        return {
            "event": event,
            "decision_id": decision.decision_id,
            "product_id": decision.product_id,
            "action": action.action_type.value,
            "params": action.params,
            "expected_impact": action.expected_impact,
            "impact_basis": action.impact_basis,
            "issue": decision.report.issue_type.value,
            "approved_by": decision.reviewer,
            "sent_at": utcnow().isoformat(),
        }

    def _post(self, payload: dict[str, Any], key: str, retries: int = 2) -> tuple[bool, int | None, str | None, int]:
        body = json.dumps(payload, separators=(",", ":")).encode()
        attempt = 0
        last_error: str | None = None
        status: int | None = None
        with httpx.Client(timeout=self.settings.webhook_timeout_s, transport=self._transport) as client:
            while attempt <= retries:
                ts = str(int(time.time()))
                headers = {"Content-Type": "application/json", "Idempotency-Key": key}
                if self.settings.webhook_secret:
                    headers["X-Ops-Signature"] = sign(self.settings.webhook_secret, ts, body)
                try:
                    resp = client.post(self.settings.webhook_url, content=body, headers=headers)
                    status = resp.status_code
                    if resp.status_code < 300:
                        return True, status, None, attempt
                    last_error = f"HTTP {resp.status_code}"
                    if resp.status_code < 500 and resp.status_code != 429:
                        break  # the receiver rejected it; retrying will not help
                except httpx.HTTPError as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                attempt += 1
                if attempt <= retries:
                    time.sleep(0.2 * 2**attempt)
        return False, status, last_error, min(attempt, retries)

    def deliver(self, decision: DecisionRecord, event: str) -> tuple[bool, str, int | None, str | None, int]:
        payload = self._payload(decision, event)
        key = f"{decision.decision_id}:{event}"
        if not self.settings.webhook_url:
            self.store.record_delivery(decision.decision_id, event, "outbox", True, payload)
            return True, "simulated", None, None, 0
        ok, status, error, retries = self._post(payload, key)
        self.store.record_delivery(decision.decision_id, event, "webhook", ok, payload, status, error)
        return ok, "webhook", status, error, retries

    def execute(self, decision: DecisionRecord) -> ActionExecutionResult:
        key = f"{decision.decision_id}:{decision.chosen_action.action_type.value}"
        if key in self._done:
            return self._done[key]

        base = {
            "decision_id": decision.decision_id,
            "trace_id": decision.trace_id,
            "action_type": decision.chosen_action.action_type,
            "idempotency_key": key,
        }
        if decision.status not in {DecisionStatus.APPROVED}:
            return ActionExecutionResult(
                **base, success=False, delivery="skipped", error=f"Not executed: decision is {decision.status.value}."
            )
        if decision.chosen_action.action_type == ActionType.HOLD:
            result = ActionExecutionResult(**base, success=True, delivery="skipped", details={"noop": True})
        else:
            ok, channel, status, error, retries = self.deliver(decision, "ops.action")
            result = ActionExecutionResult(
                **base,
                success=ok,
                delivery=channel,
                retries=retries,
                details={"params": decision.chosen_action.params, "status_code": status},
                error=error,
            )
        self._done[key] = result
        return result

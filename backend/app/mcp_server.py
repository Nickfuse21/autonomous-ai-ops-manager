"""MCP server so assistants and agents can read the catalogue and its decisions.

Run with ``python -m app.mcp_server`` (stdio). Read-only on purpose: approving a
purchase order or a price change stays with a person in the console or the API.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from app import __version__
from app.core.settings import Settings
from app.services.engine import DecisionCycleEngine, DecisionNotFound

server = MCPServer(
    name="ops-manager",
    version=__version__,
    instructions=(
        "Inventory and pricing decisions for an online catalogue. Use catalog_risks first, "
        "then explain_decision for one SKU. Nothing here changes prices or places orders."
    ),
)
_engine: DecisionCycleEngine | None = None


def engine() -> DecisionCycleEngine:
    global _engine
    if _engine is None:
        _engine = DecisionCycleEngine(Settings.from_env())
    return _engine


@server.tool()
def catalog_risks(limit: int = 20) -> list[dict[str, Any]]:
    """SKUs ordered by risk, with days of stock left, the recommended action and its status."""
    keep = (
        "product_id",
        "issue_type",
        "risk_score",
        "days_of_cover",
        "on_order",
        "next_arrival",
        "days_late",
        "lead_time_days",
        "daily_demand",
        "revenue_at_risk",
        "chosen_action",
        "decision_status",
        "decision_id",
    )
    return [{k: row[k] for k in keep} for row in engine().store.latest_per_sku()[: max(1, limit)]]


@server.tool()
def pending_approvals() -> list[dict[str, Any]]:
    """Decisions waiting for a person, highest risk first."""
    return engine().list_pending_approvals()


@server.tool()
def explain_decision(decision_id: str) -> dict[str, Any]:
    """Why a decision was made: observations, every option with its scores and the guardrail checks."""
    try:
        data = engine().get_decision(decision_id)
    except DecisionNotFound:
        return {"error": f"No decision with id {decision_id}."}
    d = data["decision"]
    return {
        "product_id": d["product_id"],
        "status": d["status"],
        "issue": d["report"]["issue_type"],
        "observations": d["report"]["observations"],
        "chosen": d["chosen_action"]["action_type"],
        "options": [
            {
                "action": o["action_type"],
                "params": o["params"],
                "allowed": o["allowed"],
                "score": o["total_score"],
                "expected_impact": o["expected_impact"],
                "impact_basis": o["impact_basis"],
                "checks": [f"{c['result']}: {c['detail']}" for c in o["checks"]],
            }
            for o in d["options"]
        ],
        "outcome": data["outcome"],
    }


@server.tool()
def impact_summary() -> dict[str, Any]:
    """Totals: decisions made, executed, waiting, measured win rate and revenue protected."""
    return engine().get_impact_summary()


if __name__ == "__main__":
    server.run()

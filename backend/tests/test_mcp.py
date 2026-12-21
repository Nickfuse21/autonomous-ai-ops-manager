from __future__ import annotations

import pytest

mcp_server = pytest.importorskip("app.mcp_server")


def test_tools_read_the_same_store(fresh_engine, monkeypatch):
    from app import demo

    fresh_engine.scan("t", demo.history(), autonomous_mode=False)
    monkeypatch.setattr(mcp_server, "_engine", fresh_engine)

    risks = mcp_server.catalog_risks(limit=3)
    assert len(risks) == 3
    assert risks[0]["risk_score"] >= risks[-1]["risk_score"]

    pending = mcp_server.pending_approvals()
    assert pending
    explained = mcp_server.explain_decision(pending[0]["decision_id"])
    assert explained["status"] == "needs_human_approval"
    assert explained["options"][0]["checks"] is not None
    assert "error" in mcp_server.explain_decision("missing")
    assert mcp_server.impact_summary()["pending_approval_count"] == len(pending)

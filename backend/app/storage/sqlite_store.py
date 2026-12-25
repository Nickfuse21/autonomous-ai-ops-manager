"""SQLite persistence for decisions, approvals, outcomes and outbound deliveries.

One file, no server, safe across restarts. Pending approvals live in the same
table as everything else, so a restart no longer loses the approval queue.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from app.schemas.contracts import (
    ActionExecutionResult,
    DecisionRecord,
    DecisionStatus,
    OutcomeReport,
    utcnow,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    decision_id     TEXT PRIMARY KEY,
    trace_id        TEXT NOT NULL,
    product_id      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    status          TEXT NOT NULL,
    issue_type      TEXT NOT NULL,
    action          TEXT NOT NULL,
    score           REAL NOT NULL,
    risk            REAL NOT NULL,
    revenue_at_risk REAL NOT NULL DEFAULT 0,
    expected_impact REAL NOT NULL DEFAULT 0,
    measured        INTEGER NOT NULL DEFAULT 0,
    effectiveness   TEXT,
    outcome_score   REAL,
    record_json     TEXT NOT NULL,
    execution_json  TEXT,
    outcome_json    TEXT
);
CREATE INDEX IF NOT EXISTS ix_decisions_status ON decisions(status);
CREATE INDEX IF NOT EXISTS ix_decisions_product ON decisions(product_id, created_at);
CREATE TABLE IF NOT EXISTS deliveries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id TEXT NOT NULL,
    event       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    channel     TEXT NOT NULL,
    ok          INTEGER NOT NULL,
    status_code INTEGER,
    error       TEXT,
    payload     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS purchase_orders (
    decision_id TEXT PRIMARY KEY,
    product_id  TEXT NOT NULL,
    quantity    REAL NOT NULL,
    received    REAL NOT NULL DEFAULT 0,
    placed_at   TEXT NOT NULL,
    expected_at TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    closed_by   TEXT,
    close_note  TEXT,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_orders_open ON purchase_orders(status, product_id);
CREATE TABLE IF NOT EXISTS stock_seen (
    product_id TEXT PRIMARY KEY,
    as_of      TEXT NOT NULL,
    inventory  REAL NOT NULL
);
"""


class DecisionStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- writes ----------------------------------------------------------------

    def save(
        self,
        record: DecisionRecord,
        execution: ActionExecutionResult | None = None,
        outcome: OutcomeReport | None = None,
    ) -> None:
        now = utcnow().isoformat()
        ctx = record.report.context
        row = {
            "decision_id": record.decision_id,
            "trace_id": record.trace_id,
            "product_id": record.product_id,
            "created_at": record.timestamp.isoformat(),
            "updated_at": now,
            "status": record.status.value,
            "issue_type": record.report.issue_type.value,
            "action": record.chosen_action.action_type.value,
            "score": record.chosen_action.total_score,
            "risk": record.report.risk_score,
            "revenue_at_risk": float(ctx.get("revenue_at_risk") or 0.0),
            "expected_impact": record.chosen_action.expected_impact,
            "measured": int(bool(outcome and outcome.measured)),
            "effectiveness": outcome.effectiveness if outcome else None,
            "outcome_score": outcome.score if outcome and outcome.measured else None,
            "record_json": record.model_dump_json(),
            "execution_json": execution.model_dump_json() if execution else None,
            "outcome_json": outcome.model_dump_json() if outcome else None,
        }
        cols = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        updates = ", ".join(f"{k}=excluded.{k}" for k in row if k not in {"decision_id", "created_at"})
        with self._lock:
            self._conn.execute(
                f"INSERT INTO decisions ({cols}) VALUES ({marks}) ON CONFLICT(decision_id) DO UPDATE SET {updates}",
                row,
            )
            self._conn.commit()

    def record_delivery(
        self,
        decision_id: str,
        event: str,
        channel: str,
        ok: bool,
        payload: dict[str, Any],
        status_code: int | None = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO deliveries (decision_id, event, created_at, channel, ok, status_code, error, payload) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (decision_id, event, utcnow().isoformat(), channel, int(ok), status_code, error, json.dumps(payload)),
            )
            self._conn.commit()

    def _execute(self, sql: str, args: tuple) -> int:
        with self._lock:
            changed = self._conn.execute(sql, args).rowcount
            self._conn.commit()
        return changed

    def add_order(
        self, decision_id: str, product_id: str, quantity: float, placed_at: datetime, expected_at: datetime
    ) -> None:
        self._execute(
            "INSERT OR IGNORE INTO purchase_orders "
            "(decision_id, product_id, quantity, placed_at, expected_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                decision_id,
                product_id,
                quantity,
                placed_at.isoformat(),
                expected_at.isoformat(),
                utcnow().isoformat(),
            ),
        )

    def update_order(self, decision_id: str, received: float, status: str) -> None:
        self._execute(
            "UPDATE purchase_orders SET received = ?, status = ?, updated_at = ? "
            "WHERE decision_id = ? AND status = 'open'",
            (received, status, utcnow().isoformat(), decision_id),
        )

    def close_order(self, decision_id: str, closed_by: str, note: str) -> bool:
        """False when the order is not open any more."""
        return bool(
            self._execute(
                "UPDATE purchase_orders SET status = 'closed', closed_by = ?, close_note = ?, updated_at = ? "
                "WHERE decision_id = ? AND status = 'open'",
                (closed_by, note or None, utcnow().isoformat(), decision_id),
            )
        )

    def set_stock_seen(self, product_id: str, as_of: datetime, inventory: float) -> None:
        self._execute(
            "INSERT INTO stock_seen (product_id, as_of, inventory) VALUES (?, ?, ?) "
            "ON CONFLICT(product_id) DO UPDATE SET as_of = excluded.as_of, inventory = excluded.inventory",
            (product_id, as_of.isoformat(), inventory),
        )

    # -- reads -----------------------------------------------------------------

    def _query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, args).fetchall())

    def get(self, decision_id: str) -> tuple[DecisionRecord, ActionExecutionResult | None, OutcomeReport | None] | None:
        rows = self._query("SELECT * FROM decisions WHERE decision_id = ?", (decision_id,))
        if not rows:
            return None
        row = rows[0]
        record = DecisionRecord.model_validate_json(row["record_json"])
        execution = ActionExecutionResult.model_validate_json(row["execution_json"]) if row["execution_json"] else None
        outcome = OutcomeReport.model_validate_json(row["outcome_json"]) if row["outcome_json"] else None
        return record, execution, outcome

    @staticmethod
    def _summary(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "decision_id": row["decision_id"],
            "trace_id": row["trace_id"],
            "product_id": row["product_id"],
            "timestamp": row["created_at"],
            "updated_at": row["updated_at"],
            "decision_status": row["status"],
            "issue_type": row["issue_type"],
            "chosen_action": row["action"],
            "decision_score": row["score"],
            "risk_score": row["risk"],
            "revenue_at_risk": row["revenue_at_risk"],
            "expected_impact": row["expected_impact"],
            "outcome_measured": bool(row["measured"]),
            "outcome_effectiveness": row["effectiveness"],
            "outcome_score": row["outcome_score"],
        }

    def summaries(
        self, limit: int = 0, status: str | None = None, product_id: str | None = None
    ) -> tuple[list[dict[str, Any]], int]:
        where, args = [], []
        if status:
            where.append("status = ?")
            args.append(status)
        if product_id:
            where.append("product_id = ?")
            args.append(product_id)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        total = self._query("SELECT COUNT(*) AS n FROM decisions")[0]["n"]
        sql = f"SELECT * FROM decisions {clause} ORDER BY created_at DESC, rowid DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [self._summary(r) for r in self._query(sql, tuple(args))], total

    def orders(
        self, status: str | None = None, product_id: str | None = None, decision_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Purchase orders sent from here, oldest first."""
        filters = {"status": status, "product_id": product_id, "decision_id": decision_id}
        used = {k: v for k, v in filters.items() if v is not None}
        clause = f"WHERE {' AND '.join(f'{k} = ?' for k in used)}" if used else ""
        rows = self._query(f"SELECT * FROM purchase_orders {clause} ORDER BY placed_at, rowid", tuple(used.values()))
        return [dict(r) for r in rows]

    def stock_seen(self, product_id: str) -> tuple[datetime, float] | None:
        """Date and stock level of the newest row read for a SKU."""
        rows = self._query("SELECT as_of, inventory FROM stock_seen WHERE product_id = ?", (product_id,))
        return (datetime.fromisoformat(rows[0]["as_of"]), rows[0]["inventory"]) if rows else None

    def pending(self, product_id: str | None = None) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM decisions WHERE status = ? AND product_id = COALESCE(?, product_id) "
            "ORDER BY risk DESC, created_at ASC",
            (DecisionStatus.NEEDS_HUMAN_APPROVAL.value, product_id),
        )
        return [self._summary(r) for r in rows]

    def latest_per_sku(self) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT d.* FROM decisions d JOIN ("
            "  SELECT product_id, MAX(rowid) AS rid FROM decisions GROUP BY product_id"
            ") last ON d.rowid = last.rid ORDER BY d.risk DESC, d.product_id"
        )
        items = []
        for row in rows:
            summary = self._summary(row)
            record = DecisionRecord.model_validate_json(row["record_json"])
            ctx = record.report.context
            summary.update(
                days_of_cover=ctx.get("days_of_cover"),
                lead_time_days=ctx.get("lead_time_days"),
                daily_demand=ctx.get("daily_demand"),
                inventory=ctx.get("inventory"),
                on_order=ctx.get("on_order", 0.0),
                next_arrival=ctx.get("next_arrival"),
                days_late=ctx.get("days_late", 0),
                price=ctx.get("price"),
                history=record.report.forecast.history[-14:],
                params=record.chosen_action.params,
            )
            items.append(summary)
        return items

    def priors(self, issue_type: str) -> dict[str, tuple[float, int]]:
        rows = self._query(
            "SELECT action, AVG(outcome_score) AS mean, COUNT(*) AS n FROM decisions "
            "WHERE measured = 1 AND issue_type = ? GROUP BY action",
            (issue_type,),
        )
        return {r["action"]: (float(r["mean"] or 0.0), int(r["n"])) for r in rows}

    def similar(self, issue_type: str, limit: int = 3) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM decisions WHERE measured = 1 AND issue_type = ? ORDER BY updated_at DESC LIMIT ?",
            (issue_type, limit),
        )
        return [self._summary(r) for r in rows]

    def deliveries(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._query("SELECT * FROM deliveries ORDER BY id DESC LIMIT ?", (limit,))
        return [
            {
                "id": r["id"],
                "decision_id": r["decision_id"],
                "event": r["event"],
                "created_at": r["created_at"],
                "channel": r["channel"],
                "ok": bool(r["ok"]),
                "status_code": r["status_code"],
                "error": r["error"],
                "payload": json.loads(r["payload"]),
            }
            for r in rows
        ]

    def stats(self) -> dict[str, Any]:
        row = self._query(
            "SELECT COUNT(*) AS total,"
            " SUM(status = 'executed') AS executed,"
            " SUM(status = 'needs_human_approval') AS pending,"
            " SUM(status = 'rejected') AS rejected,"
            " AVG(score) AS avg_score,"
            " SUM(measured) AS measured,"
            " SUM(measured = 1 AND effectiveness = 'positive') AS wins,"
            " SUM(CASE WHEN status = 'executed' AND action = 'restock' THEN revenue_at_risk ELSE 0 END) AS protected"
            " FROM decisions"
        )[0]
        return {k: row[k] for k in row.keys()}

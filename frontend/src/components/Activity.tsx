import { useState } from "react";
import type { Delivery, PurchaseOrder, Summary } from "../types";
import { ACTION, STATUS, fmtDay, fmtMoney, timeAgo } from "../format";
import { Pill } from "./Pill";

export function DecisionLog({ items, onSelect }: { items: Summary[]; onSelect: (id: string) => void }) {
  if (!items.length) return <p className="empty-line">No decisions yet.</p>;
  return (
    <table className="table">
      <thead>
        <tr>
          <th>When</th>
          <th>SKU</th>
          <th>Action</th>
          <th>Status</th>
          <th className="r">Outcome</th>
        </tr>
      </thead>
      <tbody>
        {items.map((d) => {
          const s = STATUS[d.decision_status] ?? { label: d.decision_status, tone: "grey" };
          return (
            <tr key={d.decision_id} onClick={() => onSelect(d.decision_id)}>
              <td className="muted">{timeAgo(d.timestamp)}</td>
              <td className="sku">{d.product_id}</td>
              <td>{ACTION[d.chosen_action] ?? d.chosen_action}</td>
              <td>
                <Pill tone={s.tone}>{s.label}</Pill>
              </td>
              <td className="r num">
                {d.outcome_measured && d.outcome_score != null ? (
                  <span className={d.outcome_score > 0.03 ? "pos" : d.outcome_score < -0.03 ? "neg" : "muted"}>
                    {d.outcome_score > 0.03 ? "Worked" : d.outcome_score < -0.03 ? "Did not work" : "No clear effect"}
                  </span>
                ) : (
                  <span className="muted">{d.decision_status === "executed" ? "measuring" : "—"}</span>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

const ORDER_STATUS: Record<PurchaseOrder["status"], { label: string; tone: string }> = {
  open: { label: "On its way", tone: "blue" },
  received: { label: "Received", tone: "green" },
  closed: { label: "Closed", tone: "grey" },
};

type OrdersProps = {
  items: PurchaseOrder[];
  reviewer: string;
  onReviewer: (name: string) => void;
  onClose: (id: string, note: string) => Promise<void>;
};

export function Orders({ items, reviewer, onReviewer, onClose }: OrdersProps) {
  const [closing, setClosing] = useState<string | null>(null);
  const [note, setNote] = useState("");
  if (!items.length) return <p className="empty-line">No purchase orders sent yet.</p>;
  // Open orders first, soonest delivery on top; then the most recent finished ones.
  const open = items.filter((o) => o.status === "open").sort((a, b) => a.expected_at.localeCompare(b.expected_at));
  const done = items.filter((o) => o.status !== "open").reverse().slice(0, 20);
  const confirm = async (id: string) => {
    await onClose(id, note);
    setClosing(null);
    setNote("");
  };
  return (
    <>
      <p className="caption">
        Open orders count as stock on the way, so they are not placed twice. Arrivals are picked up from the next import.
        Close an order only if it was cancelled or will not come.
      </p>
      <table className="table orders">
        <thead>
          <tr>
            <th>SKU</th>
            <th className="r">Units</th>
            <th className="r">Arrived</th>
            <th>Expected</th>
            <th>Status</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {[...open, ...done].map((o) => {
            const s = ORDER_STATUS[o.status];
            return (
              <tr key={o.decision_id}>
                <td className="sku">{o.product_id}</td>
                <td className="r num">{fmtMoney(o.quantity)}</td>
                <td className="r num">{o.received ? fmtMoney(o.received) : "—"}</td>
                <td>{fmtDay(o.expected_at)}</td>
                <td>
                  <Pill tone={s.tone}>{s.label}</Pill>
                  {o.closed_by && (
                    <span className="sub">
                      by {o.closed_by}
                      {o.close_note ? `: ${o.close_note}` : ""}
                    </span>
                  )}
                </td>
                <td className="r">
                  {o.status === "open" && closing !== o.decision_id && (
                    <button className="btn small" onClick={() => setClosing(o.decision_id)}>
                      Close order
                    </button>
                  )}
                  {closing === o.decision_id && (
                    <form
                      className="close-order"
                      onSubmit={(e) => {
                        e.preventDefault();
                        confirm(o.decision_id);
                      }}
                    >
                      <input aria-label="Your name" placeholder="Your name" value={reviewer} onChange={(e) => onReviewer(e.target.value)} />
                      <input aria-label="Reason" placeholder="Reason" value={note} onChange={(e) => setNote(e.target.value)} />
                      <button className="btn small primary" disabled={!reviewer.trim()}>
                        Close
                      </button>
                      <button type="button" className="btn small ghost" onClick={() => setClosing(null)}>
                        Keep
                      </button>
                    </form>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}

export function Deliveries({ items, webhook }: { items: Delivery[]; webhook: boolean }) {
  return (
    <>
      <p className="caption">
        {webhook
          ? "Actions are POSTed to your webhook, signed with HMAC-SHA256 (X-Ops-Signature) and an Idempotency-Key."
          : "No webhook set, so actions go to the outbox. Set OPS_ACTION_WEBHOOK_URL to send them to Shopify Flow, n8n or your ERP."}
      </p>
      {items.length === 0 ? (
        <p className="empty-line">Nothing sent yet.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>When</th>
              <th>Event</th>
              <th>SKU</th>
              <th>Channel</th>
              <th className="r">Result</th>
            </tr>
          </thead>
          <tbody>
            {items.map((d) => (
              <tr key={d.id}>
                <td className="muted">{timeAgo(d.created_at)}</td>
                <td>
                  <code>{d.event}</code>
                </td>
                <td className="sku">{String(d.payload.product_id ?? "")}</td>
                <td>{d.channel}</td>
                <td className="r">{d.ok ? <span className="pos">{d.status_code ?? "queued"}</span> : <span className="neg">{d.error}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

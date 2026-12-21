import type { Delivery, Summary } from "../types";
import { ACTION, STATUS, timeAgo } from "../format";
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

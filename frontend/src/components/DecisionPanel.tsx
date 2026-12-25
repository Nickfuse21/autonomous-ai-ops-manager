import { useState } from "react";
import type { DecisionDetail } from "../types";
import { ACTION, ISSUE, STATUS, describeAction, fmtDays, fmtMoney, fmtPct, fmtSigned } from "../format";
import { ForecastChart, ScoreBar } from "./Charts";
import { Pill } from "./Pill";

type Props = {
  detail: DecisionDetail;
  reviewer: string;
  onReviewer: (name: string) => void;
  onReview: (verdict: "approve" | "reject", note: string) => Promise<void>;
};

export function DecisionPanel({ detail, reviewer, onReviewer, onReview }: Props) {
  const { decision, outcome, execution } = detail;
  const report = decision.report;
  const ctx = report.context;
  const issue = ISSUE[report.issue_type] ?? ISSUE.normal;
  const status = STATUS[decision.status] ?? { label: decision.status, tone: "grey" };
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = decision.status === "needs_human_approval";
  const chosen = decision.chosen_action;

  const submit = async (verdict: "approve" | "reject") => {
    setBusy(true);
    try {
      await onReview(verdict, note);
      setNote("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className="panel" key={decision.decision_id}>
      <header className="panel-head">
        <div>
          <p className="eyebrow">{issue.label}</p>
          <h2>{decision.product_id}</h2>
        </div>
        <Pill tone={status.tone}>{status.label}</Pill>
      </header>

      <dl className="facts">
        <div>
          <dt>On hand</dt>
          <dd className="num">{fmtMoney(Number(ctx.inventory))}</dd>
        </div>
        <div>
          <dt>On order</dt>
          <dd className="num">{fmtMoney(Number(ctx.on_order ?? 0))}</dd>
        </div>
        <div>
          <dt>Cover</dt>
          <dd className="num">{fmtDays(Number(ctx.days_of_cover))}</dd>
        </div>
        <div>
          <dt>Lead time</dt>
          <dd className="num">{Number(ctx.lead_time_days)} d</dd>
        </div>
        <div>
          <dt>Reorder point</dt>
          <dd className="num">{fmtMoney(Number(ctx.reorder_point))}</dd>
        </div>
      </dl>

      <section>
        <h3>Units per day</h3>
        <ForecastChart {...report.forecast} />
        <p className="caption">
          Line: actual. Dashed: forecast with an 80% range ({report.forecast.version}). Signal confidence{" "}
          {fmtPct(report.confidence)}.
        </p>
      </section>

      <section>
        <h3>What changed</h3>
        <ul className="observations">
          {report.observations.map((o) => (
            <li key={o}>{o}</li>
          ))}
        </ul>
      </section>

      <section>
        <h3>Recommendation</h3>
        <div className="reco">
          <strong>{describeAction(chosen.action_type, chosen.params)}</strong>
          <p>{chosen.rationale}</p>
          {Array.isArray(chosen.params.checklist) && (
            <ol className="checklist">
              {(chosen.params.checklist as string[]).map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ol>
          )}
          {chosen.expected_impact !== 0 && (
            <p className="impact">
              <span className="num">{fmtSigned(chosen.expected_impact)}</span> {chosen.impact_basis}
            </p>
          )}
        </div>

        {pending && (
          <div className="review">
            <label>
              Your name
              <input value={reviewer} onChange={(e) => onReviewer(e.target.value)} placeholder="Name for the audit trail" />
            </label>
            <label>
              Note
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Optional" />
            </label>
            <div className="review-actions">
              <button className="btn primary" disabled={!reviewer.trim() || busy} onClick={() => submit("approve")}>
                Approve and send
              </button>
              <button className="btn" disabled={!reviewer.trim() || busy} onClick={() => submit("reject")}>
                Reject
              </button>
            </div>
          </div>
        )}
        {decision.reviewer && (
          <p className="caption">
            {decision.status === "rejected" ? "Rejected" : "Approved"} by {decision.reviewer}
            {decision.review_note ? `: "${decision.review_note}"` : ""}
          </p>
        )}
        {decision.status === "superseded" && <p className="caption">Never signed off. A newer scan replaced it.</p>}
        {execution && execution.delivery !== "skipped" && (
          <p className="caption">
            {execution.success
              ? `Sent via ${execution.delivery === "webhook" ? "webhook" : "outbox"}.`
              : `Delivery failed: ${execution.error}`}
          </p>
        )}
      </section>

      <section>
        <h3>Options considered</h3>
        <table className="table options">
          <tbody>
            {decision.options.map((o) => {
              const verdict = !o.allowed
                ? o.checks.find((c) => c.result === "block")?.detail
                : o.needs_approval
                  ? o.checks.find((c) => c.result === "approval")?.detail
                  : null;
              const isChosen = o.action_type === chosen.action_type;
              return (
                <tr key={o.action_type} className={isChosen ? "chosen" : ""}>
                  <td>
                    <span className="action">{ACTION[o.action_type]}</span>
                    {verdict && <span className={`sub ${o.allowed ? "warn" : "block"}`}>{verdict}</span>}
                  </td>
                  <td className="r num">{o.expected_impact ? fmtSigned(o.expected_impact) : "—"}</td>
                  <td className="w-score">
                    <ScoreBar
                      rule={o.rule_score}
                      impact={o.impact_score}
                      fit={o.fit_score}
                      history={o.history_score}
                      total={o.total_score}
                      muted={!o.allowed}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="legend">
          <i className="seg-rule" /> Guardrails <i className="seg-impact" /> Expected impact <i className="seg-fit" /> Fit{" "}
          <i className="seg-history" /> Past outcomes
        </p>
      </section>

      {outcome && (
        <section>
          <h3>Outcome</h3>
          {outcome.measured ? (
            <div className={`outcome tone-${outcome.effectiveness === "positive" ? "green" : outcome.effectiveness === "negative" ? "red" : "grey"}`}>
              <strong>
                {outcome.effectiveness === "positive" ? "Worked" : outcome.effectiveness === "negative" ? "Did not work" : "No clear effect"}
              </strong>
              {outcome.notes.map((n) => (
                <p key={n}>{n}</p>
              ))}
            </div>
          ) : (
            <p className="caption">
              Waiting for data. Post the next days of sales to <code>/api/decisions/{decision.decision_id.slice(0, 8)}…/outcome</code>{" "}
              and it is measured against the forecast above.
            </p>
          )}
        </section>
      )}
    </aside>
  );
}

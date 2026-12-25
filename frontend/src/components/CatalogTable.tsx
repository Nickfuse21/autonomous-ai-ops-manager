import type { CatalogRow } from "../types";
import { ACTION, ISSUE, STATUS, describeAction, describeInbound, fmtMoney } from "../format";
import { CoverBar, Sparkline } from "./Charts";
import { Dot, Pill } from "./Pill";

type Props = {
  rows: CatalogRow[];
  selected: string | null;
  onSelect: (decisionId: string) => void;
};

export function CatalogTable({ rows, selected, onSelect }: Props) {
  return (
    <table className="table catalog">
      <thead>
        <tr>
          <th>SKU</th>
          <th>Situation</th>
          <th>Stock cover</th>
          <th className="r">Units / day</th>
          <th>Recommendation</th>
          <th className="r">At risk</th>
          <th>Status</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => {
          const issue = ISSUE[row.issue_type] ?? ISSUE.normal;
          const status = STATUS[row.decision_status] ?? { label: row.decision_status, tone: "grey" };
          return (
            <tr
              key={row.decision_id}
              className={selected === row.decision_id ? "selected" : ""}
              style={{ animationDelay: `${i * 30}ms` }}
              onClick={() => onSelect(row.decision_id)}
              tabIndex={0}
              onKeyDown={(e) => e.key === "Enter" && onSelect(row.decision_id)}
            >
              <td className="sku">{row.product_id}</td>
              <td className="nowrap">
                <Dot tone={issue.tone} /> {issue.label}
              </td>
              <td>
                <CoverBar cover={row.days_of_cover ?? 0} lead={row.lead_time_days ?? 7} />
                {!!row.on_order && (
                  <span className={`sub ${row.days_late && !row.next_arrival ? "warn" : ""}`}>
                    {describeInbound(row.on_order, row.next_arrival, row.days_late ?? 0)}
                  </span>
                )}
              </td>
              <td className="r">
                <div className="units">
                  <Sparkline values={row.history ?? []} />
                  <span className="num">{(row.daily_demand ?? 0).toFixed(1)}</span>
                </div>
              </td>
              <td>
                <span className="action">{ACTION[row.chosen_action] ?? row.chosen_action}</span>
                {row.chosen_action !== "hold" && (
                  <span className="sub">{describeAction(row.chosen_action, row.params)}</span>
                )}
              </td>
              <td className="r num">{row.revenue_at_risk ? fmtMoney(row.revenue_at_risk) : "—"}</td>
              <td>
                <Pill tone={status.tone}>{status.label}</Pill>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

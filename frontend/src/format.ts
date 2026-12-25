const money = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });

export const fmtMoney = (v: number | null | undefined) => (v == null ? "—" : money.format(Math.round(v)));
export const fmtSigned = (v: number) => (v > 0 ? "+" : v < 0 ? "−" : "") + money.format(Math.abs(Math.round(v)));
export const fmtPct = (v: number, digits = 0) => `${(v * 100).toFixed(digits)}%`;
export const fmtDays = (v: number | null | undefined) => (v == null ? "—" : v >= 999 ? "No sales" : `${v.toFixed(1)} d`);

export const ISSUE: Record<string, { label: string; tone: string }> = {
  inventory_risk: { label: "Stock-out risk", tone: "red" },
  conversion_drop: { label: "Conversion drop", tone: "amber" },
  sales_drop: { label: "Demand drop", tone: "amber" },
  overstock: { label: "Overstock", tone: "blue" },
  traffic_spike: { label: "Traffic surge", tone: "blue" },
  normal: { label: "Healthy", tone: "green" },
};

export const ACTION: Record<string, string> = {
  restock: "Restock",
  reduce_price: "Cut price",
  run_discount_campaign: "Retarget campaign",
  send_alert: "Alert team",
  hold: "No change",
};

export const STATUS: Record<string, { label: string; tone: string }> = {
  executed: { label: "Done", tone: "green" },
  needs_human_approval: { label: "Needs sign-off", tone: "amber" },
  approved: { label: "Approved", tone: "green" },
  rejected: { label: "Rejected", tone: "grey" },
  failed: { label: "Delivery failed", tone: "red" },
  rejected_by_policy: { label: "Blocked", tone: "grey" },
  superseded: { label: "Replaced", tone: "grey" },
};

export function describeAction(action: string, params: Record<string, unknown> = {}): string {
  switch (action) {
    case "restock":
      return `Order ${money.format(Number(params.quantity ?? 0))} units`;
    case "reduce_price":
      return `Cut price ${fmtPct(Number(params.discount_pct ?? 0))}${params.reason === "clearance" ? " to clear" : ""}`;
    case "run_discount_campaign":
      return `Campaign, budget ${money.format(Number(params.budget ?? 0))}`;
    case "send_alert":
      return `Alert ${String(params.audience ?? "team")}`;
    default:
      return "No change";
  }
}

/** Dates in the trading data carry no time zone, so they are shown as written. */
export const fmtDay = (iso: string) =>
  new Date(`${iso.slice(0, 10)}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

export function describeInbound(units: number, nextArrival: string | null, daysLate: number): string {
  const when = nextArrival ? `due ${fmtDay(nextArrival)}` : daysLate > 0 ? `${daysLate} d late` : "no date";
  return `${money.format(units)} on order, ${when}`;
}

export function timeAgo(iso: string): string {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

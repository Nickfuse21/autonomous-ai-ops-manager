export type Check = { rule: string; result: "pass" | "block" | "approval"; detail: string };

export type Option = {
  action_type: string;
  params: Record<string, unknown>;
  expected_impact: number;
  impact_basis: string;
  rule_score: number;
  impact_score: number;
  fit_score: number;
  history_score: number;
  total_score: number;
  allowed: boolean;
  needs_approval: boolean;
  checks: Check[];
  rationale: string;
};

export type Report = {
  product_id: string;
  issue_type: string;
  issues: string[];
  confidence: number;
  observations: string[];
  risk_score: number;
  context: Record<string, number | string | boolean | null>;
  forecast: { history: number[]; points: number[]; lower: number[]; upper: number[]; daily_mean: number; version: string };
};

export type Decision = {
  decision_id: string;
  trace_id: string;
  product_id: string;
  timestamp: string;
  report: Report;
  options: Option[];
  chosen_action: Option;
  status: string;
  policy_checks: Check[];
  reviewer: string | null;
  review_note: string | null;
  reviewed_at: string | null;
};

export type Outcome = {
  measured: boolean;
  effectiveness: string;
  score: number;
  pre_kpis: Record<string, number>;
  post_kpis: Record<string, number>;
  notes: string[];
};

export type Execution = { success: boolean; delivery: string; error: string | null; retries: number };

export type DecisionDetail = { decision: Decision; execution: Execution | null; outcome: Outcome | null };

export type Summary = {
  decision_id: string;
  product_id: string;
  timestamp: string;
  decision_status: string;
  issue_type: string;
  chosen_action: string;
  decision_score: number;
  risk_score: number;
  revenue_at_risk: number;
  expected_impact: number;
  outcome_measured: boolean;
  outcome_effectiveness: string | null;
  outcome_score: number | null;
};

export type CatalogRow = Summary & {
  days_of_cover: number;
  lead_time_days: number;
  daily_demand: number;
  inventory: number;
  on_order: number | null;
  next_arrival: string | null;
  days_late: number | null;
  price: number;
  history: number[];
  params: Record<string, unknown>;
};

export type PurchaseOrder = {
  decision_id: string;
  product_id: string;
  quantity: number;
  received: number;
  placed_at: string;
  expected_at: string;
  status: "open" | "received" | "closed";
  closed_by: string | null;
  close_note: string | null;
};

export type Impact = {
  total_decisions: number;
  executed_count: number;
  pending_approval_count: number;
  rejected_count: number;
  measured_count: number;
  positive_outcome_rate: number;
  revenue_protected: number;
  skus_tracked: number;
  skus_at_risk: number;
  open_revenue_at_risk: number;
};

export type Dashboard = {
  impact: Impact;
  catalog: CatalogRow[];
  pending_approvals: { count: number; items: Summary[] };
  decisions: { items: Summary[]; total_count: number; count: number };
  server_time: string;
};

export type Delivery = {
  id: number;
  decision_id: string;
  event: string;
  created_at: string;
  channel: string;
  ok: boolean;
  status_code: number | null;
  error: string | null;
  payload: Record<string, unknown>;
};

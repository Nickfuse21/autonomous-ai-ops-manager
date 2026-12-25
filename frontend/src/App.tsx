import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "./api";
import { Deliveries, DecisionLog, Orders } from "./components/Activity";
import { CatalogTable } from "./components/CatalogTable";
import { DecisionPanel } from "./components/DecisionPanel";
import { Dot } from "./components/Pill";
import { ACTION, ISSUE, fmtMoney, fmtPct } from "./format";
import type { Dashboard, DecisionDetail, Delivery, PurchaseOrder } from "./types";

type Tab = "catalog" | "approvals" | "activity";
type Health = Awaited<ReturnType<typeof api.health>>;

export default function App() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [orders, setOrders] = useState<PurchaseOrder[]>([]);
  const [tab, setTab] = useState<Tab>("catalog");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<DecisionDetail | null>(null);
  const [reviewMode, setReviewMode] = useState(false);
  const [reviewer, setReviewer] = useState(() => localStorage.getItem("ops.reviewer") ?? "");
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string; details?: string[] } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    try {
      const [dash, h, d, o] = await Promise.all([api.dashboard(), api.health(), api.deliveries(), api.orders()]);
      setData(dash);
      setHealth(h);
      setDeliveries(d.items);
      setOrders(o.items);
      setOffline(false);
      setSelected((cur) => cur ?? dash.catalog[0]?.decision_id ?? null);
    } catch {
      setOffline(true);
    }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 30000);
    return () => clearInterval(t);
  }, [refresh]);

  useEffect(() => {
    if (!selected) return setDetail(null);
    let live = true;
    api.decision(selected).then((d) => live && setDetail(d)).catch(() => live && setDetail(null));
    return () => {
      live = false;
    };
  }, [selected, data]);

  useEffect(() => localStorage.setItem("ops.reviewer", reviewer), [reviewer]);

  const run = async (label: string, fn: () => Promise<string>) => {
    setBusy(label);
    setNotice(null);
    try {
      const text = await fn();
      setNotice({ tone: "ok", text });
      setSelected(null);
      await refresh();
    } catch (err) {
      const e = err as ApiError;
      if (e.status === 401) {
        const key = window.prompt("This server needs an API key for changes. Paste it here:");
        if (key) api.setKey(key);
      }
      setNotice({ tone: "error", text: e.message, details: e.details });
    } finally {
      setBusy(null);
    }
  };

  const seed = () => run("seed", async () => `Scanned ${(await api.seed()).skus} sample SKUs.`);
  const onFile = (file: File | undefined) => {
    if (!file) return;
    run("import", async () => `Scanned ${(await api.importCsv(file, !reviewMode)).skus} SKUs from ${file.name}.`);
    if (fileRef.current) fileRef.current.value = "";
  };
  const review = async (verdict: "approve" | "reject", note: string) => {
    if (!detail) return;
    const id = detail.decision.decision_id;
    await run("review", async () => {
      const res = await api.review(id, verdict, reviewer.trim(), note);
      return verdict === "approve" ? `Approved. ${res.status === "executed" ? "Sent." : res.error ?? ""}` : "Rejected.";
    });
    setSelected(id);
  };

  const closeOrder = (id: string, note: string) =>
    run("close", async () => {
      const order = await api.closeOrder(id, reviewer.trim(), note);
      return `Order for ${order.product_id} closed. The next scan can order it again.`;
    });

  const impact = data?.impact;
  const pending = data?.pending_approvals.items ?? [];
  const empty = data && data.catalog.length === 0;

  return (
    <div className="shell">
      <header className="top">
        <div className="brand">
          <svg className="mark" viewBox="0 0 18 18" aria-hidden>
            <rect x="1" y="10" width="4" height="7" />
            <rect x="7" y="6" width="4" height="11" />
            <rect x="13" y="2" width="4" height="15" className="hi" />
          </svg>
          <span>Ops Manager</span>
          <span className={`health ${offline ? "down" : "up"}`}>
            {offline ? "API unreachable" : health ? `v${health.version}` : "…"}
          </span>
        </div>
        <div className="top-actions">
          <label className="switch" title="When on, every action waits for a person">
            <input type="checkbox" checked={reviewMode} onChange={(e) => setReviewMode(e.target.checked)} />
            <span>Review everything</span>
          </label>
          <a className="btn ghost" href={api.templateUrl}>
            CSV template
          </a>
          <button className="btn" onClick={() => fileRef.current?.click()} disabled={!!busy}>
            {busy === "import" ? "Importing…" : "Import CSV"}
          </button>
          <button className="btn primary" onClick={seed} disabled={!!busy}>
            {busy === "seed" ? "Scanning…" : "Load sample store"}
          </button>
          <input ref={fileRef} type="file" accept=".csv,text/csv" hidden onChange={(e) => onFile(e.target.files?.[0])} />
        </div>
      </header>

      {notice && (
        <div className={`notice ${notice.tone}`} role="status">
          <span>{notice.text}</span>
          {notice.details?.slice(0, 5).map((d) => (
            <span key={d} className="detail">
              {d}
            </span>
          ))}
          <button onClick={() => setNotice(null)} aria-label="Dismiss">
            ×
          </button>
        </div>
      )}

      <section className="kpis">
        <Kpi label="Sales at risk" value={fmtMoney(impact?.open_revenue_at_risk)} sub="before stock can be replenished"
          tone={impact?.open_revenue_at_risk ? "red" : undefined}
        />
        <Kpi
          label="Below reorder point"
          value={impact ? `${impact.skus_at_risk}` : "—"}
          sub={impact ? `of ${impact.skus_tracked} SKUs tracked` : ""}
        />
        <Kpi label="Waiting for sign-off" value={impact ? `${impact.pending_approval_count}` : "—"} sub="purchase orders and price moves" />
        <Kpi
          label="Actions that worked"
          value={impact?.measured_count ? fmtPct(impact.positive_outcome_rate) : "—"}
          sub={impact ? `of ${impact.measured_count} measured against forecast` : ""}
        />
      </section>

      {empty ? (
        <section className="empty">
          <h1>See which products will run out, stall or sit on the shelf.</h1>
          <p>
            Import a daily export with date, SKU, units sold, stock on hand and price. Each SKU gets a demand forecast, a
            reorder point and one recommended action, checked against your margin and spend limits.
          </p>
          <div className="empty-actions">
            <button className="btn primary" onClick={seed} disabled={!!busy}>
              Load sample store
            </button>
            <button className="btn" onClick={() => fileRef.current?.click()} disabled={!!busy}>
              Import CSV
            </button>
          </div>
        </section>
      ) : (
        <main className="work">
          <div className="main-col">
            <nav className="tabs" role="tablist">
              <TabButton id="catalog" tab={tab} setTab={setTab}>
                Catalogue <span className="count">{data?.catalog.length ?? 0}</span>
              </TabButton>
              <TabButton id="approvals" tab={tab} setTab={setTab}>
                Sign-off <span className={`count ${pending.length ? "hot" : ""}`}>{pending.length}</span>
              </TabButton>
              <TabButton id="activity" tab={tab} setTab={setTab}>
                Activity
              </TabButton>
            </nav>

            {tab === "catalog" && data && <CatalogTable rows={data.catalog} selected={selected} onSelect={setSelected} />}

            {tab === "approvals" &&
              (pending.length === 0 ? (
                <p className="empty-line">Nothing is waiting. Turn on "Review everything" before importing to check each action first.</p>
              ) : (
                <ul className="queue">
                  {pending.map((p) => {
                    const issue = ISSUE[p.issue_type] ?? ISSUE.normal;
                    return (
                      <li key={p.decision_id} className={selected === p.decision_id ? "selected" : ""}>
                        <button onClick={() => setSelected(p.decision_id)}>
                          <span className="sku">{p.product_id}</span>
                          <span>
                            <Dot tone={issue.tone} /> {issue.label}
                          </span>
                          <span className="action">{ACTION[p.chosen_action]}</span>
                          <span className="num r">{p.revenue_at_risk ? `${fmtMoney(p.revenue_at_risk)} at risk` : ""}</span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              ))}

            {tab === "activity" && data && (
              <div className="activity">
                <h3>Purchase orders</h3>
                <Orders items={orders} reviewer={reviewer} onReviewer={setReviewer} onClose={closeOrder} />
                <h3>Decisions</h3>
                <DecisionLog items={data.decisions.items} onSelect={setSelected} />
                <h3>Sent actions</h3>
                <Deliveries items={deliveries} webhook={!!health?.webhook_configured} />
              </div>
            )}
          </div>

          <div className="side-col">
            {detail ? (
              <DecisionPanel detail={detail} reviewer={reviewer} onReviewer={setReviewer} onReview={review} />
            ) : (
              <aside className="panel placeholder">Select a SKU to see why.</aside>
            )}
          </div>
        </main>
      )}

      <footer className="foot">
        Forecasts use damped exponential smoothing per SKU. Recommendations never break the margin floor, spend caps or
        stock rules; anything above the auto limits waits here for a person.
      </footer>
    </div>
  );
}

function Kpi({ label, value, sub, tone }: { label: string; value: string; sub: string; tone?: string }) {
  return (
    <div className={`kpi ${tone ? `tone-${tone}` : ""}`}>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value num">{value}</span>
      <span className="kpi-sub">{sub}</span>
    </div>
  );
}

function TabButton({ id, tab, setTab, children }: { id: Tab; tab: Tab; setTab: (t: Tab) => void; children: React.ReactNode }) {
  return (
    <button role="tab" aria-selected={tab === id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>
      {children}
    </button>
  );
}

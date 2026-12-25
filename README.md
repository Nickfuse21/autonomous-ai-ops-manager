# Ops Manager

Stock-outs, dead stock and promotions that lose money are the three most common ways a small online shop leaks cash. Most shops run on a spreadsheet and a gut feeling because proper demand planning tools are priced for enterprises.

Ops Manager reads a daily export of your catalogue (Shopify, WooCommerce or a spreadsheet), forecasts demand for every SKU, and recommends one action per SKU: reorder, cut the price, run a campaign, alert the team, or leave it alone. Every recommendation is checked against hard limits on margin, spend and stock before anything happens. Small actions run on their own; larger ones wait for a person. A week later, it measures whether the action actually worked and uses that to rank the next decision.

![Catalogue view](docs/console-catalog.jpg)

## What it does

| Situation | How it is detected | What it recommends |
|---|---|---|
| **Stock-out risk** | Stock on hand plus stock on order is below the reorder point: forecast demand over the supplier lead time plus safety stock | A purchase order sized to cover lead time and the review period, with the sales it protects |
| **Conversion drop** | Visitors keep coming but fewer buy | Alert merchandising with a checklist (checkout errors, competitor price, page problems) before touching the price |
| **Demand drop** | Units and traffic fall together | A retargeting campaign sized for a realistic return, or a margin-safe price cut |
| **Overstock** | More days of stock than the overstock line (90 by default) | Pause reorders; a clearance markdown only if the margin floor allows it |
| **Traffic surge** | Traffic up by half or more | Reorder early if the surge will empty the shelf |

Three details that matter in practice:

- **A stock-out is not a demand problem.** When a SKU sold out, its zero-sales days are left out of the demand forecast, and price cuts or campaigns are blocked. Discounting something that is about to run out only makes the stock-out come sooner.
- **An order is placed once.** Orders that were sent count as stock on the way until they arrive, so scanning every morning does not buy the same units again. See [Stock on order](#stock-on-order).
- **Outcomes are measured against the forecast, not against the slump.** Comparing "after" with the bad week that triggered the action makes everything look like a win. Ops Manager compares the days after an action with what it forecast would happen without it.

## Guardrails

A blocked action can never be chosen, whatever it scores.

| Rule | Default | Effect |
|---|---|---|
| Discount cap | 20% | Block |
| Margin floor after a discount (needs `unit_cost`) | 15% | Block; discounts are sized to stay above it |
| Discount or campaign while stock runs out before restock | — | Block |
| Campaign budget cap | 5,000 | Block |
| Discount above 10%, campaign above 1,500, purchase order above `OPS_AUTO_PO_LIMIT` (5,000) | — | Needs sign-off |
| Price move or campaign with a negative expected return | — | Needs sign-off |
| Signal confidence below 0.6 (short or noisy history) | — | Only alerts or no change |

Every option is scored on four visible parts: guardrails (35%), expected money impact (30%), fit to the situation (20%) and how the same action worked before for the same kind of problem (15%). The console shows every option, its score and why it was blocked or held.

![Decision detail](docs/console-tee.jpg)

## Stock on order

- **Placed:** a restock counts as on order once it has been sent. A failed delivery or an order still waiting for sign-off does not.
- **Received:** the next import shows stock going up, and that closes the order. Part deliveries leave the rest open. A rise no larger than a day's sales, or under 10% of the order, is treated as a stock correction.
- **Orders placed elsewhere:** add an `on_order` column (`Incoming` in Shopify). When the column and the orders sent from here differ, the larger figure is used, because they usually describe the same units.
- **Late or too slow:** if the shelf will be empty before the delivery lands, or the date has passed, the buyer is told to chase the order. Nothing is ordered twice to cover for it.
- **Cancelled:** close the order under Activity, or with `POST /api/orders/{id}/close`. The next scan can then order again.

Each new scan also replaces the older decision for the same SKU if nobody signed it off, so the sign-off list holds one current decision per SKU.

## Sending actions to your tools

Set `OPS_ACTION_WEBHOOK_URL` and every approved action is POSTed there as JSON, so Shopify Flow, n8n, Zapier or an ERP adapter can carry it out. Requests carry:

- `X-Ops-Signature: t=<unix time>,v1=<hex>`: HMAC-SHA256 of `"<t>.<body>"` with `OPS_WEBHOOK_SECRET`. A ready-made check is in `app/agents/action_agent.py` (`verify`).
- `Idempotency-Key: <decision id>:<event>`, so a retried delivery is never applied twice.

Server errors and 429s are retried with backoff; other 4xx responses are not. An action whose delivery fails is marked failed, never "done". Decisions that wait for sign-off send an `ops.approval_requested` event, which is an easy way to post them to Slack. Without a webhook, actions go to an outbox you can see under Activity.

## Run it

One container, API and console on the same port:

```bash
docker compose -f infra/docker-compose.yml up --build
# open http://localhost:8000 and press "Load sample store"
```

Or locally:

```bash
cd backend
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000

cd ../frontend
npm install
npm run dev        # http://localhost:5173, /api is proxied to :8000
```

`npm run build` puts the console in `frontend/dist`, and the API serves it at `/` from then on.

`python backend/scripts/run_demo.py` prints the decisions for the sample store in the terminal.

## Your data

Download the template from the console (or `GET /api/catalog/template.csv`). Required columns are date, SKU, units sold, stock on hand and price. Common names are recognised (`Variant SKU`, `Net quantity`, `On hand`, `Cost per item`, `Incoming`, `Sessions`, `Orders`...), currency symbols and thousands separators are stripped, and bad rows are reported with their line numbers. `unit_cost` enables margin checks and `lead_time_days` sets the supplier lead time per SKU (default 7). `on_order` counts units already bought. `data/sample_catalog.csv` is a full example with six SKUs.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/catalog/import` | Upload a CSV and scan every SKU |
| POST | `/api/catalog/scan` | Same, with JSON rows |
| GET | `/api/catalog` | Latest decision per SKU, riskiest first |
| GET | `/api/dashboard` | Everything the console needs in one call |
| GET | `/api/decisions/{id}` | Full reasoning, delivery and outcome for one decision |
| POST | `/api/decisions/{id}/outcome` | Post the days after an action to measure it |
| GET | `/api/approvals` | Decisions waiting for sign-off |
| POST | `/api/approvals/{id}/approve` or `/reject` | `{"reviewer": "...", "note": "..."}`; recorded on the decision |
| GET | `/api/orders` | Purchase orders with what has arrived; filter with `?order_status=open` |
| POST | `/api/orders/{id}/close` | Stop counting a cancelled order; `{"reviewer": "...", "note": "..."}` |
| GET | `/api/deliveries` | Webhook and outbox log |
| POST | `/api/forecast/predict` | Forecast with an 80% range for any series |
| POST | `/api/cycle/run` | One SKU, full response (kept for 0.x clients) |
| POST | `/api/demo/seed` | Load the sample store and measure its outcomes |

Interactive docs are at `/docs`. Send `X-Request-ID` to tie logs to your own trace ids.

## MCP server

`python -m app.mcp_server` (from `backend/`, needs `pip install mcp`) exposes the catalogue to assistants and agent tools over MCP: `catalog_risks`, `pending_approvals`, `explain_decision` and `impact_summary`. It is read-only on purpose; approving a purchase order stays with a person.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OPS_DATA_DIR` / `OPS_DB_PATH` | `backend/storage/ops.db` | SQLite database (decisions, approvals, outcomes, deliveries) |
| `OPS_API_KEY` | unset | When set, every write needs `X-API-Key`; reads stay open for dashboards |
| `OPS_ACTION_WEBHOOK_URL`, `OPS_WEBHOOK_SECRET` | unset | Where approved actions are sent, and the signing secret |
| `OPS_AUTO_PO_LIMIT` | 5000 | Purchase orders above this value need sign-off |
| `OPS_DEFAULT_LEAD_TIME_DAYS` | 7 | Lead time when a row does not give one |
| `OPS_REVIEW_PERIOD_DAYS` | 7 | How often you reorder; added to lead time when sizing orders |
| `OPS_SERVICE_LEVEL_Z` | 1.65 | Safety stock factor (about a 95% in-stock target) |
| `OPS_PRICE_ELASTICITY` | -1.5 | Used to estimate the effect of a price change |
| `OPS_OVERSTOCK_DAYS` | 90 | Days of cover above which stock counts as excess |
| `CORS_ORIGINS` | `*` | Comma-separated origins for a separately hosted console |
| `VITE_API_BASE` | same origin | API origin for a console built and hosted elsewhere |

## How it is built

```
backend/app/
  agents/      ingestion (dedupe, outlier check), awareness (forecast, reorder point,
               issue detection), decision (sized options and scoring), action
               (signed webhook delivery), outcome (measurement against forecast)
  policy/      guardrails
  models/      damped-trend exponential smoothing with an error band
  ingest/      CSV import with column aliases
  storage/     SQLite store
  mcp_server.py
frontend/src/  React + TypeScript console, no UI library, hand-drawn SVG charts
```

`pytest` runs 53 tests covering detection on each situation, censored demand, stock on order, every guardrail, approvals surviving a restart, review state changes, outcome measurement, webhook signing and retries, CSV parsing and API-key checks. CI runs ruff, the tests, a type check and the console build.

## What changed in 1.1

Decisions were sized on stock on hand only, so each daily scan ordered the same shortage again until the delivery arrived. With 10 sales a day and a 7-day lead time, five scans ordered 475 units where 75 were needed. The same five scans now place one order for 75. Orders sent before upgrading are not known to 1.1: put them in the `on_order` column until they arrive.

## What changed in 1.0

1.0 rebuilt the project around single-SKU decisions with money attached. Earlier versions treated all rows as one series, measured "outcomes" on the same data that triggered the action, could pick an action the policy had failed, kept the approval queue only in memory, and keyed idempotency on a client-supplied request id. All of that is fixed and covered by tests. `/api/cycle/run` now takes one SKU; use `/api/catalog/scan` for several. Approve and reject need a reviewer name.

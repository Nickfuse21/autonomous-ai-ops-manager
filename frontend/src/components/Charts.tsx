type SparkProps = { values: number[]; width?: number; height?: number };

export function Sparkline({ values, width = 96, height = 26 }: SparkProps) {
  if (values.length < 2) return <svg width={width} height={height} />;
  const max = Math.max(...values, 1);
  const step = width / (values.length - 1);
  const pts = values.map((v, i) => `${(i * step).toFixed(1)},${(height - 2 - (v / max) * (height - 4)).toFixed(1)}`);
  const last = pts[pts.length - 1].split(",");
  return (
    <svg className="spark" width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden>
      <polyline points={pts.join(" ")} fill="none" />
      <circle cx={last[0]} cy={last[1]} r="2" />
    </svg>
  );
}

type CoverProps = { cover: number; lead: number };

/** Days of stock left against the supplier lead time. Past the marker is safe. */
export function CoverBar({ cover, lead }: CoverProps) {
  const scale = Math.max(lead * 3, 30);
  const w = Math.min(cover, scale) / scale;
  const tone = cover < lead ? "red" : cover < lead * 1.5 ? "amber" : cover > 90 ? "blue" : "green";
  return (
    <div className="cover" title={`${cover.toFixed(1)} days of stock, lead time ${lead} days`}>
      <div className="cover-track">
        <div className={`cover-fill tone-${tone}`} style={{ width: `${(w * 100).toFixed(1)}%` }} />
        <div className="cover-lead" style={{ left: `${((lead / scale) * 100).toFixed(1)}%` }} />
      </div>
      <span className="num">{cover >= 999 ? "—" : `${cover.toFixed(cover < 10 ? 1 : 0)} d`}</span>
    </div>
  );
}

type ForecastProps = { history: number[]; points: number[]; lower: number[]; upper: number[] };

export function ForecastChart({ history, points, lower, upper }: ForecastProps) {
  const W = 520;
  const H = 168;
  const pad = { l: 34, r: 10, t: 12, b: 22 };
  const n = history.length + points.length;
  if (n < 2) return null;
  const max = Math.max(...history, ...upper, 1) * 1.08;
  const x = (i: number) => pad.l + (i / (n - 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - v / max) * (H - pad.t - pad.b);
  const h0 = history.length - 1;
  const hist = history.map((v, i) => `${x(i)},${y(v)}`).join(" ");
  const fc = [`${x(h0)},${y(history[h0])}`, ...points.map((v, i) => `${x(h0 + 1 + i)},${y(v)}`)].join(" ");
  const band = [
    ...upper.map((v, i) => `${x(h0 + 1 + i)},${y(v)}`),
    ...lower.map((v, i) => `${x(h0 + 1 + i)},${y(v)}`).reverse(),
  ].join(" ");
  const ticks = [0, max / 2, max].map((v) => Math.round(v));
  return (
    <svg className="forecast" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Units per day with forecast">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} className="grid" />
          <text x={pad.l - 6} y={y(t) + 3} className="axis" textAnchor="end">
            {t}
          </text>
        </g>
      ))}
      <line x1={x(h0)} x2={x(h0)} y1={pad.t} y2={H - pad.b} className="today" />
      <text x={x(h0) + 4} y={H - 8} className="axis">
        today
      </text>
      <text x={pad.l} y={H - 8} className="axis">
        {history.length} days ago
      </text>
      <polygon points={band} className="band" />
      <polyline points={hist} className="hist" />
      <polyline points={fc} className="fc" />
    </svg>
  );
}

type ScoreProps = { rule: number; impact: number; fit: number; history: number; total: number; muted?: boolean };

const WEIGHTS = { rule: 0.35, impact: 0.3, fit: 0.2, history: 0.15 };

export function ScoreBar({ rule, impact, fit, history, total, muted }: ScoreProps) {
  const parts = [
    { k: "rule", v: rule * WEIGHTS.rule, label: "Guardrails" },
    { k: "impact", v: impact * WEIGHTS.impact, label: "Expected impact" },
    { k: "fit", v: fit * WEIGHTS.fit, label: "Fit to situation" },
    { k: "history", v: history * WEIGHTS.history, label: "Past outcomes" },
  ];
  return (
    <div className={`score ${muted ? "muted" : ""}`}>
      <div className="score-track">
        {parts.map((p) => (
          <span key={p.k} className={`seg seg-${p.k}`} style={{ width: `${p.v * 100}%` }} title={`${p.label}: ${(p.v * 100).toFixed(0)}`} />
        ))}
      </div>
      <span className="num">{muted ? "—" : total.toFixed(2)}</span>
    </div>
  );
}

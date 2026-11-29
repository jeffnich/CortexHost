import { useState } from "react";

export const LANES = [
  { key: "inbound", label: "Visitors", color: "var(--series-1)", hint: "Other agents calling your public door" },
  { key: "triage", label: "Triage", color: "var(--series-2)", hint: "Your triage agent's opinions and drafts" },
  { key: "owner", label: "You", color: "var(--series-3)", hint: "Your decisions and edits" },
  { key: "outbound", label: "Outbound", color: "var(--series-4)", hint: "Your agent asking other agents" },
];
export const laneOf = (k) => LANES.find((l) => l.key === k) || { label: k, color: "var(--mute)" };

// Big editorial page heading, the way the portfolio does it.
export function PageTitle({ title, sub, right }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        <h1 className="font-display text-[clamp(34px,5.2vw,64px)] font-extrabold leading-[0.95] tracking-[-0.04em]">{title}</h1>
        {sub && <p className="mt-3 max-w-[38em] text-[16px] text-mute">{sub}</p>}
      </div>
      {right}
    </div>
  );
}

// A section: grey label, then a heavy rule, then rows separated by hairlines.
export function Section({ label, aside, children, className = "" }) {
  return (
    <section className={className}>
      {(label || aside) && (
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          {label && <h2 className="text-[15px] font-semibold text-mute">{label}</h2>}
          {aside && <div className="text-[13px] text-mute">{aside}</div>}
        </div>
      )}
      <div className="border-t-[3px] border-ink">{children}</div>
    </section>
  );
}

// Kept for callers that want a soft panel rather than a ruled list.
export function Card({ children, className = "" }) {
  return <div className={`rounded-xl bg-wash p-4 ${className}`}>{children}</div>;
}

export function SectionTitle({ title, sub, right }) {
  return (
    <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h3 className="font-display text-[22px] font-extrabold leading-tight tracking-[-0.015em]">{title}</h3>
        {sub && <p className="mt-0.5 text-[14px] text-mute">{sub}</p>}
      </div>
      {right}
    </div>
  );
}

// Small uppercase mono tag, like the "who" column on the portfolio's replays.
export function Who({ children, accent = false, className = "" }) {
  return (
    <span className={`font-mono text-[11.5px] font-semibold uppercase tracking-[0.05em] ${accent ? "text-accent" : "text-mute"} ${className}`}>
      {children}
    </span>
  );
}

const TONES = {
  neutral: "bg-wash text-body",
  good: "bg-ok-bg text-ok",
  warn: "bg-q-bg text-q",
  bad: "bg-no-bg text-no",
  ink: "bg-ink text-paper",
  info: "bg-wash text-ink",
};

export function Badge({ tone = "neutral", children, title }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-0.5 text-[12px] font-semibold ${TONES[tone]}`}>
      {children}
    </span>
  );
}

// Status always carries an icon and a word, never color alone.
export function Check({ ok, label, detail }) {
  const tone = ok === null || ok === undefined ? "text-mute" : ok ? "text-ok" : "text-no";
  const icon = ok === null || ok === undefined ? "–" : ok ? "✓" : "✕";
  return (
    <div className="flex items-baseline gap-2">
      <span aria-hidden className={`font-mono font-semibold ${tone}`}>{icon}</span>
      <div>
        <span className="font-semibold">{label}</span>
        {detail && <span className="text-mute"> · {detail}</span>}
      </div>
    </div>
  );
}

export function Button({ variant = "default", className = "", ...props }) {
  const v = {
    default: "border-[1.5px] border-ink bg-paper text-ink hover:bg-wash",
    primary: "bg-ink text-paper hover:opacity-85",
    danger: "border-[1.5px] border-no text-no hover:bg-no-bg",
    ghost: "text-mute hover:text-ink underline-offset-4 hover:underline",
  }[variant];
  return (
    <button
      {...props}
      className={`min-h-10 rounded-full px-4 text-[14px] font-semibold transition disabled:opacity-40 ${v} ${className}`}
    />
  );
}

export function Segmented({ options, value, onChange }) {
  return (
    <div className="flex flex-wrap gap-2" role="tablist">
      {options.map((o) => (
        <button
          key={o.value}
          role="tab"
          aria-selected={value === o.value}
          onClick={() => onChange(o.value)}
          className={`min-h-9 rounded-full px-3.5 text-[14px] font-semibold transition ${
            value === o.value ? "bg-ink text-paper" : "bg-wash text-ink hover:bg-rule"
          }`}
        >
          {o.label}
          {o.count !== undefined && <span className="ml-1.5 opacity-60">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}

export const inputCls =
  "w-full rounded-xl border-[1.5px] border-rule bg-paper px-3 py-2.5 text-[15px] text-ink outline-none transition focus:border-ink";

export function fmtTime(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

export function fmtDay(iso) {
  const d = new Date(iso.length === 10 ? `${iso}T12:00:00` : iso);
  const today = new Date();
  const y = new Date(today);
  y.setDate(today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === y.toDateString()) return "Yesterday";
  return d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}

export function timeAgo(iso) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function groupByDay(items, key = "ts") {
  const out = [];
  let cur = null;
  for (const it of items) {
    const day = new Date(it[key]).toDateString();
    if (!cur || cur.day !== day) {
      cur = { day, label: fmtDay(it[key]), items: [] };
      out.push(cur);
    }
    cur.items.push(it);
  }
  return out;
}

// Stacked daily bars. Surface gap between segments, rounded top only,
// hover/tap tooltip per day, legend above, recessive baseline.
export function StackedBars({ data, series, height = 132 }) {
  const [hover, setHover] = useState(null);
  const totals = data.map((d) => series.reduce((a, s) => a + (d[s.key] || 0), 0));
  const max = Math.max(1, ...totals);
  const w = 100 / data.length;
  const peak = totals.indexOf(Math.max(...totals));
  return (
    <div className="relative">
      <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-mute">
        {series.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
      </div>
      <svg viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" className="block w-full" style={{ height }}
        role="img" aria-label="Events per day for the last 14 days">
        {data.map((d, i) => {
          let y = height;
          const x = i * w + w * 0.2;
          const bw = w * 0.6;
          const segs = series.filter((s) => d[s.key]);
          return (
            <g key={d.day} opacity={hover === null || hover === i ? 1 : 0.45}>
              {segs.map((s, j) => {
                const h = Math.max(1.5, ((d[s.key] || 0) / max) * (height - 8));
                y -= h;
                const top = j === segs.length - 1;
                return (
                  <rect key={s.key} x={x} y={y} width={bw} height={Math.max(0.5, h - (top ? 0 : 1.4))}
                    fill={s.color} rx={top ? 0.9 : 0} />
                );
              })}
              <rect x={i * w} y="0" width={w} height={height} fill="transparent"
                onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} onClick={() => setHover(hover === i ? null : i)} />
            </g>
          );
        })}
        <line x1="0" x2="100" y1={height - 0.5} y2={height - 0.5} stroke="currentColor" strokeOpacity="0.2" vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="mt-1.5 flex justify-between font-mono text-[11px] text-mute">
        <span>{data[0] && fmtDay(data[0].day)}</span>
        {totals[peak] > 0 && <span className="hidden sm:inline">busiest: {fmtDay(data[peak].day)}, {totals[peak]}</span>}
        <span>Today</span>
      </div>
      {hover !== null && (
        <div
          className="pointer-events-none absolute top-8 z-10 min-w-40 rounded-xl border border-rule bg-paper p-3 text-[13px] shadow-lg"
          style={{ left: `clamp(0px, calc(${(hover + 0.5) * w}% - 80px), calc(100% - 168px))` }}
        >
          <div className="mb-1.5 font-semibold">{fmtDay(data[hover].day)}</div>
          {series.map((s) => (
            <div key={s.key} className="flex items-center justify-between gap-4">
              <span className="inline-flex items-center gap-1.5 text-mute">
                <span className="h-2 w-2 rounded-sm" style={{ background: s.color }} />
                {s.label}
              </span>
              <span className="font-mono tabular-nums">{data[hover][s.key] || 0}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function Empty({ children }) {
  return <div className="py-10 text-center text-[15px] text-mute">{children}</div>;
}

export function ErrorNote({ error }) {
  if (!error) return null;
  return <div className="my-2 rounded-xl bg-no-bg px-4 py-3 text-[14px] text-no">{String(error.message || error)}</div>;
}

// Markdown hard-wraps paragraphs; join wrapped lines for display, keep blank lines and list items.
export function unwrap(text) {
  return (text || "").replace(/([^\n])\n(?![\n\-*>#]|\d+\.)/g, "$1 ");
}

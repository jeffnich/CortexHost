import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import { Badge, Empty, ErrorNote, LANES, PageTitle, Section, StackedBars, Who, fmtTime, groupByDay, laneOf } from "../ui.jsx";

const OUTCOME = {
  denied: { tone: "warn", label: "Denied" },
  rate_limited: { tone: "warn", label: "Rate limited" },
  error: { tone: "bad", label: "Error" },
  sending: { tone: "info", label: "Sending" },
};
const PAGE = 120;

export default function Activity({ overview }) {
  const [events, setEvents] = useState(null);
  const [error, setError] = useState(null);
  const [lanes, setLanes] = useState(() => new Set(LANES.map((l) => l.key)));
  const [reads, setReads] = useState(false);
  const [problemsOnly, setProblemsOnly] = useState(false);
  const [limit, setLimit] = useState(PAGE);

  useEffect(() => {
    api.activity(reads).then((r) => { setEvents(r.events); setError(null); }).catch(setError);
  }, [reads]);

  const shown = useMemo(
    () => (events || []).filter((e) => lanes.has(e.lane) && (!problemsOnly || e.outcome !== "ok")),
    [events, lanes, problemsOnly],
  );
  const toggle = (k) => {
    const n = new Set(lanes);
    n.has(k) ? n.delete(k) : n.add(k);
    setLanes(n.size ? n : new Set(LANES.map((l) => l.key)));
  };
  const week = (overview?.daily || []).slice(-7).reduce((a, d) => a + LANES.reduce((s, l) => s + (d[l.key] || 0), 0), 0);
  const problems = (events || []).filter((e) => e.outcome !== "ok").length;

  return (
    <div>
      <PageTitle title="What happened."
        sub={overview ? `${week} things crossed your gateway in the last 7 days${problems ? `, ${problems} of them blocked or failed` : ""}. Every one is in the audit log.` : null} />

      {overview?.daily && (
        <Section label="Last 14 days, by who started it" className="mb-10">
          <div className="pt-5"><StackedBars data={overview.daily} series={LANES} /></div>
        </Section>
      )}

      <div className="mb-3 flex flex-wrap items-center gap-2">
        {LANES.map((l) => {
          const on = lanes.has(l.key);
          return (
            <button key={l.key} onClick={() => toggle(l.key)} title={l.hint} aria-pressed={on}
              className={`inline-flex min-h-9 items-center gap-2 rounded-full px-3.5 text-[14px] font-semibold transition ${on ? "bg-wash text-ink" : "text-mute line-through decoration-1"}`}>
              <span className="h-2.5 w-2.5 rounded-full" style={{ background: on ? l.color : "transparent", boxShadow: `inset 0 0 0 1.5px ${l.color}` }} />
              {l.label}
            </button>
          );
        })}
        <span className="mx-1 hidden h-5 w-px bg-rule sm:block" aria-hidden />
        <label className="inline-flex min-h-9 items-center gap-2 text-[14px] text-mute">
          <input type="checkbox" className="accent-[var(--red)]" checked={problemsOnly} onChange={(e) => setProblemsOnly(e.target.checked)} /> Problems only
        </label>
        <label className="inline-flex min-h-9 items-center gap-2 text-[14px] text-mute">
          <input type="checkbox" className="accent-[var(--red)]" checked={reads} onChange={(e) => setReads(e.target.checked)} /> Include reads
        </label>
      </div>

      <ErrorNote error={error} />
      {events && shown.length === 0 && <Section><Empty>Nothing matches.</Empty></Section>}
      <div className="space-y-8">
        {groupByDay(shown.slice(0, limit)).map((g) => (
          <Section key={g.day} label={g.label} aside={`${g.items.length}`}>
            {g.items.map((e, i) => <Row key={`${e.trace_id}-${i}`} e={e} />)}
          </Section>
        ))}
      </div>
      {shown.length > limit && (
        <div className="mt-6 text-center">
          <button className="text-[14px] font-semibold text-mute underline-offset-4 hover:text-ink hover:underline" onClick={() => setLimit(limit + PAGE)}>
            Show {Math.min(PAGE, shown.length - limit)} more
          </button>
        </div>
      )}
    </div>
  );
}

function Row({ e }) {
  const [open, setOpen] = useState(false);
  const lane = laneOf(e.lane);
  const o = OUTCOME[e.outcome];
  return (
    <button onClick={() => setOpen(!open)} aria-expanded={open}
      className="grid w-full grid-cols-[4.5rem_minmax(0,1fr)_auto] items-baseline gap-x-4 gap-y-1 border-b border-rule py-3 text-left transition hover:bg-wash/60 sm:grid-cols-[5rem_8rem_minmax(0,1fr)_auto]">
      <span className="font-mono text-[12px] tabular-nums text-mute">{fmtTime(e.ts)}</span>
      <span className="col-start-2 row-start-1 flex items-center gap-2 sm:col-start-2">
        <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: lane.color }} aria-hidden />
        <Who>{lane.label}</Who>
      </span>
      <span className="col-span-3 col-start-1 min-w-0 sm:col-span-1 sm:col-start-3 sm:row-start-1">
        <span className={`block text-[15px] ${open ? "whitespace-pre-wrap break-words" : "truncate"}`}>{e.summary}</span>
        <span className="block font-mono text-[11.5px] text-mute">{e.client}</span>
        {open && (
          <span className="mt-2 block space-y-0.5 text-[13px] text-mute">
            {e.detail && <span className="block">Detail: {e.detail}</span>}
            {e.card_signature && <span className="block">Their agent card: {e.card_signature}{e.key_changed ? " (signing key changed since last call)" : ""}</span>}
            {e.latency_ms != null && <span className="block">Took {e.latency_ms} ms</span>}
            <span className="block font-mono text-[11.5px]">trace {e.trace_id}{e.chained ? " · hash-chained" : " · before chaining"}</span>
          </span>
        )}
      </span>
      <span className="col-start-3 row-start-1 flex gap-1 justify-self-end sm:col-start-4">
        {o && <Badge tone={o.tone}>{o.label}</Badge>}
        {e.key_changed && <Badge tone="bad">Key changed</Badge>}
      </span>
    </button>
  );
}

import { useEffect, useState } from "react";
import { api } from "../api.js";
import { Badge, Button, Card, ErrorNote, timeAgo } from "../ui.jsx";

// Takes your triage agent drafted from Cortex for questions visitors asked that
// no approved take answered. Nothing here is public until you tap Publish.
export default function TakeDrafts({ onChange }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const load = () => api.takes("drafted").then((d) => { setData(d); setError(null); }).catch(setError);
  useEffect(() => { load(); }, []);

  if (!data) return <ErrorNote error={error} />;
  if (data.gaps.length === 0) {
    return data.open > 0 ? (
      <p className="text-xs text-neutral-500">
        {data.open} unanswered visitor {data.open === 1 ? "question is" : "questions are"} waiting for your triage agent to draft a take.
      </p>
    ) : null;
  }
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2">
        <h2 className="text-sm font-semibold">Takes to review <span className="tabular-nums text-neutral-500">{data.gaps.length}</span></h2>
        <p className="text-xs text-neutral-500">Drafted from Cortex. Public only if you publish.</p>
      </div>
      {data.gaps.map((g) => <DraftCard key={g.gap_id} g={g} onDone={() => { load(); onChange?.(); }} />)}
    </div>
  );
}

function DraftCard({ g, onDone }) {
  const d = g.draft || {};
  const u = g.untrusted || {};
  const [title, setTitle] = useState(d.title || "");
  const [take, setTake] = useState(d.take || "");
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const decide = async (decision) => {
    setBusy(true);
    try {
      const edited = editing && (title !== d.title || take !== d.take);
      await api.decideTake(g.gap_id, decision, edited ? { title, take } : {});
      onDone();
    } catch (e) { setError(e); }
    finally { setBusy(false); }
  };

  return (
    <Card>
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone="info">Draft take</Badge>
        <Badge>asked {g.count}×</Badge>
        <span className="text-xs text-neutral-500">last {timeAgo(g.last_seen)}</span>
      </div>

      {editing ? (
        <div className="mt-2 space-y-2">
          <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={80}
            className="w-full rounded-lg border border-neutral-300 bg-white p-2 text-sm font-medium outline-none focus:border-neutral-500 dark:border-neutral-700 dark:bg-neutral-950" />
          <textarea value={take} onChange={(e) => setTake(e.target.value)} rows={5}
            className="w-full rounded-lg border border-neutral-300 bg-white p-2 text-sm outline-none focus:border-neutral-500 dark:border-neutral-700 dark:bg-neutral-950" />
        </div>
      ) : (
        <div className="mt-2">
          <div className="font-medium">{d.title}</div>
          <p className="mt-1 whitespace-pre-wrap break-words text-sm">{d.take}</p>
        </div>
      )}

      {/* Visitor wording: plain text, never markup. */}
      <div className="mt-3 border-l-2 border-amber-400 pl-3 text-sm">
        <div className="text-xs font-medium text-amber-700 dark:text-amber-400">What visitors asked, unverified</div>
        {(u.examples || [u.topic]).map((x, i) => <p key={i} className="break-words">“{x}”</p>)}
      </div>

      <details className="mt-2 text-xs text-neutral-500">
        <summary className="cursor-pointer">Why and from what</summary>
        {d.rationale && <p className="mt-1">{d.rationale}</p>}
        <ul className="mt-1 space-y-0.5">
          {(d.sources || []).map((s, i) => <li key={i} className="mono">{s.source} · {s.timestamp}</li>)}
        </ul>
      </details>

      <ErrorNote error={error} />
      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="primary" disabled={busy} onClick={() => decide("approve")}>
          {editing ? "Publish edited" : "Publish"}
        </Button>
        <Button variant="danger" disabled={busy} onClick={() => decide("reject")}>Reject</Button>
        {!editing && <Button disabled={busy} onClick={() => setEditing(true)}>Edit</Button>}
      </div>
    </Card>
  );
}

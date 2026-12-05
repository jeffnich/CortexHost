import { useEffect, useState } from "react";
import { api } from "../api.js";
import { Badge, Button, ErrorNote, Section, Who, inputCls, timeAgo } from "../ui.jsx";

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
      <p className="text-[14px] text-mute">
        {data.open} unanswered visitor {data.open === 1 ? "question is" : "questions are"} waiting for your triage agent to draft a take.
      </p>
    ) : null;
  }
  return (
    <Section label={`Takes to review · ${data.gaps.length}`} aside="Drafted from Cortex. Public only if you publish.">
      {data.gaps.map((g) => <DraftRow key={g.gap_id} g={g} onDone={() => { load(); onChange?.(); }} />)}
    </Section>
  );
}

function DraftRow({ g, onDone }) {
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
    <article className="rowin grid gap-x-6 gap-y-3 border-b border-rule py-5 md:grid-cols-[9rem_minmax(0,1fr)]">
      <div className="flex flex-wrap items-baseline gap-2 md:block">
        <Who accent>Draft take</Who>
        <div className="font-mono text-[12px] text-mute md:mt-1">asked {g.count}× · {timeAgo(g.last_seen)}</div>
      </div>

      <div className="min-w-0 space-y-4">
        {editing ? (
          <div className="space-y-2">
            <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={80} aria-label="Take title"
              className={`${inputCls} font-semibold`} />
            <textarea value={take} onChange={(e) => setTake(e.target.value)} rows={5} aria-label="Take" className={inputCls} />
          </div>
        ) : (
          <div>
            <h3 className="font-display text-[21px] font-extrabold leading-tight tracking-[-0.015em] sm:text-[24px]">{d.title}</h3>
            <p className="mt-2 max-w-[42em] whitespace-pre-wrap break-words text-[16px] text-body">{d.take}</p>
          </div>
        )}

        {/* Visitor wording: plain text, never markup. */}
        <div className="rounded-xl bg-wash p-4 text-[14px]">
          <Who>What visitors asked · unverified</Who>
          {(u.examples || [u.topic]).map((x, i) => <p key={i} className="mt-1 break-words">“{x}”</p>)}
        </div>

        {(d.rationale || d.sources?.length > 0) && (
          <details className="text-[13px] text-mute">
            <summary className="cursor-pointer font-semibold hover:text-ink">Why, and which memories it drew on</summary>
            {d.rationale && <p className="mt-2">{d.rationale}</p>}
            <ul className="mt-1 space-y-0.5 font-mono text-[12px]">
              {(d.sources || []).map((s, i) => <li key={i}>{s.source} · {s.timestamp}</li>)}
            </ul>
          </details>
        )}

        <ErrorNote error={error} />
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary" disabled={busy} onClick={() => decide("approve")}>{editing ? "Publish edited" : "Publish"}</Button>
          <Button variant="danger" disabled={busy} onClick={() => decide("reject")}>Reject</Button>
          {!editing && <Button variant="ghost" disabled={busy} onClick={() => setEditing(true)}>Edit first</Button>}
          <Badge>goes live for every visiting agent</Badge>
        </div>
      </div>
    </article>
  );
}

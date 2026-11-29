import { useEffect, useState } from "react";
import { api } from "../api.js";
import { Badge, Button, Empty, ErrorNote, PageTitle, Section, Segmented, Who, inputCls, timeAgo } from "../ui.jsx";
import TakeDrafts from "./TakeDrafts.jsx";

const VERDICT = {
  escalate: { tone: "bad", label: "Escalate" },
  digest: { tone: "info", label: "Digest" },
  suggest_decline: { tone: "warn", label: "Suggest decline" },
  noise: { tone: "neutral", label: "Noise" },
};
const STATUSES = [
  { value: "pending", label: "Waiting" },
  { value: "approved", label: "Approved" },
  { value: "declined", label: "Declined" },
  { value: "done", label: "Done" },
  { value: "", label: "All" },
];

// Escalations first, then untriaged, then by verdict and priority, newest first.
function rank(r) {
  const t = r.triage;
  if (!t) return [1, 2];
  const v = { escalate: 0, digest: 2, suggest_decline: 3, noise: 4 }[t.verdict] ?? 2;
  return [v, t.priority || 3];
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

export default function Inbox({ overview, onChange }) {
  const [status, setStatus] = useState("pending");
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);

  const load = () => api.requests(status).then((r) => { setRows(r.requests); setError(null); }).catch(setError);
  useEffect(() => { setRows(null); load(); }, [status]); // eslint-disable-line react-hooks/exhaustive-deps

  const sorted = rows && [...rows].sort((a, b) => {
    const [a1, a2] = rank(a), [b1, b2] = rank(b);
    return a1 - b1 || a2 - b2 || b.created_at.localeCompare(a.created_at);
  });

  const n = (overview?.pending || 0) + (overview?.take_drafts || 0);
  const title = !overview ? "Inbox" : n === 0 ? "Nothing needs you." : `${plural(n, "thing needs", "things need")} you.`;

  return (
    <div>
      <PageTitle title={title}
        sub="Requests other agents left for you, sorted by what your triage agent thinks matters. Nothing is sent, booked or published until you decide here." />

      {status === "pending" && <TakeDrafts onChange={onChange} />}

      <Section
        label="Requests"
        aside={<Segmented value={status} onChange={setStatus} options={STATUSES} />}
        className="mt-10"
      >
        <ErrorNote error={error} />
        {sorted && sorted.length === 0 && (
          <Empty>{status === "pending" ? "No requests waiting. Your agent is handling the rest." : "None here."}</Empty>
        )}
        {sorted?.map((r, i) => (
          <RequestRow key={r.request_id} r={r} startOpen={status === "pending" && i === 0}
            onDone={() => { load(); onChange?.(); }} />
        ))}
      </Section>
    </div>
  );
}

function RequestRow({ r, startOpen, onDone }) {
  const u = r.untrusted || {};
  const t = r.triage;
  const [reply, setReply] = useState(r.reply ?? t?.draft_reply ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [open, setOpen] = useState(startOpen);
  const pending = r.status === "pending";
  const v = t && VERDICT[t.verdict];

  const decide = async (decision) => {
    setBusy(true);
    try { await api.resolve(r.request_id, decision, reply.trim() || null); onDone(); }
    catch (e) { setError(e); }
    finally { setBusy(false); }
  };

  return (
    <article className={`rowin border-b border-rule ${open ? "bg-paper" : ""}`}>
      <button onClick={() => setOpen(!open)} aria-expanded={open}
        className="grid w-full grid-cols-1 gap-x-6 gap-y-1 py-5 text-left md:grid-cols-[9rem_minmax(0,1fr)_auto]">
        <div className="flex items-baseline gap-2 md:block">
          <Who accent={t?.verdict === "escalate"}>{r.kind === "meeting" ? "Meeting" : "Message"}</Who>
          <div className="font-mono text-[12px] text-mute md:mt-1">{timeAgo(r.created_at)}</div>
        </div>
        <div className="min-w-0">
          <h3 className="font-display text-[21px] font-extrabold leading-tight tracking-[-0.015em] sm:text-[24px]">{u.subject}</h3>
          <p className="mt-1 text-[14px] text-mute">
            {u.from_name} <span aria-hidden>·</span> via {r.client}
          </p>
          {t?.summary && !open && <p className="mt-2 line-clamp-2 text-[15px] text-body">{t.summary}</p>}
        </div>
        <div className="flex flex-wrap items-start gap-1.5 md:justify-end">
          {v && <Badge tone={v.tone}>{v.label}{t.priority ? ` · P${t.priority}` : ""}</Badge>}
          {!t && pending && <Badge>Not triaged</Badge>}
          {!pending && <Badge tone={r.status === "declined" ? "warn" : "good"}>{r.status}</Badge>}
        </div>
      </button>

      {open && (
        <div className="grid gap-x-6 pb-6 md:grid-cols-[9rem_minmax(0,1fr)]">
          <div className="hidden md:block" />
          <div className="space-y-5">
            {t && (
              <div className="border-l-[3px] border-accent pl-4">
                <Who>Your triage agent</Who>
                <p className="mt-1 text-[16px]">{t.summary}</p>
                {t.rationale && <p className="mt-1 text-[14px] text-mute">Why: {t.rationale}</p>}
              </div>
            )}

            {/* Visitor-written text: plain text only, never rendered as markup. */}
            <div className="rounded-xl bg-wash p-4">
              <Who>From the visitor · unverified</Who>
              <dl className="mt-2 grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 gap-y-1 text-[14px]">
                <dt className="text-mute">Name</dt><dd className="break-words">{u.from_name}</dd>
                <dt className="text-mute">Contact</dt><dd className="break-all font-mono text-[13px]">{u.from_contact}</dd>
                {u.proposed_times?.length > 0 && <><dt className="text-mute">Times</dt><dd>{[].concat(u.proposed_times).join(", ")}</dd></>}
                {u.duration_minutes && <><dt className="text-mute">Length</dt><dd>{u.duration_minutes} min</dd></>}
              </dl>
              {u.body && <p className="mt-3 whitespace-pre-wrap break-words text-[15px] text-body">{u.body}</p>}
            </div>

            <div>
              <label className="mb-1.5 block text-[14px] font-semibold" htmlFor={`reply-${r.request_id}`}>
                Your reply{" "}
                <span className="font-normal text-mute">
                  {pending ? (t?.draft_reply ? "· drafted by triage, edit freely" : "· optional, they see it when they check") : ""}
                </span>
              </label>
              <textarea id={`reply-${r.request_id}`} value={reply} onChange={(e) => setReply(e.target.value)} rows={3}
                disabled={!pending} className={`${inputCls} disabled:opacity-70`} />
            </div>

            <ErrorNote error={error} />
            {pending && (
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="primary" disabled={busy} onClick={() => decide("approved")}>Approve</Button>
                <Button variant="danger" disabled={busy} onClick={() => decide("declined")}>Decline</Button>
                <Button variant="ghost" disabled={busy} onClick={() => decide("done")}>Mark done</Button>
                <span className="text-[13px] text-mute">Approving records it. Put meetings on your calendar yourself.</span>
              </div>
            )}
            <div className="font-mono text-[11px] text-mute">{r.request_id}</div>
          </div>
        </div>
      )}
    </article>
  );
}

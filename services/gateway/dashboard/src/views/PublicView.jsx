import { useEffect, useState } from "react";
import { api } from "../api.js";
import { Badge, Button, Empty, ErrorNote, PageTitle, Section, Segmented, Who, inputCls, timeAgo, unwrap } from "../ui.jsx";

const TOOL_TEXT = {
  ask_about_owner: "Answers from your profile, word for word",
  get_owner_take: "Returns a take you approved, word for word",
  check_availability: "Free/busy blocks only, never event details",
  request_meeting: "Files a request in your inbox",
  leave_message: "Files a message in your inbox",
  check_request: "Requester checks their own request, token-gated",
};

// Fixed by design, not configuration: the gateway process holds no credentials for these.
const NEVER = [
  ["Your memory", "no Qdrant or embedding keys in the gateway"],
  ["Private notes", "decisions, to-dos, commitments"],
  ["Calendar details", "titles, attendees, locations"],
  ["A model", "the gateway holds no LLM key and runs none"],
  ["A yes on your behalf", "every commitment waits for you"],
];

export default function PublicView({ onChange }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const load = () => api.publicView().then((d) => { setData(d); setError(null); }).catch(setError);
  useEffect(() => { load(); }, []);

  if (error) return <ErrorNote error={error} />;
  if (!data) return null;

  return (
    <div className="space-y-12">
      <PageTitle title="What strangers' agents see."
        sub={`This is the whole public surface of ${data.owner}'s agent. If it isn't on this page, a visiting agent can't get it.`} />

      <div className="grid gap-10 lg:grid-cols-2">
        <Section label="What they can call">
          {data.tools.map((t) => (
            <div key={t.name} className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 border-b border-rule py-3">
              <div className="min-w-0">
                <div className="font-mono text-[13px] font-semibold">{t.name}</div>
                <div className="text-[14px] text-mute">
                  {TOOL_TEXT[t.name] || ""}
                  {t.name === "check_availability" && !data.availability_connected && " (calendar not connected)"}
                  {t.name === "get_owner_take" && data.takes.sections.length === 0 && " (none published yet)"}
                </div>
              </div>
              <Badge tone={t.permission === "auto" ? "good" : "warn"}>{t.permission === "auto" ? "Answers now" : "Waits for you"}</Badge>
            </div>
          ))}
        </Section>
        <Section label="What it can't reach">
          {NEVER.map(([what, why]) => (
            <div key={what} className="flex items-baseline gap-3 border-b border-rule py-3">
              <span aria-hidden className="font-mono font-semibold text-accent">✕</span>
              <div><span className="font-semibold">{what}</span> <span className="text-mute">· {why}</span></div>
            </div>
          ))}
          <p className="pt-3 text-[13px] text-mute">Not hidden by a prompt. The gateway has no credentials for any of it.</p>
        </Section>
      </div>

      <AskAsStranger owner={data.owner} />

      <DocEditor name="profile" title="Public profile" doc={data.profile}
        sub="ask_about_owner answers with whole sections of this. Each ## heading is a section."
        onSaved={(d) => { setData({ ...data, profile: d }); onChange?.(); }} />
      <DocEditor name="takes" title="Your takes" doc={data.takes}
        sub="get_owner_take returns these word for word. No match means no answer, never an improvised one."
        onSaved={(d) => { setData({ ...data, takes: d }); onChange?.(); }} />
    </div>
  );
}

function AskAsStranger({ owner }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState(null);
  const [error, setError] = useState(null);
  const run = (e) => {
    e.preventDefault();
    if (!q.trim()) return;
    api.preview(q).then((r) => { setRes(r); setError(null); }).catch(setError);
  };
  return (
    <Section label="Ask as a stranger" aside="Not logged as visitor traffic">
      <form onSubmit={run} className="mt-5 flex max-w-2xl items-center gap-2 rounded-full border-2 border-ink py-1.5 pl-5 pr-1.5">
        <input value={q} onChange={(e) => setQ(e.target.value)} aria-label="Question a visiting agent might ask"
          placeholder={`What would an agent ask about ${owner}?`}
          className="min-h-10 min-w-0 flex-1 bg-transparent text-[16px] outline-none placeholder:text-mute" />
        <Button variant="primary" type="submit">Preview</Button>
      </form>
      <ErrorNote error={error} />
      {res && (
        <div className="mt-6 grid gap-8 md:grid-cols-2">
          <Answer label="ask_about_owner returns" items={res.ask_about_owner} empty="Nothing: no profile published." />
          <Answer label="get_owner_take returns" items={res.get_owner_take}
            empty="Nothing. No approved take matches, so the agent is told so and the question is logged for you." />
        </div>
      )}
    </Section>
  );
}

function Answer({ label, items, empty }) {
  return (
    <div>
      <div className="mb-2 font-mono text-[12px] text-mute">{label}</div>
      {items.length === 0 ? <p className="text-[15px] text-mute">{empty}</p> : items.map((s) => (
        <div key={s.title} className="mb-4 border-l-[3px] border-accent pl-4">
          <div className="font-semibold">{s.title}</div>
          <p className="mt-1 whitespace-pre-wrap text-[15px] text-body">{unwrap(s.text)}</p>
        </div>
      ))}
    </div>
  );
}

function DocEditor({ name, title, sub, doc, onSaved }) {
  const [mode, setMode] = useState("view");
  const [md, setMd] = useState(doc.markdown);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const dirty = md !== doc.markdown;

  const save = async () => {
    setBusy(true);
    try { const d = await api.saveDoc(name, md); onSaved(d); setMode("view"); setError(null); }
    catch (e) { setError(e); }
    finally { setBusy(false); }
  };
  const source = doc.source === "env" ? "from the deploy's env var" : doc.source === "none" ? "not set" : `saved here, ${doc.source.replace("dashboard ", "")}`;

  return (
    <Section label={title}
      aside={<Segmented value={mode} onChange={setMode} options={[{ value: "view", label: "As agents see it" }, { value: "edit", label: "Edit" }]} />}>
      <p className="py-3 text-[14px] text-mute">{sub} Live version: {source}. Every save is kept.</p>
      {mode === "view" ? (
        doc.sections.length === 0 ? <Empty>Nothing published yet.</Empty> : (
          <div>
            {doc.sections.map((s) => (
              <div key={s.title} className="grid gap-x-6 gap-y-1 border-t border-rule py-4 md:grid-cols-[14rem_minmax(0,1fr)]">
                <h4 className="font-display text-[18px] font-extrabold leading-snug tracking-[-0.01em]">{s.title}</h4>
                <p className="max-w-[44em] whitespace-pre-wrap text-[15px] text-body">{unwrap(s.text)}</p>
              </div>
            ))}
          </div>
        )
      ) : (
        <div className="space-y-3">
          <textarea value={md} onChange={(e) => setMd(e.target.value)} rows={18} spellCheck aria-label={`${title} markdown`}
            className={`${inputCls} font-mono text-[13px] leading-relaxed`} />
          <p className="text-[13px] text-mute">{"<!-- comments -->"} stay private. Publishing goes live for every visiting agent right away.</p>
          <ErrorNote error={error} />
          <div className="flex gap-2">
            <Button variant="primary" disabled={!dirty || busy} onClick={save}>Publish</Button>
            <Button disabled={!dirty || busy} onClick={() => setMd(doc.markdown)}>Discard</Button>
          </div>
        </div>
      )}
      {doc.history.length > 0 && (
        <details className="mt-2 border-t border-rule pt-3 text-[14px]">
          <summary className="cursor-pointer font-semibold text-mute hover:text-ink">Version history · {doc.history.length}</summary>
          <ul className="mt-2 space-y-1 font-mono text-[12px] text-mute">
            {doc.history.map((h) => <li key={h.id}>v{h.id} · {timeAgo(h.saved_at)} · {h.chars.toLocaleString()} chars · {h.saved_by}</li>)}
          </ul>
        </details>
      )}
    </Section>
  );
}

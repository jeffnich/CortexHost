import { useEffect, useMemo, useState } from "react";
import { feedUrl, fetchAccessFeed } from "../api.js";
import { Badge, Button, Empty, ErrorNote, PageTitle, Section, Who, fmtTime, groupByDay, inputCls } from "../ui.jsx";

const KINDS = [
  { key: "read", label: "Reads", color: "var(--series-1)" },
  { key: "write", label: "Writes", color: "var(--series-2)" },
];

export default function Access() {
  const [url, setUrl] = useState(feedUrl.get);
  const [draft, setDraft] = useState(url);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [client, setClient] = useState("");

  useEffect(() => {
    if (!url) return;
    setData(null);
    fetchAccessFeed(url).then((d) => { setData(d); setError(null); }).catch(setError);
  }, [url]);

  const byClient = useMemo(() => {
    const m = {};
    for (const e of data?.entries || []) {
      const c = (m[e.client] ||= { client: e.client, read: 0, write: 0, memories: new Set() });
      c[e.kind] = (c[e.kind] || 0) + 1;
      e.memory_ids.forEach((id) => c.memories.add(id));
    }
    return Object.values(m).sort((a, b) => b.read + b.write - (a.read + a.write));
  }, [data]);

  const save = () => { feedUrl.set(draft.trim()); setUrl(draft.trim()); };

  if (!url) {
    return (
      <div>
        <PageTitle title="Who touched your memory."
          sub="Cortex records every read and write with the app that made it. Connect its feed once to see it here." />
        <Section label="Connect the access feed">
          <ol className="space-y-3 py-5 text-[15px]">
            <li className="grid grid-cols-[2rem_minmax(0,1fr)]"><span className="font-mono font-semibold text-accent">01</span>
              Copy your Cortex memory connector URL from claude.ai, Settings, Connectors.</li>
            <li className="grid grid-cols-[2rem_minmax(0,1fr)]"><span className="font-mono font-semibold text-accent">02</span>
              <span>Swap the <span className="font-mono">/mcp</span> at the end for <span className="font-mono">/access.json</span> and paste it below.</span></li>
          </ol>
          <FeedForm draft={draft} setDraft={setDraft} onSave={save} />
          <p className="mt-3 text-[13px] text-mute">It stays in this browser. The public gateway never sees where your memory lives.</p>
        </Section>
      </div>
    );
  }

  const max = Math.max(1, ...byClient.map((c) => c.read + c.write));
  const entries = (data?.entries || []).filter((e) => !client || e.client === client);
  const writes = (data?.entries || []).filter((e) => e.kind === "write").length;

  return (
    <div>
      <PageTitle title="Who touched your memory."
        sub={data ? `${byClient.length} ${byClient.length === 1 ? "app" : "apps"} in the last ${data.entries.length} calls, ${writes} of them writes. ${data.chain.intact ? `Log untampered, ${data.chain.checked} entries re-hashed.` : `Log chain broken at entry #${data.chain.broken_at}.`}` : null} />
      <ErrorNote error={error && new Error(`Couldn't read the access feed: ${error.message}`)} />

      {data && (
        <Section label="By app" aside={
          <span className="flex gap-4">
            {KINDS.map((k) => (
              <span key={k.key} className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: k.color }} />{k.label}</span>
            ))}
          </span>
        }>
          {byClient.length === 0 && <Empty>No access recorded yet.</Empty>}
          {byClient.map((c) => (
            <button key={c.client} onClick={() => setClient(client === c.client ? "" : c.client)} aria-pressed={client === c.client}
              title={`${c.read} reads, ${c.write} writes, ${c.memories.size} memories`}
              className={`grid w-full grid-cols-1 items-center gap-x-6 gap-y-2 border-b border-rule py-4 text-left transition sm:grid-cols-[12rem_minmax(0,1fr)_auto] ${client === c.client ? "bg-accent-wash" : "hover:bg-wash/60"}`}>
              <span className="font-display text-[18px] font-extrabold tracking-[-0.01em]">{c.client}</span>
              <span className="flex h-3 gap-[2px]">
                {KINDS.map((k) => c[k.key] > 0 && (
                  <span key={k.key} className="h-full first:rounded-l-sm last:rounded-r-sm" style={{ width: `${(c[k.key] / max) * 100}%`, background: k.color }} />
                ))}
              </span>
              <span className="whitespace-nowrap font-mono text-[12.5px] tabular-nums text-mute sm:text-right">
                {c.read} reads · {c.write} writes · {c.memories.size} memories
              </span>
            </button>
          ))}
        </Section>
      )}

      {data && (
        <div className="mb-3 mt-12 flex items-center justify-between">
          <h2 className="text-[15px] font-semibold text-mute">{client ? `Every call from ${client}` : "Every call"}</h2>
          {client && <Button variant="ghost" onClick={() => setClient("")}>Show all apps</Button>}
        </div>
      )}
      <div className="space-y-8">
        {groupByDay(entries).map((g) => (
          <Section key={g.day} label={g.label} aside={`${g.items.length}`}>
            {g.items.map((e) => <AccessRow key={e.id} e={e} />)}
          </Section>
        ))}
      </div>

      <details className="mt-12 border-t border-rule pt-4 text-[14px]">
        <summary className="cursor-pointer font-semibold text-mute hover:text-ink">Feed settings</summary>
        <div className="mt-3 max-w-2xl">
          <FeedForm draft={draft} setDraft={setDraft} onSave={save} onClear={() => { feedUrl.set(""); setUrl(""); setDraft(""); }} />
        </div>
      </details>
    </div>
  );
}

function AccessRow({ e }) {
  const [open, setOpen] = useState(false);
  const n = e.memory_ids.length;
  return (
    <button onClick={() => setOpen(!open)} aria-expanded={open}
      className="grid w-full grid-cols-[4.5rem_minmax(0,1fr)_auto] items-baseline gap-x-4 gap-y-1 border-b border-rule py-3 text-left transition hover:bg-wash/60 sm:grid-cols-[5rem_10rem_minmax(0,1fr)_auto]">
      <span className="font-mono text-[12px] tabular-nums text-mute">{fmtTime(e.ts)}</span>
      <span className="col-start-2 row-start-1 sm:col-start-2"><Who>{e.client}</Who></span>
      <span className="col-span-3 col-start-1 min-w-0 sm:col-span-1 sm:col-start-3 sm:row-start-1">
        <span className={`block text-[15px] ${open ? "break-words" : "truncate"}`}>
          <span className="font-mono text-[13px]">{e.tool}</span>
          {e.detail ? <span className="text-body"> · {e.detail}</span> : null}
        </span>
        <span className="block text-[13px] text-mute">{n ? `${n} ${n === 1 ? "memory" : "memories"}` : "no memories returned"}</span>
        {open && n > 0 && <span className="mt-1 block break-all font-mono text-[11px] text-mute">{e.memory_ids.join(" ")}</span>}
      </span>
      <span className="col-start-3 row-start-1 justify-self-end sm:col-start-4">
        <Badge tone={e.kind === "write" ? "warn" : "neutral"}>{e.kind === "write" ? "Write" : "Read"}</Badge>
      </span>
    </button>
  );
}

function FeedForm({ draft, setDraft, onSave, onClear }) {
  const valid = /^https:\/\/.+\/access\.json$/.test(draft.trim()) || /^http:\/\/localhost[:/]/.test(draft.trim());
  return (
    <form onSubmit={(e) => { e.preventDefault(); if (valid) onSave(); }} className="flex flex-wrap gap-2">
      <input value={draft} onChange={(e) => setDraft(e.target.value)} type="url" autoComplete="off" aria-label="Access feed URL"
        placeholder="https://…/<secret>/access.json" className={`${inputCls} min-w-0 flex-1 font-mono text-[13px]`} />
      <Button variant="primary" type="submit" disabled={!valid}>Save</Button>
      {onClear && <Button type="button" onClick={onClear}>Forget</Button>}
    </form>
  );
}

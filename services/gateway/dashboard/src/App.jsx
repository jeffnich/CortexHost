import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import Inbox from "./views/Inbox.jsx";
import Activity from "./views/Activity.jsx";
import PublicView from "./views/PublicView.jsx";
import Access from "./views/Access.jsx";
import { timeAgo } from "./ui.jsx";

const TABS = [
  { key: "inbox", label: "Inbox", icon: "M4 13h4l2 3h4l2-3h4M4 13l2-8h12l2 8v6H4z" },
  { key: "activity", label: "Activity", icon: "M3 12h4l3-8 4 16 3-8h4" },
  { key: "public", label: "Public view", short: "Public", icon: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zm10 3a3 3 0 100-6 3 3 0 000 6z" },
  { key: "access", label: "Access log", short: "Access", icon: "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z" },
];

function readTab() {
  const h = window.location.hash.replace("#", "");
  return TABS.some((t) => t.key === h) ? h : "inbox";
}

export default function App() {
  const [tab, setTab] = useState(readTab);
  const [overview, setOverview] = useState(null);
  const [checkedAt, setCheckedAt] = useState(null);
  const [error, setError] = useState(null);
  const [, tick] = useState(0);

  const refresh = useCallback(() => {
    api.overview()
      .then((o) => { setOverview(o); setCheckedAt(new Date().toISOString()); setError(null); })
      .catch(setError);
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 30000);
    const c = setInterval(() => tick((n) => n + 1), 15000);
    const onHash = () => setTab(readTab());
    window.addEventListener("hashchange", onHash);
    return () => { clearInterval(t); clearInterval(c); window.removeEventListener("hashchange", onHash); };
  }, [refresh]);

  const waiting = (overview?.pending || 0) + (overview?.take_drafts || 0);
  const go = (k) => { window.location.hash = k; setTab(k); window.scrollTo({ top: 0 }); };

  return (
    <div className="min-h-screen pb-24 md:pb-16">
      <header className="sticky top-0 z-30 border-b border-rule bg-paper/95 backdrop-blur">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-6 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <span className="flex items-center gap-2 text-ink" aria-label="Cortex">
              <CortexMark className="h-7 w-7" />
              <span className="font-display text-[21px] font-extrabold leading-none tracking-[-0.03em]">Cortex</span>
            </span>
            <span className="h-5 w-px bg-rule" aria-hidden />
            <span className="font-mono text-[12px] font-semibold uppercase tracking-[0.06em] text-mute">Owner</span>
          </div>
          <nav className="hidden items-center gap-7 md:flex">
            {TABS.map((t) => (
              <button key={t.key} onClick={() => go(t.key)} aria-current={tab === t.key ? "page" : undefined}
                className={`relative py-2 text-[15px] font-semibold transition ${tab === t.key ? "text-ink" : "text-mute hover:text-ink"}`}>
                {t.label}
                {t.key === "inbox" && waiting > 0 && (
                  <span className="ml-1.5 rounded-full bg-accent px-1.5 py-px font-mono text-[11px] text-white">{waiting}</span>
                )}
                {tab === t.key && <span className="absolute inset-x-0 -bottom-[13px] h-[2px] bg-accent" />}
              </button>
            ))}
          </nav>
          <Live overview={overview} checkedAt={checkedAt} error={error} />
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 pt-8 sm:px-6 sm:pt-12">
        {error && !overview && (
          <div className="mb-6 rounded-xl bg-no-bg px-4 py-3 text-[14px] text-no">Could not reach the gateway: {error.message}</div>
        )}
        {tab === "inbox" && <Inbox overview={overview} onChange={refresh} />}
        {tab === "activity" && <Activity overview={overview} />}
        {tab === "public" && <PublicView onChange={refresh} />}
        {tab === "access" && <Access />}
        {overview && <Integrity o={overview} />}
      </main>

      <nav className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-4 border-t border-rule bg-paper/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden">
        {TABS.map((t) => (
          <button key={t.key} onClick={() => go(t.key)} aria-current={tab === t.key ? "page" : undefined}
            className={`relative flex flex-col items-center gap-1 pb-2 pt-2.5 text-[11px] font-semibold ${tab === t.key ? "text-ink" : "text-mute"}`}>
            {tab === t.key && <span className="absolute inset-x-6 top-0 h-[2px] bg-accent" />}
            <svg viewBox="0 0 24 24" className="h-[22px] w-[22px]" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round"><path d={t.icon} /></svg>
            {t.short || t.label}
            {t.key === "inbox" && waiting > 0 && (
              <span className="absolute right-[24%] top-1.5 rounded-full bg-accent px-1.5 font-mono text-[10px] leading-4 text-white">{waiting}</span>
            )}
          </button>
        ))}
      </nav>
    </div>
  );
}

// One quiet line: is everything verifiably intact, and when was it checked.
function Live({ overview, checkedAt, error }) {
  if (!overview) return <span className="font-mono text-[12px] text-mute">connecting…</span>;
  const ok = overview.audit_chain.intact && overview.outbound_chain_intact && !error;
  return (
    <a href="#integrity" className="flex items-center gap-2 font-mono text-[12px] text-mute hover:text-ink">
      <span className={`h-2 w-2 rounded-full ${ok ? "bg-ok" : "bg-no"}`} aria-hidden />
      <span className="hidden sm:inline">{ok ? "Logs verified" : "Check failed"}</span>
      <span className="sm:hidden">{ok ? "OK" : "!"}</span>
      <span className="hidden lg:inline">· {timeAgo(checkedAt)}</span>
    </a>
  );
}

// The proof behind the green dot, at the foot of every screen.
function Integrity({ o }) {
  const a = o.audit_chain;
  const rows = [
    {
      ok: a.intact,
      what: "Audit log",
      say: a.intact ? `untampered, ${a.checked} entries re-hashed` : `chain broken at entry #${a.broken_at}`,
      note: a.legacy_rows ? `${a.legacy_rows} older entries predate chaining` : null,
    },
    {
      ok: o.outbound_chain_intact,
      what: "Outbound log",
      say: o.outbound_chain_intact ? "untampered" : "chain broken",
      note: o.outbound_enabled ? null : "outbound is off",
    },
    {
      ok: o.signed ? true : null,
      what: "Agent card",
      say: o.signed ? "signed, visitors can verify it's you" : "unsigned",
      note: o.signed ? null : "set GATEWAY_SIGNING_KEY",
    },
    {
      ok: o.triage_enabled ? true : null,
      what: "Triage agent",
      say: o.triage_enabled ? `connected, ${o.untriaged} waiting to be read` : "not set up",
    },
  ];
  return (
    <section id="integrity" className="mt-16 scroll-mt-20 border-t-[3px] border-ink pt-4">
      <h2 className="mb-3 text-[15px] font-semibold text-mute">Checked on every load</h2>
      <ul className="grid gap-x-8 gap-y-2 text-[14px] sm:grid-cols-2">
        {rows.map((r) => (
          <li key={r.what} className="flex items-baseline gap-2.5">
            <span aria-hidden className={`font-mono font-semibold ${r.ok === null ? "text-mute" : r.ok ? "text-ok" : "text-no"}`}>
              {r.ok === null ? "–" : r.ok ? "✓" : "✕"}
            </span>
            <span><span className="font-semibold">{r.what}</span> <span className="text-body">{r.say}</span>
              {r.note && <span className="text-mute"> · {r.note}</span>}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

// Cortex product mark: an open ring (the memory) around a red core (you).
function CortexMark({ className }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden>
      <path d="M26.2 9.5A12 12 0 1 0 26.2 22.5" fill="none" stroke="currentColor" strokeWidth="4.5" strokeLinecap="butt" />
      <circle cx="16" cy="16" r="4.2" fill="var(--red)" />
    </svg>
  );
}

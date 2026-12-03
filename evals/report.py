"""Run reports: report.json + report.md, deltas vs baseline and previous run, regression flags.

Layout under DATA_DIR/runs/:
  <YYYY-MM-DD_HHMM>/report.json, report.md
  BASELINE   name of the baseline run (written by the first run)
  LATEST     name of the newest run
"""

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from evals import config

SCHEMA_VERSION = 1

# metric path -> (eval whose fingerprint gates comparison, higher is better)
HEADLINE = {
    "retrieval.recall_at_5": ("retrieval", True),
    "retrieval.recall_at_10": ("retrieval", True),
    "retrieval.mrr": ("retrieval", True),
    "duplicates.rate_at_0.85": ("duplicates", False),
    "duplicates.rate_at_0.90": ("duplicates", False),
    "duplicates.rate_at_0.95": ("duplicates", False),
    "staleness.conflict_rate": ("staleness", False),
    "answer_delta.recall_win_rate": ("answer_delta", True),
    "answer_delta.recall_made_it_worse": ("answer_delta", False),
}
RECALL10 = "retrieval.recall_at_10"
DUP = f"duplicates.rate_at_{config.DUP_HEADLINE:.2f}"


def run_name(now: datetime | None = None) -> str:
    return (now or datetime.now(ZoneInfo(config.TZ))).strftime("%Y-%m-%d_%H%M")


def headline(evals: dict) -> dict:
    out = {}
    for path in HEADLINE:
        name, key = path.split(".", 1)
        val = (evals.get(name) or {}).get(key)
        if isinstance(val, (int, float)):
            out[path] = val
    return out


def _load(runs: Path, name: str | None) -> dict | None:
    if not name:
        return None
    p = runs / name / "report.json"
    return json.loads(p.read_text()) if p.exists() else None


def _pointer(runs: Path, which: str) -> str | None:
    p = runs / which
    return p.read_text().strip() if p.exists() else None


def compare(cur: dict, other: dict | None) -> dict:
    """Per-metric delta, or a not-comparable marker when that eval's fingerprint changed."""
    if not other:
        return {}
    out = {}
    for path, (name, _) in HEADLINE.items():
        if path not in cur["metrics"] or path not in other.get("metrics", {}):
            continue
        same = cur["fingerprint"].get(name) == other.get("fingerprint", {}).get(name)
        out[path] = round(cur["metrics"][path] - other["metrics"][path], 3) if same else "not comparable"
    return out


def regressions(deltas: dict) -> list[str]:
    hit = []
    for d in deltas.values():
        r10, dup = d.get(RECALL10), d.get(DUP)
        if isinstance(r10, (int, float)) and r10 < -config.REGRESSION_RECALL10_DROP and RECALL10 not in hit:
            hit.append(RECALL10)
        if isinstance(dup, (int, float)) and dup > config.REGRESSION_DUP_RISE and DUP not in hit:
            hit.append(DUP)
    return hit


def build(evals: dict, fingerprint: dict, meta: dict, runs: Path, name: str) -> dict:
    report = {
        "schema_version": SCHEMA_VERSION,
        "run": name,
        "created_at": meta.pop("created_at"),
        **meta,
        "fingerprint": fingerprint,
        "metrics": headline(evals),
    }
    baseline_name = _pointer(runs, "BASELINE")
    previous_name = _pointer(runs, "LATEST")
    baseline, previous = _load(runs, baseline_name), _load(runs, previous_name)
    report["baseline_run"] = baseline_name
    report["previous_run"] = previous_name
    report["deltas"] = {"baseline": compare(report, baseline), "previous": compare(report, previous)}
    report["comparable"] = all(v != "not comparable" for v in report["deltas"]["baseline"].values())
    report["regressed"] = regressions(report["deltas"])
    report["regression"] = bool(report["regressed"])
    report["evals"] = evals
    return report


def write(report: dict, runs: Path) -> Path:
    out = runs / report["run"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str))
    (out / "report.md").write_text(markdown(report))
    if not (runs / "BASELINE").exists():
        (runs / "BASELINE").write_text(report["run"] + "\n")
    (runs / "LATEST").write_text(report["run"] + "\n")
    return out


def _fmt_delta(v) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, str):
        return v
    return f"{v:+g}"


def markdown(r: dict) -> str:
    L = [f"# Cortex eval run {r['run']}", ""]
    status = "REGRESSION: " + ", ".join(r["regressed"]) if r["regression"] else "No regression flags."
    L += [f"**{status}**", "",
          f"Corpus: {r['corpus'].get('points')} points (Qdrant {r['corpus'].get('qdrant_version')}). "
          f"Harness {r['harness'].get('git_sha')}. Baseline: {r.get('baseline_run') or 'this run'}.", ""]
    L += ["| Metric | This run | vs baseline | vs previous |", "| --- | --- | --- | --- |"]
    for k, v in r["metrics"].items():
        L.append(f"| {k} | {v} | {_fmt_delta(r['deltas']['baseline'].get(k))} | "
                 f"{_fmt_delta(r['deltas']['previous'].get(k))} |")
    ev = r["evals"]

    if "retrieval" in ev:
        x = ev["retrieval"]
        L += ["", "## Retrieval", "",
              f"{x.get('n')} questions. Stale gold ids: {len(x.get('stale_gold_ids', []))}. "
              f"Skipped (all gold ids gone): {len(x.get('skipped_questions', []))}.", "",
              "| Source | n | R@5 | R@10 | MRR |", "| --- | --- | --- | --- | --- |"]
        for s, a in x.get("by_source", {}).items():
            L.append(f"| {s} | {a['n']} | {a.get('recall_at_5')} | {a.get('recall_at_10')} | {a.get('mrr')} |")
        L += ["", "| Type | n | R@5 | R@10 | MRR |", "| --- | --- | --- | --- | --- |"]
        for s, a in x.get("by_kind", {}).items():
            L.append(f"| {s} | {a['n']} | {a.get('recall_at_5')} | {a.get('recall_at_10')} | {a.get('mrr')} |")
        if x.get("misses"):
            L += ["", "Misses (not every answer group in the top 10):", ""]
            for m in x["misses"][:15]:
                L.append(f"- `{m['id']}` {m['question']} (ranks {m['ranks']})")

    if "duplicates" in ev:
        x = ev["duplicates"]
        L += ["", "## Duplicate rate", "",
              f"{x['window_points']} memories written in the last {x.get('window_days')} days.", "",
              "| Source | n | ≥0.85 | ≥0.90 | ≥0.95 |", "| --- | --- | --- | --- | --- |"]
        for s, a in x["by_source"].items():
            L.append(f"| {s} | {a['n']} | {a['rate_at_0.85']} | {a['rate_at_0.90']} | {a['rate_at_0.95']} |")
        L += ["", "| Client (server-stamped) | n | ≥0.85 | ≥0.90 | ≥0.95 |", "| --- | --- | --- | --- | --- |"]
        for s, a in x["by_client"].items():
            L.append(f"| {s} | {a['n']} | {a['rate_at_0.85']} | {a['rate_at_0.90']} | {a['rate_at_0.95']} |")
        L += ["", "Worst clusters (≥0.90):", ""]
        for i, c in enumerate(x["worst_clusters"], 1):
            L.append(f"{i}. {c['size']} memories, sources {c['sources']}")
            for s in c["samples"]:
                L.append(f"    - ({s['source']}) {s['text']}")

    if "staleness" in ev:
        x = ev["staleness"]
        L += ["", "## Staleness and contradictions", "",
              f"{x['judged']} of {x['candidate_pairs']} candidate pairs judged. Verdicts: {x['verdicts']}.", ""]
        for j in x["flagged"][:25]:
            L += [f"- **{j['verdict']}** ({j['subject']}, confidence {j['confidence']}, sim {j['similarity']})",
                  f"    - A [{j['a']['date']}, {j['a']['source']}] {j['a']['text'][:200]}",
                  f"    - B [{j['b']['date']}, {j['b']['source']}] {j['b']['text'][:200]}",
                  f"    - Suggested: {j['resolution']}"]

    if "answer_delta" in ev:
        x = ev["answer_delta"]
        L += ["", "## Answer delta", "",
              f"{x['questions']} questions. Recall wins {x['outcomes']['recall']}, "
              f"no-recall wins {x['outcomes']['plain']}, ties {x['outcomes']['tie']}. "
              f"Recall made it worse in {x['recall_made_it_worse']}.", ""]
        for w in x["worse_cases"]:
            L.append(f"- `{w['id']}` {w['question']}: outcome {w['outcome']}; "
                     f"wrong or stale from recall: {w['recall_wrong_or_stale'] or 'none flagged'}")

    L += ["", "## Judges and cost", ""]
    for k, v in r.get("fingerprint", {}).items():
        L.append(f"- {k}: `{json.dumps(v, sort_keys=True)}`")
    for k, v in r.get("usage", {}).items():
        L.append(f"- {k} usage: {v}")
    return "\n".join(L) + "\n"

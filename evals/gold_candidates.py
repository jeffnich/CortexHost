"""Draft gold candidates for Jeff to label. Never grades anything.

Samples real memories stratified by source and year, drafts one question per
memory, and pre-fills each answer group with near-identical paraphrases (>= 0.90)
that Jeff confirms or removes. Writes to DATA_DIR/candidates/.

  python -m evals.gold_candidates               # 50 retrieval + 20 answer-delta candidates
  python -m evals.gold_candidates --n 50 --answers 20 --seed 7
"""

import argparse
import json
import math
import random
from collections import defaultdict
from datetime import datetime, timezone

import yaml

from evals import config
from evals.cortex_read import QdrantReader
from evals.judge import LLM, load_prompt

DRAFT_MODEL = "claude-opus-5-5"

GOLD_SCHEMA = {
    "type": "object",
    "properties": {
        "usable": {"type": "boolean"},
        "question": {"type": "string"},
        "kind": {"type": "string", "enum": ["decision", "framework", "project_state", "preference", "fact", "other"]},
        "why": {"type": "string"},
    },
    "required": ["usable", "question", "kind", "why"],
    "additionalProperties": False,
}
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"usable": {"type": "boolean"}, "question": {"type": "string"}},
    "required": ["usable", "question"],
    "additionalProperties": False,
}


def _year(p) -> int | None:
    ts = (p.get("payload") or {}).get("created_at_ts")
    return datetime.fromtimestamp(ts, timezone.utc).year if ts else None


def eligible(points) -> list[dict]:
    out = []
    for p in points:
        pl = p.get("payload") or {}
        text = (pl.get("text") or "").strip()
        if pl.get("source") in config.GOLD_SKIP_SOURCES or pl.get("source") == "cortex-os":
            continue
        if 80 <= len(text) <= 1500 and _year(p):
            out.append(p)
    return out


def stratified(points: list[dict], n: int, rng: random.Random) -> list[dict]:
    """Round-robin across sources weighted by sqrt(size), spreading each source across years."""
    by_source = defaultdict(lambda: defaultdict(list))
    for p in points:
        by_source[p["payload"]["source"]][_year(p)].append(p)
    for years in by_source.values():
        for bucket in years.values():
            rng.shuffle(bucket)
    weights = {s: math.sqrt(sum(len(b) for b in ys.values())) for s, ys in by_source.items()}
    total = sum(weights.values())
    quota = {s: max(1, round(n * w / total)) for s, w in weights.items()}
    picked = []
    for s, q in quota.items():
        years = sorted(by_source[s])
        i = 0
        while q > 0 and any(by_source[s][y] for y in years):
            y = years[i % len(years)]
            if by_source[s][y]:
                picked.append(by_source[s][y].pop())
                q -= 1
            i += 1
    rng.shuffle(picked)
    return picked


def paraphrases(reader, pid) -> list[dict]:
    res = reader.neighbors([{"query": pid, "filter": reader.identity(), "limit": 6,
                             "score_threshold": config.CLUSTER_THRESHOLD}])[0]
    return [h for h in res if str(h["id"]) != str(pid)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--answers", type=int, default=20)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)

    rng = random.Random(args.seed)
    reader = QdrantReader()
    llm = LLM("anthropic", DRAFT_MODEL)
    print("scrolling corpus (payloads only) ...")
    pool = eligible(reader.scroll(reader.identity()))
    print(f"{len(pool)} eligible memories")

    system, prompt_sha = load_prompt("gold_question")
    draws = stratified(pool, int(args.n * 1.6), rng)
    used, cands = set(), []
    for p in draws:
        if len(cands) >= args.n:
            break
        pl = p["payload"]
        v = llm.json(system, f"Memory (source {pl['source']}, dated {_year(p)}):\n{pl['text']}", GOLD_SCHEMA, 800)
        if not v or not v["usable"]:
            continue
        used.add(str(p["id"]))
        paras = paraphrases(reader, p["id"])
        cands.append({
            "id": f"q{len(cands) + 1:03d}",
            "question": v["question"],
            "groups": [[str(p["id"])] + [str(h["id"]) for h in paras]],
            "why": v["why"],
            "kind": v["kind"],
            "source": pl["source"],
            "year": _year(p),
            "memory_text": pl["text"],
            "paraphrase_texts": {str(h["id"]): (h["payload"] or {}).get("text", "") for h in paras},
        })
        print(f"  {len(cands)}/{args.n}")

    a_system, a_sha = load_prompt("answer_question")
    recent_cut = datetime.now(timezone.utc).timestamp() - 365 * 86400
    work = [p for p in pool if p["payload"].get("created_at_ts", 0) >= recent_cut and str(p["id"]) not in used
            and p["payload"]["source"] in {"cortex-condenser", "claude-code", "claude-chat", "cowork", "mcp"}]
    rng.shuffle(work)
    answers = []
    for p in work:
        if len(answers) >= args.answers:
            break
        v = llm.json(a_system, f"Memory:\n{p['payload']['text']}", ANSWER_SCHEMA, 400)
        if v and v["usable"]:
            answers.append({"id": f"a{len(answers) + 1:03d}", "question": v["question"],
                            "seed_memory": str(p["id"]), "seed_text": p["payload"]["text"][:400]})

    out = config.DATA_DIR / "candidates"
    out.mkdir(parents=True, exist_ok=True)
    meta = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "seed": args.seed,
            "draft_model": DRAFT_MODEL, "prompts": {"gold_question": prompt_sha, "answer_question": a_sha},
            "pool": len(pool), "status": "DRAFT - not a gold set until Jeff labels it"}
    (out / "retrieval_candidates.yaml").write_text(yaml.safe_dump(cands, sort_keys=False, allow_unicode=True, width=100))
    (out / "answer_candidates.yaml").write_text(yaml.safe_dump(answers, sort_keys=False, allow_unicode=True, width=100))
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    print(f"wrote {len(cands)} retrieval and {len(answers)} answer candidates to {out}; usage {vars(llm.usage)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Eval 3: pairs of memories on the same subject that conflict or supersede.

Candidates come from the duplicate eval's neighbor lookups: similar enough to be
the same subject (0.80 to 0.97), dated at least a week apart. Only those pairs go
to the judge, capped per run, so cost stays flat as the corpus grows. Output is a
list of pairs with a suggested resolution; no data is changed.
"""

from collections import Counter
from datetime import datetime, timezone

from evals import config
from evals.judge import load_prompt

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["consistent", "superseded", "contradiction", "unrelated"]},
        "current": {"type": "string", "enum": ["A", "B", "both", "unknown"]},
        "subject": {"type": "string"},
        "conflict": {"type": "string"},
        "resolution": {"type": "string"},
        "confidence": {"type": "number"},
    },
    "required": ["verdict", "current", "subject", "conflict", "resolution", "confidence"],
    "additionalProperties": False,
}


def _ts(p: dict) -> float:
    pl = p.get("payload") or {}
    return pl.get("created_at_ts") or pl.get("updated_at_ts") or 0.0


def candidates(points: list[dict], neighbors: list[list[dict]]) -> list[dict]:
    lo, hi = config.STALE_BAND
    min_gap = config.STALE_MIN_GAP_DAYS * 86400
    seen, pairs = set(), []
    for p, nbrs in zip(points, neighbors):
        for n in nbrs:
            key = tuple(sorted((str(p["id"]), str(n["id"]))))
            if key in seen or not (lo <= n["score"] < hi):
                continue
            seen.add(key)
            srcs = {(x.get("payload") or {}).get("source") for x in (p, n)}
            if srcs & config.STALE_SKIP_SOURCES or abs(_ts(p) - _ts(n)) < min_gap:
                continue
            older, newer = sorted((p, n), key=_ts)
            pairs.append({"score": round(n["score"], 3), "a": older, "b": newer})
    pairs.sort(key=lambda x: -x["score"])
    return pairs[:config.STALE_MAX_PAIRS]


def _fmt(p: dict) -> dict:
    pl = p.get("payload") or {}
    return {
        "id": str(p["id"]), "source": pl.get("source"),
        "date": datetime.fromtimestamp(_ts(p), timezone.utc).date().isoformat() if _ts(p) else None,
        "text": pl.get("text") or "",
    }


def run(llm, points: list[dict], neighbors: list[list[dict]]) -> dict:
    system, _ = load_prompt("staleness")
    pairs = candidates(points, neighbors)
    judged = []
    for c in pairs:
        a, b = _fmt(c["a"]), _fmt(c["b"])
        user = (f"Memory A (dated {a['date']}, source {a['source']}):\n{a['text'][:2000]}\n\n"
                f"Memory B (dated {b['date']}, source {b['source']}):\n{b['text'][:2000]}")
        v = llm.json(system, user, SCHEMA, max_tokens=600)
        if v is None:
            continue
        judged.append({"similarity": c["score"], "a": a, "b": b, **v})
    verdicts = Counter(j["verdict"] for j in judged)
    flagged = sorted((j for j in judged if j["verdict"] in ("superseded", "contradiction")),
                     key=lambda j: (-j["confidence"], -j["similarity"]))
    for j in flagged:
        for side in ("a", "b"):
            j[side]["text"] = j[side]["text"][:config.SAMPLE_CHARS * 2]
    return {
        "candidate_pairs": len(pairs),
        "judged": len(judged),
        "verdicts": dict(verdicts),
        "conflict_rate": round(100 * len(flagged) / len(judged), 1) if judged else None,
        "flagged": flagged,
    }

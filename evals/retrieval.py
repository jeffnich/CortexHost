"""Eval 1: retrieval precision against Jeff's labeled gold set.

A gold item has one or more answer groups. A group is the set of memory ids that
say the same thing, so retrieving any paraphrase counts, and deleting one copy
later doesn't break the gold. Ids that no longer exist are reported as stale gold.
"""

from collections import defaultdict
from pathlib import Path

import yaml

from evals import config


def load_gold(path: Path) -> list[dict]:
    items = yaml.safe_load(path.read_text()) or []
    for it in items:
        it["groups"] = [[str(i) for i in g] for g in it["groups"]]
    return items


def score(gold: list[dict], results: list[list[dict]], existing: set[str], ks=config.RETRIEVAL_KS) -> dict:
    per_q, stale_ids, skipped = [], [], []
    for item, hits in zip(gold, results):
        groups = []
        for g in item["groups"]:
            alive = [i for i in g if i in existing]
            stale_ids.extend(i for i in g if i not in existing)
            if alive:
                groups.append(set(alive))
        if not groups:
            skipped.append(item["id"])
            continue
        ranked = [str(h.get("id")) for h in hits]
        first_rank = [next((r for r, mid in enumerate(ranked, 1) if mid in g), None) for g in groups]
        found = [r for r in first_rank if r is not None]
        row = {
            "id": item["id"], "question": item["question"],
            "source": item.get("source", "unknown"), "kind": item.get("kind", "other"),
            "mrr": 1.0 / min(found) if found else 0.0,
            "ranks": first_rank,
            "top3": [(h.get("text") or "")[:config.SAMPLE_CHARS] for h in hits[:3]],
        }
        for k in ks:
            row[f"recall_at_{k}"] = sum(1 for r in first_rank if r is not None and r <= k) / len(groups)
        per_q.append(row)

    def agg(rows):
        out = {"n": len(rows)}
        if rows:
            for k in ks:
                out[f"recall_at_{k}"] = round(100 * sum(r[f"recall_at_{k}"] for r in rows) / len(rows), 1)
            out["mrr"] = round(sum(r["mrr"] for r in rows) / len(rows), 3)
        return out

    by = {"source": defaultdict(list), "kind": defaultdict(list)}
    for r in per_q:
        by["source"][r["source"]].append(r)
        by["kind"][r["kind"]].append(r)
    misses = sorted((r for r in per_q if r[f"recall_at_{max(ks)}"] < 1), key=lambda r: r["mrr"])
    return {
        **agg(per_q),
        "by_source": {k: agg(v) for k, v in sorted(by["source"].items())},
        "by_kind": {k: agg(v) for k, v in sorted(by["kind"].items())},
        "stale_gold_ids": sorted(set(stale_ids)),
        "skipped_questions": skipped,
        "misses": misses,
    }


def run(reader, search, gold_path: Path) -> dict:
    gold = load_gold(gold_path)
    results = search.search_many([g["question"] for g in gold], config.RETRIEVAL_LIMIT)
    all_ids = sorted({i for g in gold for grp in g["groups"] for i in grp})
    existing = set(reader.retrieve(all_ids))
    return score(gold, results, existing)

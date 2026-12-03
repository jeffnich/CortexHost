"""Eval 2: duplicate rate among memories written in a rolling window.

For each point written in the window, find its nearest neighbor among points
written before it (stored vectors, no embedding calls). The share whose nearest
neighbor clears a threshold is the duplicate rate. "Written" is `updated_at_ts`,
the server's write time; `created_at_ts` can be back-dated.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from evals import config


def _writer(p: dict, key: str) -> str:
    return (p.get("payload") or {}).get(key) or "untagged"


def window_points(reader, days: int) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
    return list(reader.scroll(reader.identity({"key": "updated_at_ts", "range": {"gte": since}})))


def neighbor_queries(reader, points: list[dict]) -> list[dict]:
    queries = []
    for p in points:
        t = (p.get("payload") or {}).get("updated_at_ts")
        before = {"should": [{"key": "updated_at_ts", "range": {"lt": t}},
                             {"is_empty": {"key": "updated_at_ts"}}]}
        flt = reader.identity()
        flt["must"].append(before)
        queries.append({"query": p["id"], "filter": flt, "limit": config.NEIGHBORS,
                        "score_threshold": config.NEIGHBOR_FLOOR})
    return queries


class _UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        self.parent[self.find(a)] = self.find(b)


def score(points: list[dict], neighbors: list[list[dict]]) -> dict:
    """`neighbors[i]` are point i's earlier neighbors, best first."""
    thresholds = config.DUP_THRESHOLDS
    totals = Counter()
    hits = {t: Counter() for t in thresholds}
    by_client_totals, by_client_hits = Counter(), {t: Counter() for t in thresholds}
    uf, texts = _UnionFind(), {}

    for p, nbrs in zip(points, neighbors):
        src, cli = _writer(p, "source"), _writer(p, "client")
        totals[src] += 1
        by_client_totals[cli] += 1
        texts[str(p["id"])] = ((p.get("payload") or {}).get("text") or "", src)
        top = nbrs[0]["score"] if nbrs else 0.0
        for t in thresholds:
            if top >= t:
                hits[t][src] += 1
                by_client_hits[t][cli] += 1
        for n in nbrs:
            if n["score"] >= config.CLUSTER_THRESHOLD:
                uf.union(str(p["id"]), str(n["id"]))
                texts.setdefault(str(n["id"]), ((n.get("payload") or {}).get("text") or "",
                                                _writer(n, "source")))

    n = sum(totals.values())

    def rate(h, tot):
        return round(100 * h / tot, 1) if tot else None

    def table(tot_counter, hit_map):
        return {k: {"n": v, **{f"rate_at_{t:.2f}": rate(hit_map[t][k], v) for t in thresholds}}
                for k, v in tot_counter.most_common()}

    clusters = defaultdict(list)
    for mid in texts:
        if mid in uf.parent:
            clusters[uf.find(mid)].append(mid)
    worst = sorted((c for c in clusters.values() if len(c) > 1), key=len, reverse=True)[:config.TOP_CLUSTERS]
    return {
        "window_points": n,
        **{f"rate_at_{t:.2f}": rate(sum(hits[t].values()), n) for t in thresholds},
        "by_source": table(totals, hits),
        "by_client": table(by_client_totals, by_client_hits),
        "worst_clusters": [{
            "size": len(c),
            "sources": dict(Counter(texts[m][1] for m in c)),
            "samples": [{"id": m, "source": texts[m][1], "text": texts[m][0][:config.SAMPLE_CHARS]} for m in c[:3]],
        } for c in worst],
    }


def run(reader, days: int = config.WINDOW_DAYS) -> tuple[dict, list[dict], list[list[dict]]]:
    points = window_points(reader, days)
    neighbors = reader.neighbors(neighbor_queries(reader, points)) if points else []
    out = score(points, neighbors)
    out["window_days"] = days
    return out, points, neighbors

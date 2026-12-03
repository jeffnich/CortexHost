"""Metric math and safety rails, on fixtures. No network.

Run: make eval-test   (or python -m pytest -q evals/tests)
"""

import json

import pytest

from evals import answer_delta, config, duplicates, report, retrieval, staleness
from evals.cortex_read import QdrantReader, WriteRefused


def pt(pid, source="claude-code", client=None, text="t", created=0.0, updated=0.0):
    return {"id": pid, "payload": {"source": source, "client": client, "text": text,
                                   "created_at_ts": created, "updated_at_ts": updated}}


def nb(pid, score, **kw):
    return {**pt(pid, **kw), "score": score}


# --- read-only rail -------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("PUT", "/collections/memories/points"),
    ("POST", "/collections/memories/points/delete"),
    ("POST", "/collections/memories/points/payload"),
    ("PUT", "/collections/memories/index"),
    ("DELETE", "/collections/memories"),
    ("POST", "/collections/memories/snapshots"),
])
def test_reader_refuses_writes(method, path):
    r = QdrantReader(url="http://qdrant.invalid", key="k", scoped_user="t:u")
    with pytest.raises(WriteRefused):
        r._call(method, path, {})


# --- retrieval ------------------------------------------------------------

def test_retrieval_paraphrase_groups_and_stale_gold():
    gold = [
        {"id": "q1", "question": "a", "groups": [["m1", "m1b"]], "source": "s1", "kind": "decision"},
        {"id": "q2", "question": "b", "groups": [["m2"], ["m3"]], "source": "s2", "kind": "fact"},
        {"id": "q3", "question": "c", "groups": [["gone"]], "source": "s2", "kind": "fact"},
    ]
    results = [
        [{"id": "x"}, {"id": "m1b"}],                                  # paraphrase at rank 2
        [{"id": "m2"}] + [{"id": f"f{i}"} for i in range(5)] + [{"id": "m3"}],  # rank 1 and rank 7
        [{"id": "x"}],
    ]
    out = retrieval.score(gold, results, existing={"m1", "m1b", "m2", "m3"})
    assert out["n"] == 2
    assert out["skipped_questions"] == ["q3"]
    assert out["stale_gold_ids"] == ["gone"]
    assert out["recall_at_5"] == 75.0      # q1 1.0, q2 0.5
    assert out["recall_at_10"] == 100.0
    assert out["mrr"] == 0.75              # (1/2 + 1/1) / 2
    assert out["by_source"]["s2"]["recall_at_5"] == 50.0


# --- duplicates -----------------------------------------------------------

def test_duplicate_rates_by_source_and_clusters():
    points = [pt("a", "cortex-condenser", "cortex-condenser", "x1"),
              pt("b", "cortex-condenser", "cortex-condenser", "x2"),
              pt("c", "claude-chat", None, "x3"),
              pt("d", "claude-chat", None, "x4")]
    neighbors = [[nb("z", 0.96)], [nb("a", 0.91)], [nb("y", 0.86)], []]
    out = duplicates.score(points, neighbors)
    assert out["window_points"] == 4
    assert out["rate_at_0.85"] == 75.0
    assert out["rate_at_0.90"] == 50.0
    assert out["rate_at_0.95"] == 25.0
    assert out["by_source"]["cortex-condenser"]["rate_at_0.90"] == 100.0
    assert out["by_client"]["untagged"]["n"] == 2
    assert out["worst_clusters"][0]["size"] == 3   # z-a-b chained at >= 0.90


# --- staleness ------------------------------------------------------------

def test_staleness_candidates_band_gap_and_skip():
    day = 86400
    p = pt("p", created=100 * day)
    neighbors = [[nb("dup", 0.98, created=0),                          # duplicate, not a conflict
                  nb("close", 0.90, created=97 * day),                 # too close in time
                  nb("brief", 0.90, source="cortex-brief", created=0),  # dated snapshot source
                  nb("old", 0.88, created=10 * day),
                  nb("far", 0.70, created=0)]]                          # below the band
    c = staleness.candidates([p], neighbors)
    assert [(x["a"]["id"], x["b"]["id"]) for x in c] == [("old", "p")]  # older first


# --- answer delta ---------------------------------------------------------

def _v(winner, bad1=(), bad2=()):
    return {"winner": winner, "reason": "", "answer_1_wrong_or_stale": list(bad1),
            "answer_2_wrong_or_stale": list(bad2)}


def test_answer_delta_combines_both_orders():
    assert answer_delta.combine(_v("1"), _v("2"))["outcome"] == "recall"
    assert answer_delta.combine(_v("2"), _v("1"))["outcome"] == "plain"
    assert answer_delta.combine(_v("1"), _v("1"))["outcome"] == "tie"   # position bias -> tie
    out = answer_delta.combine(_v("1", bad1=["stale X"]), _v("2", bad2=["stale X"]))
    assert out["recall_wrong_or_stale"] == ["stale X"]


# --- reports --------------------------------------------------------------

def _rep(metrics, fp=None):
    return {"metrics": metrics, "fingerprint": fp or {"retrieval": {"g": 1}, "duplicates": {"w": 30}}}


def test_regression_flags_and_comparability(tmp_path):
    base = _rep({"retrieval.recall_at_10": 80.0, "duplicates.rate_at_0.90": 20.0})
    cur = _rep({"retrieval.recall_at_10": 74.0, "duplicates.rate_at_0.90": 26.0})
    d = report.compare(cur, base)
    assert d == {"retrieval.recall_at_10": -6.0, "duplicates.rate_at_0.90": 6.0}
    assert report.regressions({"baseline": d}) == ["retrieval.recall_at_10", "duplicates.rate_at_0.90"]
    changed_gold = _rep(cur["metrics"], {"retrieval": {"g": 2}, "duplicates": {"w": 30}})
    d2 = report.compare(changed_gold, base)
    assert d2["retrieval.recall_at_10"] == "not comparable"
    assert report.regressions({"baseline": d2}) == ["duplicates.rate_at_0.90"]


def test_first_run_becomes_baseline_and_report_contract(tmp_path):
    runs = tmp_path / "runs"
    evals = {"duplicates": {"rate_at_0.85": 1.0, "rate_at_0.90": 0.5, "rate_at_0.95": 0.0, "window_points": 2,
                            "window_days": 30, "by_source": {}, "by_client": {}, "worst_clusters": []}}
    meta = {"created_at": "2026-12-03T18:00:00+00:00", "harness": {"git_sha": "abc"},
            "corpus": {"points": 2, "qdrant_version": "1.18.2"}, "usage": {}}
    rep = report.build(evals, {"duplicates": {"w": 30}}, dict(meta), runs, "2026-12-03_1100")
    report.write(rep, runs)
    saved = json.loads((runs / "2026-12-03_1100" / "report.json").read_text())
    for key in ("schema_version", "created_at", "regression", "regressed", "comparable"):
        assert key in saved
    assert (runs / "BASELINE").read_text().strip() == "2026-12-03_1100"
    assert (runs / "LATEST").read_text().strip() == "2026-12-03_1100"

    rep2 = report.build(evals, {"duplicates": {"w": 30}}, dict(meta), runs, "2026-12-04_1100")
    assert rep2["baseline_run"] == "2026-12-03_1100"
    assert rep2["deltas"]["baseline"]["duplicates.rate_at_0.90"] == 0.0
    assert "Duplicate rate" in report.markdown(rep2)

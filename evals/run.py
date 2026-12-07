"""Run the Cortex evals: `python -m evals.run` (or `make eval`).

Reads production Cortex through the read-only Qdrant key and the live
search_memory tool. Writes runs/<YYYY-MM-DD_HHMM>/report.{json,md} under
CORTEX_EVALS_DATA. Never writes to Cortex.
"""

import argparse
import hashlib
import subprocess
import sys
from datetime import datetime, timezone

from evals import answer_delta, config, duplicates, report, retrieval, staleness
from evals.cortex_read import CortexSearch, QdrantReader
from evals.judge import LLM, judge_for, load_prompt

ALL = ("retrieval", "duplicates", "staleness", "answer_delta")


def _sha(path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.exists() else None


def _git_sha() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=config.REPO_ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", default=",".join(ALL), help=f"comma list from {ALL}")
    ap.add_argument("--window-days", type=int, default=config.WINDOW_DAYS)
    ap.add_argument("--judge", default=None, help="override the staleness judge: 'ollama' or 'anthropic:<model>'")
    ap.add_argument("--no-write", action="store_true", help="print the markdown report instead of saving it")
    args = ap.parse_args(argv)
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    unknown = set(only) - set(ALL)
    if unknown:
        ap.error(f"unknown evals: {sorted(unknown)}")

    gold_path = config.DATA_DIR / "gold" / "retrieval.yaml"
    questions_path = config.DATA_DIR / "gold" / "answer_questions.yaml"
    runs = config.DATA_DIR / "runs"

    reader = QdrantReader()
    search = CortexSearch() if {"retrieval", "answer_delta"} & set(only) else None
    started = datetime.now(timezone.utc)
    evals, fingerprint, usage = {}, {}, {}

    if "retrieval" in only:
        if not gold_path.exists():
            print(f"skip retrieval: no gold set at {gold_path}")
        else:
            print("retrieval ...")
            evals["retrieval"] = retrieval.run(reader, search, gold_path)
            fingerprint["retrieval"] = {"gold_sha": _sha(gold_path), "limit": config.RETRIEVAL_LIMIT}

    if {"duplicates", "staleness"} & set(only):
        print(f"duplicates: scanning {args.window_days}-day window ...")
        dup, points, neighbors = duplicates.run(reader, args.window_days)
        if "duplicates" in only:
            evals["duplicates"] = dup
            fingerprint["duplicates"] = {"window_days": args.window_days, "thresholds": list(config.DUP_THRESHOLDS)}
        if "staleness" in only:
            judge = judge_for("staleness", args.judge)
            print(f"staleness: judging with {judge.model} ...")
            evals["staleness"] = staleness.run(judge, points, neighbors)
            fingerprint["staleness"] = {**judge.describe(), "prompt": load_prompt("staleness")[1],
                                        "band": list(config.STALE_BAND), "max_pairs": config.STALE_MAX_PAIRS,
                                        "window_days": args.window_days}
            usage["staleness"] = vars(judge.usage)

    if "answer_delta" in only:
        if not questions_path.exists():
            print(f"skip answer_delta: no questions at {questions_path}")
        else:
            answerer, judge = LLM("anthropic", config.ANSWER_MODEL), judge_for("answer_delta")
            print(f"answer delta: {answerer.model} answers, {judge.model} judges ...")
            evals["answer_delta"] = answer_delta.run(answerer, judge, search, questions_path)
            fingerprint["answer_delta"] = {
                **judge.describe(), "answer_model": answerer.model, "questions_sha": _sha(questions_path),
                "prompts": [load_prompt("answer_generate")[1], load_prompt("answer_judge")[1]],
                "recall_k": config.RECALL_K, "reference_k": config.REFERENCE_K,
            }
            usage["answer_delta_answers"] = vars(answerer.usage)
            usage["answer_delta_judge"] = vars(judge.usage)

    meta = {
        "created_at": started.isoformat(timespec="seconds"),
        "duration_s": round((datetime.now(timezone.utc) - started).total_seconds()),
        "harness": {"git_sha": _git_sha()},
        "corpus": {"points": reader.point_count(), "qdrant_version": reader.server_version(),
                   "collection": config.COLLECTION},
        "usage": usage,
    }
    rep = report.build(evals, fingerprint, meta, runs, report.run_name())
    if args.no_write:
        print(report.markdown(rep))
    else:
        out = report.write(rep, runs)
        print(f"wrote {out}/report.md")
    if rep["regression"]:
        print("REGRESSION: " + ", ".join(rep["regressed"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

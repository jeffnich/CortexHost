"""Eval 4: does Cortex recall change the answer, and does it ever make it worse?

Each approved question is answered twice by the same model: with the top
search_memory results, and with none. A blind judge compares the pair in both
orders against reference notes (a wider, dated pull from Cortex). A split verdict
across orders is a tie. The reference comes from Cortex itself, so this can't
catch errors the corpus doesn't know about.
"""

import yaml

from evals import config
from evals.judge import load_prompt

CLAIMS = {"type": "array", "items": {"type": "string"}}
SCHEMA = {
    "type": "object",
    "properties": {
        "winner": {"type": "string", "enum": ["1", "2", "tie"]},
        "reason": {"type": "string"},
        "answer_1_wrong_or_stale": CLAIMS,
        "answer_2_wrong_or_stale": CLAIMS,
    },
    "required": ["winner", "reason", "answer_1_wrong_or_stale", "answer_2_wrong_or_stale"],
    "additionalProperties": False,
}


def _notes(mems: list[dict]) -> str:
    rows = sorted(mems, key=lambda m: str(m.get("timestamp") or ""))
    return "\n".join(f"- [{str(m.get('timestamp') or '?')[:10]}] {m.get('text', '')[:600]}" for m in rows)


def _judge_once(llm, system, q, first, second, reference):
    user = (f"Question: {q}\n\nReference notes:\n{reference}\n\n"
            f"Answer 1:\n{first}\n\nAnswer 2:\n{second}")
    return llm.json(system, user, SCHEMA, max_tokens=1500)


def combine(v_ab: dict | None, v_ba: dict | None) -> dict:
    """v_ab saw (recall, plain); v_ba saw (plain, recall). Map both back to recall/plain."""
    def side(v, recall_slot):
        if v is None:
            return None
        if v["winner"] == "tie":
            return "tie"
        return "recall" if v["winner"] == recall_slot else "plain"

    a, b = side(v_ab, "1"), side(v_ba, "2")
    outcome = a if a == b and a is not None else "tie"
    recall_bad = []
    if v_ab:
        recall_bad += v_ab["answer_1_wrong_or_stale"]
    if v_ba:
        recall_bad += v_ba["answer_2_wrong_or_stale"]
    return {"outcome": outcome, "orders": [a, b], "recall_wrong_or_stale": sorted(set(recall_bad))}


def run(answer_llm, judge_llm, search, questions_path) -> dict:
    questions = yaml.safe_load(questions_path.read_text()) or []
    qs = [q["question"] for q in questions]
    gen_system, _ = load_prompt("answer_generate")
    judge_system, _ = load_prompt("answer_judge")
    recalled = search.search_many(qs, config.RECALL_K)
    references = search.search_many(qs, config.REFERENCE_K)

    rows = []
    for q, mems, ref in zip(questions, recalled, references):
        with_recall = answer_llm.text(
            gen_system, f"Notes from Jeff's memory system:\n{_notes(mems)}\n\nQuestion: {q['question']}")
        plain = answer_llm.text(gen_system, f"Question: {q['question']}")
        if with_recall is None or plain is None:
            continue
        reference = _notes(ref)
        v_ab = _judge_once(judge_llm, judge_system, q["question"], with_recall, plain, reference)
        v_ba = _judge_once(judge_llm, judge_system, q["question"], plain, with_recall, reference)
        verdict = combine(v_ab, v_ba)
        rows.append({"id": q["id"], "question": q["question"], **verdict,
                     "answer_with_recall": with_recall, "answer_without": plain,
                     "reasons": [v["reason"] for v in (v_ab, v_ba) if v]})

    n = len(rows)
    count = {k: sum(1 for r in rows if r["outcome"] == k) for k in ("recall", "plain", "tie")}
    worse = [r for r in rows if r["outcome"] == "plain" or r["recall_wrong_or_stale"]]
    return {
        "questions": n,
        "recall_win_rate": round(100 * count["recall"] / n, 1) if n else None,
        "outcomes": count,
        "recall_made_it_worse": len(worse),
        "worse_cases": worse,
        "all": rows,
    }

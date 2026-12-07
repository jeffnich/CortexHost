# Cortex evals

Measures whether Cortex is getting better or worse. Four evals, one command, read-only
against production. Reports go to a private data directory, never into Cortex and
never into this public repo.

## Run it

```bash
pip install -r evals/requirements.txt
export CORTEX_EVALS_DATA=~/dev/cortex-evals-data         # private repo: gold sets + runs
export CORTEX_EVALS_QDRANT_URL=http://<host>:<port>      # Qdrant (private network, or a TCP proxy)
export CORTEX_EVALS_QDRANT_KEY=...                       # Qdrant's READ-ONLY key, never the admin key
export CORTEX_EVALS_MCP_URL=https://.../<secret>/mcp     # the Cortex MCP connector URL
export CORTEX_TENANT_ID=... CORTEX_USER_ID=...           # same identity scope as the MCP server
export ANTHROPIC_API_KEY=...                             # or `ant auth login`
make eval                      # all four
python -m evals.run --only duplicates,staleness           # a subset
python -m evals.run --only staleness --judge ollama       # local qwen3:8b judge (not comparable to the baseline)
make eval-test                 # metric math + the read-only rail, no network
```

Each run writes `runs/<YYYY-MM-DD_HHMM>/report.json` and `report.md` under
`CORTEX_EVALS_DATA`. The first run becomes the baseline (`runs/BASELINE`); `runs/LATEST`
names the newest. Every later run shows its change against both. Commit the data repo
after a run you want to keep.

## Why it can be trusted

- **Read-only twice over.** The harness only holds Qdrant's read-only API key, so the
  server refuses writes. The client also refuses any non-read endpoint before sending
  (`cortex_read.py`, tested in `tests/`). The MCP client only calls `search_memory`,
  tagged `?client=cortex-evals` so its reads are visible in the access log.
- **Jeff labels the gold set.** `gold_candidates.py` only drafts candidates. Nothing is
  graded until Jeff approves the labels.
- **Pinned judges.** Models live in `config.py` and prompts in `prompts/`. Every report
  records the judge, the prompt hashes, the gold-set hash, the harness commit, and the
  corpus size. If any of those change for an eval, its deltas say "not comparable"
  instead of showing a number that mixes two changes.

## The four evals

| Eval | What it measures | Headline metric |
| --- | --- | --- |
| Retrieval | Whether `search_memory` returns the memories Jeff says answer each gold question | recall@5, recall@10, MRR |
| Duplicate rate | Of the memories written in the last 30 days, the share whose nearest earlier memory is at or above the similarity threshold | rate at 0.85 / 0.90 / 0.95 |
| Staleness | Pairs on the same subject (similarity 0.80 to 0.97, a week or more apart) that the judge labels superseded or contradictory | conflict rate among judged pairs |
| Answer delta | For 20 questions, whether answering with Cortex recall beats answering without it, and when recall adds something wrong or stale | recall win rate, cases recall made worse |

**recall@k**: a gold question has one or more answer groups. A group is the set of memory
ids that say the same thing, so a paraphrase counts as a hit. recall@k is the share of
groups with at least one member in the top k results, averaged over questions, in points.

**MRR** (mean reciprocal rank): 1 divided by the rank of the first relevant result,
averaged. 1.0 means the right memory is always first. 0.5 means it's second on average.

**Duplicate rate**: "written" is the server's write time (`updated_at_ts`), because
`created_at_ts` can be back-dated. Broken down by `source` (the writer's own label) and
`client` (stamped by the server). Worst clusters are groups chained at 0.90 or higher.

**Staleness**: pairs from dated-snapshot sources (daily briefs, health, browsing) are
skipped, since a newer snapshot always "supersedes" an older one. At most 300 pairs a run
go to the judge. Output is a list of suggested resolutions. Nothing is changed.

**Answer delta**: the judge sees both answers blind, in both orders, with reference notes
pulled from Cortex. If the two orders disagree, the result is a tie. Because the reference
comes from Cortex, this eval can't catch errors the corpus itself doesn't know about.

**Regression flag**: recall@10 drops more than 5 points, or the duplicate rate at 0.90
rises more than 5 points, against the baseline or the previous run. `report.json` carries
`regression` (bool) and `regressed` (which metrics).

## Add gold questions

1. `make eval-candidates` drafts candidates into `candidates/` in the data dir.
2. Jeff approves, edits or rejects each one. For every approved item, the answer
   group lists the memory ids that answer it. Add paraphrase ids or remove wrong ones.
3. Approved items go in `gold/retrieval.yaml` (answer-delta questions in
   `gold/answer_questions.yaml`):

```yaml
- id: q051
  question: Where does the live Cortex MCP server deploy from?
  groups:
    - [<memory id>, <paraphrase id>]   # any one of these counts
  source: claude-code                  # source of the expected memory, for breakdowns
  kind: project_state                  # decision | framework | project_state | preference | fact | other
  why: The Nov 27 deploy note names the repo and branch.
```

Editing the gold set changes its hash, so the next run's retrieval delta reads "not
comparable". That's intended. To start a new baseline, write the run name into
`runs/BASELINE`.

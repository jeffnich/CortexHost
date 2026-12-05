#!/usr/bin/env python3
"""
Nightly catch-up for missed session captures.

The SessionEnd hook is the realtime path, but it can miss (host never fires
SessionEnd, payload transcript path invalid, machine asleep). This sweep walks
~/.claude/projects/*, applies the SAME allowlist gate as the hook, and runs the
worker for any transcript modified in the last N days. Spark-level content-hash
dedupe keys make re-processing idempotent, so overlap with the hook is safe.

The real cwd comes from the transcript itself, not from the project-dir slug:
reconstructing it as name.replace("-", "/") breaks on every space and hyphen
(e.g. "Robot Lab" -> "Robot/Lab", "gas-trader" -> "gas/trader"), which silently
dropped those projects from the backfill.

  python3 cortex_capture_sweep.py            # last 3 days
  python3 cortex_capture_sweep.py --days 30  # deeper catch-up
"""

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cortex_capture_hook import allowed, is_scheduled_task, log  # same gate, same audit log

PROJECTS = Path.home() / ".claude" / "projects"
QUEUE = Path.home() / ".cortex" / "capture" / "queue"
WORKER = Path(__file__).resolve().parent / "cortex_capture_worker.py"


def cwd_from_transcript(f):
    """The true working directory, read from the first transcript record that
    carries one. Robust to spaces/hyphens, unlike slug reconstruction."""
    try:
        with open(f, encoding="utf-8", errors="ignore") as fh:
            for _ in range(200):  # cwd is in the opening records; don't scan huge files
                line = fh.readline()
                if not line:
                    break
                try:
                    c = json.loads(line).get("cwd")
                except Exception:
                    continue
                if c:
                    return c
    except Exception:
        pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=3.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--include-scheduled", action="store_true",
                    help="also sweep scheduled/cron runs (default: skip them, matching the live hook gate)")
    args = ap.parse_args()
    cutoff = time.time() - args.days * 86400
    ran = 0
    counts = {}  # project -> captured count (dry-run visibility)
    skipped_scheduled = 0
    for proj_dir in sorted(PROJECTS.glob("*")):
        if not proj_dir.is_dir():
            continue
        jsonls = sorted(proj_dir.glob("*.jsonl"))
        if not jsonls:
            continue
        cwd = None
        for f in jsonls:
            cwd = cwd_from_transcript(f)
            if cwd:
                break
        if not cwd or not allowed(cwd):
            continue
        project = Path(cwd).name
        for f in jsonls:
            if f.stat().st_mtime < cutoff:
                continue
            if not args.include_scheduled and is_scheduled_task(f):
                skipped_scheduled += 1
                continue
            sid = f.stem
            job = {"session_id": sid, "transcript_path": str(f), "cwd": cwd,
                   "project": project, "reason": "sweep",
                   "queued_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            counts[project] = counts.get(project, 0) + 1
            if args.dry_run:
                print(f"would sweep: {project}/{sid} ({f.stat().st_size // 1024}KB)")
                continue
            QUEUE.mkdir(parents=True, exist_ok=True)
            jp = QUEUE / f"{sid}.json"
            jp.write_text(json.dumps(job))
            log(sid, project, "allow", "sweep-run")
            subprocess.run([sys.executable, str(WORKER), str(jp)], timeout=1800)
            ran += 1
    print("\nper-project:")
    for p, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {n:4}  {p}")
    verb = "would capture" if args.dry_run else "processed"
    print(f"sweep {('dry-run' if args.dry_run else 'complete')}: {verb} {sum(counts.values())} session(s)"
          + (f"; skipped {skipped_scheduled} scheduled-task run(s)" if not args.include_scheduled else ""))


if __name__ == "__main__":
    main()

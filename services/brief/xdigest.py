#!/usr/bin/env python3
"""
Daily X digest: what the owner's lane on X talked about in the last day.

Runs inside the brief service, just before the morning brief, so the digest lands
in Cortex (source=x-digest, dedupe_key=x-digest:YYYY-MM-DD). The brief shows it as
its own "On X" section, kept out of the synthesis of what the owner did. No new
channel, no notifications.

Data source: xAI's X Search tool via the Responses API. Billed per post fetched
($5 / 1k posts, Nov 2026), so every call is turn-capped and the run logs
x_posts_fetched. Set a hard monthly limit in the xAI console as the real backstop.

Env:
  XAI_API_KEY          required; without it the digest is skipped
  XDIGEST_HANDLES      comma list of handles to watch (no @), batched 20 per call
  XDIGEST_TOPICS       free-text lane description for the topic search
  XDIGEST_MODEL        default grok-4.7 (the model the X Search docs show)
  XDIGEST_MAX_TURNS    tool turns per call, default 2
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone

import requests

import brief  # reuses Qdrant + embedding config and _embed/_store helpers

XAI_URL = "https://api.x.ai/v1/responses"
XAI_KEY = os.getenv("XAI_API_KEY", "")
MODEL = os.getenv("XDIGEST_MODEL", "grok-4.7")
MAX_TURNS = int(os.getenv("XDIGEST_MAX_TURNS", "2"))
DEFAULT_HANDLES = "simonw,karpathy,swyx,hwchase17,HamelHusain,emollick,sh_reya,lennysan"
HANDLES = [h.strip().lstrip("@") for h in os.getenv("XDIGEST_HANDLES", DEFAULT_HANDLES).split(",") if h.strip()]
TOPICS = os.getenv(
    "XDIGEST_TOPICS",
    "AI agents, agent memory and personal context, MCP, agent-to-agent protocols, "
    "context engineering, AI-native product building",
)
OWNER = os.getenv("CORTEX_USER_NAME", "the owner")
OWNER_CTX = os.getenv("CORTEX_USER_CONTEXT", "")
POST_PRICE = 0.005  # USD per post fetched

SCAN_PROMPT = (
    "Search X for posts from {scope} published between {start} and {end} (UTC) about: {topics}. "
    "Skip giveaways, ads, engagement bait and pure retweets. "
    "Return STRICT JSON only, no prose: "
    '{{"themes": [{{"theme": "short name", "summary": "1-2 sentences on what people are actually saying", '
    '"handles": ["who drove it"]}}], '
    '"posts": [{{"handle": "author", "url": "https://x.com/...", "text": "the post, trimmed to 280 chars", '
    '"why": "why it matters", "replyable": true}}]}}. '
    "At most 5 themes and 8 posts. Use real post URLs from your search results only. "
    "replyable=true only for a post where a thoughtful builder could add something real."
)

SYNTH_SYS = (
    "You write {owner}'s daily X digest. {ctx}Direct, concrete, no filler, no em dashes. "
    "You get raw scan results from several X searches over the last day. Merge duplicates, "
    "drop anything off-lane or low-signal, and say so in one line if the day was quiet. "
    "Return STRICT JSON only: "
    '{{"headline": "one specific sentence on what the lane talked about", '
    '"themes": [{{"theme": "...", "summary": "1-2 sentences", "handles": ["..."]}}], '
    '"reply_worthy": [{{"handle": "...", "url": "...", "gist": "what they said", '
    '"angle": "the specific thing {owner} could add, from his own work"}}]}}. '
    "At most 5 themes and 5 reply_worthy posts. Only include URLs that appear in the scan results."
)


def _call(body: dict) -> dict:
    r = requests.post(
        XAI_URL,
        headers={"Authorization": f"Bearer {XAI_KEY}", "Content-Type": "application/json"},
        json=body,
        timeout=180,
    )
    r.raise_for_status()
    return r.json()


def _text(resp: dict) -> str:
    if resp.get("output_text"):
        return resp["output_text"]
    parts = []
    for item in resp.get("output", []) or []:
        if item.get("type") == "message":
            for c in item.get("content", []) or []:
                if c.get("type") in ("output_text", "text") and c.get("text"):
                    parts.append(c["text"])
    return "\n".join(parts)


def _json(text: str) -> dict:
    """Models sometimes wrap JSON in fences or prose; take the outermost object."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


def _posts_fetched(resp: dict) -> int:
    d = (resp.get("usage") or {}).get("server_side_tool_usage_details") or {}
    return int(d.get("x_posts_fetched") or 0)


def scan(scope: str, tool: dict, start: str, end: str) -> tuple[dict, int]:
    prompt = SCAN_PROMPT.format(scope=scope, start=start, end=end, topics=TOPICS)
    resp = _call({
        "model": MODEL,
        "input": [{"role": "user", "content": prompt}],
        "tools": [tool],
        "max_turns": MAX_TURNS,
    })
    return _json(_text(resp)), _posts_fetched(resp)


def synthesize(scans: list[dict]) -> dict:
    sys = SYNTH_SYS.format(owner=OWNER, ctx=(OWNER_CTX.strip() + " ") if OWNER_CTX.strip() else "")
    resp = _call({
        "model": MODEL,
        "input": [
            {"role": "system", "content": sys},
            {"role": "user", "content": json.dumps(scans)[:60000]},
        ],
    })
    return _json(_text(resp))


def _digest_text(d: dict, date_str: str, fetched: int) -> str:
    lines = [f"X digest {date_str}: {d.get('headline', '').strip()}"]
    themes = d.get("themes") or []
    if themes:
        lines.append("Themes:")
        for t in themes:
            who = ", ".join("@" + h.lstrip("@") for h in (t.get("handles") or [])[:4])
            lines.append(f"- {t.get('theme', '')}: {t.get('summary', '')}" + (f" ({who})" if who else ""))
    reply = d.get("reply_worthy") or []
    if reply:
        lines.append("Worth replying to:")
        for p in reply:
            lines.append(f"- Reply to @{p.get('handle', '').lstrip('@')}: {p.get('gist', '')} Your angle: {p.get('angle', '')} {p.get('url', '')}")
    lines.append(f"({fetched} posts scanned)")
    return "\n".join(lines)


def already_ran(date_str: str) -> bool:
    mid = brief.uuid.uuid5(brief.uuid.NAMESPACE_URL, "cortex:x-digest:" + date_str)
    r = requests.get(f"{brief.QDRANT}/collections/{brief.COLL}/points/{mid}", headers=brief.HDR, timeout=30)
    return r.status_code == 200 and bool((r.json() or {}).get("result"))


def generate(force: bool = False):
    """Scan X for the last UTC day, synthesize, store to Cortex. Returns (date, digest) or None."""
    if not XAI_KEY:
        print("x digest skipped: XAI_API_KEY not set", flush=True)
        return None
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    end = (now + timedelta(days=1)).strftime("%Y-%m-%d")  # to_date is exclusive
    date_str = now.strftime("%Y-%m-%d")
    if not force and already_ran(date_str):
        print(f"x digest {date_str} already stored", flush=True)
        return None

    scans, fetched = [], 0
    for i in range(0, len(HANDLES), 20):
        batch = HANDLES[i:i + 20]
        tool = {"type": "x_search", "allowed_x_handles": batch, "from_date": start, "to_date": end}
        res, n = scan("these accounts: " + ", ".join("@" + h for h in batch), tool, start, end)
        scans.append({"scope": "follows", **res})
        fetched += n
    tool = {"type": "x_search", "excluded_x_handles": HANDLES[:20], "from_date": start, "to_date": end}
    res, n = scan("anyone (high-signal builders and researchers, not influencers)", tool, start, end)
    scans.append({"scope": "lane", **res})
    fetched += n

    digest = synthesize(scans)
    if not digest.get("headline"):
        print("x digest: empty synthesis, nothing stored", flush=True)
        return None
    text = _digest_text(digest, date_str, fetched)
    brief.store_memory_text(
        text, dkey="x-digest:" + date_str, source="x-digest", tags=["x", "x-digest", "social"], when=now,
        meta={"date": date_str, "digest": digest, "posts_fetched": fetched},
    )
    print(f"x digest stored {date_str}: {fetched} posts (~${fetched * POST_PRICE:.2f}) :: "
          f"{digest.get('headline', '')[:90]}", flush=True)
    return date_str, digest


if __name__ == "__main__":
    import sys
    out = generate(force="--force" in sys.argv)
    print(json.dumps(out, indent=2, default=str))

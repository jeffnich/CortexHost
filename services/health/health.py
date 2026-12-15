#!/usr/bin/env python3
"""
Server-side Cortex health check. Runs as a Railway cron job next to the brain,
so it keeps watching even when the capture machine is asleep or off.

Checks:
  brief      the brief page shows a date from the last 3 days
  freshness  each expected-active source stored something inside its window

On any warning it stores one cortex-health alert memory (dedupe key
health-server:YYYY-MM-DD) so it surfaces in the next brief. Machine-local
checks (launchd jobs, local logs, local state files) stay on the machine.

Env:
  CORTEX_MCP_URL     streamable-HTTP MCP endpoint (required)
  CORTEX_BRIEF_URL   brief page to check for freshness (optional)
  HEALTH_SOURCES     source:days pairs, e.g. "claude-code:7,obsidian:21"
"""

import asyncio
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

MCP_URL = os.environ.get("CORTEX_MCP_URL", "")
BRIEF_URL = os.environ.get("CORTEX_BRIEF_URL", "")
SOURCES = os.environ.get("HEALTH_SOURCES", "claude-code:7,cortex-brief:2")


def windows():
    out = {}
    for pair in SOURCES.split(","):
        if ":" in pair:
            src, days = pair.rsplit(":", 1)
            out[src.strip()] = int(days)
    return out


def chk_brief():
    if not BRIEF_URL:
        return ("ok", "brief check skipped (CORTEX_BRIEF_URL not set)")
    try:
        req = urllib.request.Request(BRIEF_URL, headers={"User-Agent": "cortex-health/1.0"})
        body = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "replace")
    except Exception as e:
        return ("warn", f"brief unreachable: {type(e).__name__}")
    now = datetime.now(timezone.utc)
    fresh = any((now - timedelta(days=d)).strftime("%Y-%m-%d") in body for d in range(3))
    return ("ok", "brief fresh (last 3d)") if fresh else ("warn", "brief stale: no recent date")


def _parse(res):
    txt = res.content[0].text if res.content else "{}"
    data = json.loads(txt)
    if isinstance(data, dict) and isinstance(data.get("result"), str):
        data = json.loads(data["result"])
    return data


async def run():
    checks = {"brief": chk_brief()}
    async with streamablehttp_client(MCP_URL) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            dark = []
            try:
                for src, days in windows().items():
                    res = await s.call_tool("recent_memories", {"days": days, "limit": 1, "source": src})
                    if int(_parse(res).get("count", 0)) == 0:
                        dark.append(f"{src} ({days}d)")
                checks["freshness"] = (("warn", "dark sources: " + ", ".join(dark)) if dark
                                       else ("ok", "all expected sources fresh"))
            except Exception as e:
                checks["freshness"] = ("warn", f"freshness probe failed: {type(e).__name__}")

            warns = [k for k, (st, _) in checks.items() if st != "ok"]
            report = {"ts": datetime.now(timezone.utc).isoformat(),
                      "status": "warn" if warns else "ok",
                      "checks": {k: {"status": st, "detail": d} for k, (st, d) in checks.items()}}
            print(json.dumps(report), flush=True)

            if warns:
                day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                msg = f"Cortex server health alert ({day}): " + "; ".join(
                    f"{k} -> {checks[k][1]}" for k in warns)
                res = await s.call_tool("store_memory", {
                    "text": msg, "type": "health", "source": "cortex-health",
                    "tags": ["cortex-health", "alert", "server"],
                    "dedupe_key": "health-server:" + day})
                print("alert stored: " + (res.content[0].text if res.content else ""), flush=True)
    return report


def main():
    if not MCP_URL:
        print("CORTEX_MCP_URL not set", file=sys.stderr)
        sys.exit(2)
    asyncio.run(run())


if __name__ == "__main__":
    main()

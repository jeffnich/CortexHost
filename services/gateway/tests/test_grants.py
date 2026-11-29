"""Context grants: slices, grant lifecycle, and the grant tier over real HTTP.

Run: cd services/gateway && python -m pytest -q tests/test_grants.py
"""

import asyncio
import json
import sqlite3
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_gateway import SECRET, _free_port, call, make_gateway, tool_names  # noqa: E402

SLICE = """# Gateway background

## What it is
A public front door for other people's agents, in front of a private memory store.

## Why no corpus access
The gateway holds no Qdrant or model credentials, so nothing a caller types can reach raw memory.

## Current status
Deployed, signed agent card, outbound ask_agent on an allowlist.
"""

GRANT_TOOLS = {"publish_slice", "list_published_slices", "preview_slice", "create_grant", "list_grants",
               "revoke_grant", "extend_grant", "grant_activity"}


def gw_on(tmp_path, **kw):
    return make_gateway(tmp_path, grants_enabled=True, **kw)


def publish(gw, slug="gateway-background", md=SLICE):
    return call(gw.owner, "publish_slice", slug=slug, title="Gateway background", markdown=md,
                source_ids=["mem-1", "mem-2"])


def grant(gw, **kw):
    out = call(gw.owner, "create_grant", grantee=kw.pop("grantee", "Sam"),
               slices=kw.pop("slices", ["gateway-background"]), **kw)
    assert out["ok"], out
    return out["grant"], out["connector_url"].split("/g/")[1].split("/mcp")[0]


# ---- flag and tier separation -------------------------------------------------

def test_off_by_default_adds_nothing(tmp_path):
    gw = make_gateway(tmp_path)
    assert gw.grant is None
    assert not GRANT_TOOLS & tool_names(gw.owner)
    assert not any("/g/" in getattr(r, "path", "") for r in gw.app().routes)


def test_on_adds_owner_tools_and_nothing_public_or_triage(tmp_path):
    gw = gw_on(tmp_path, triage_secret="t" * 32)
    assert GRANT_TOOLS <= tool_names(gw.owner)
    assert not GRANT_TOOLS & tool_names(gw.public)
    assert not GRANT_TOOLS & tool_names(gw.triage)
    assert tool_names(gw.grant) == {"list_slices", "read_slice", "ask_slice", "leave_message"}


# ---- slices ------------------------------------------------------------------

def test_publish_versions_and_hashes_sources(tmp_path):
    gw = gw_on(tmp_path)
    first = publish(gw)
    assert first["ok"] and first["versions"] == 1 and first["sources"] == 2
    assert first["sections"] == ["What it is", "Why no corpus access", "Current status"]
    assert publish(gw, md=SLICE + "\n## Next\nGrants.\n")["versions"] == 2
    assert "## Next" in call(gw.owner, "preview_slice", slug="gateway-background")["slice"]["body"]
    raw = sqlite3.connect(gw.cfg.db_path).execute("SELECT source_hashes_json FROM slices").fetchall()
    assert all("mem-1" not in r[0] for r in raw)


@pytest.mark.parametrize("slug,md,err", [
    ("Bad Slug", SLICE, "slug"),
    ("ok-slug", "", "empty"),
    ("ok-slug", "word " * 4001, "cap"),
    ("ok-slug", "".join(f"## S{i}\nx\n" for i in range(21)), "sections"),
])
def test_publish_rejects_bad_slices(tmp_path, slug, md, err):
    out = call(gw_on(tmp_path).owner, "publish_slice", slug=slug, title="t", markdown=md)
    assert not out["ok"] and err in out["detail"]


# ---- grant lifecycle -----------------------------------------------------------

def test_create_grant_needs_published_slices_and_sane_days(tmp_path):
    gw = gw_on(tmp_path)
    assert "not published" in call(gw.owner, "create_grant", grantee="Sam", slices=["nope"])["detail"]
    publish(gw)
    assert "days" in call(gw.owner, "create_grant", grantee="Sam", slices=["gateway-background"], days=91)["detail"]


def test_token_never_stored_or_logged(tmp_path):
    gw = gw_on(tmp_path)
    publish(gw)
    g, token = grant(gw)
    db = sqlite3.connect(gw.cfg.db_path)
    dump = "\n".join(db.iterdump())
    assert token not in dump
    assert g["status"] == "active" and g["expires_at"] > g["created_at"]


def test_revoke_and_extend(tmp_path):
    gw = gw_on(tmp_path)
    publish(gw)
    g, token = grant(gw, days=3)
    ext = call(gw.owner, "extend_grant", grant_id=g["grant_id"], days=7)["grant"]
    assert ext["expires_at"] > g["expires_at"]
    assert call(gw.owner, "revoke_grant", grant_id=g["grant_id"])["grant"]["status"] == "revoked"
    assert gw.store.grant_for_token(token)["status"] == "revoked"
    assert "revoked" in call(gw.owner, "extend_grant", grant_id=g["grant_id"], days=7)["detail"]


def test_read_cap_is_atomic(tmp_path):
    gw = gw_on(tmp_path)
    publish(gw)
    g, _ = grant(gw, max_reads=2)
    assert gw.store.take_grant_read(g["grant_id"]) and gw.store.take_grant_read(g["grant_id"])
    assert not gw.store.take_grant_read(g["grant_id"])
    assert gw.store.get_grant(g["grant_id"])["status"] == "used_up"


def test_expired_grant_is_inactive(tmp_path):
    gw = gw_on(tmp_path)
    publish(gw)
    g, token = grant(gw)
    sqlite3.connect(gw.cfg.db_path, isolation_level=None).execute(
        "UPDATE grants SET expires_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (g["grant_id"],))
    assert gw.store.grant_for_token(token)["status"] == "expired"
    assert not gw.store.take_grant_read(g["grant_id"])


# ---- over real HTTP, as the grantee's agent ------------------------------------

@pytest.fixture
def live(tmp_path):
    gw = gw_on(tmp_path)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(gw.app(), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield gw, f"http://127.0.0.1:{port}"
    server.should_exit = True
    th.join(5)


async def _session(url, steps):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client  # noqa: deprecated alias, works on all 1.x

    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as s:
            await s.initialize()
            out = {"tools": {t.name for t in (await s.list_tools()).tools}}
            for i, (name, args) in enumerate(steps):
                res = await s.call_tool(name, args)
                out[i] = json.loads(res.content[0].text)
            return out


def test_grantee_round_trip_then_revoke(live):
    gw, base = live
    publish(gw)
    g, token = grant(gw)
    url = f"{base}/g/{token}/mcp"

    out = asyncio.run(_session(url, [
        ("list_slices", {}),
        ("read_slice", {"slice": "gateway-background", "section": "Current status"}),
        ("ask_slice", {"question": "why can't callers reach raw memory credentials"}),
        ("read_slice", {"slice": "someone-elses"}),
        ("leave_message", {"subject": "question", "message": "can we talk about the allowlist?"}),
    ]))
    assert out["tools"] == {"list_slices", "read_slice", "ask_slice", "leave_message"}
    assert out[0]["slices"][0]["sections"][0] == "What it is"
    text = out[1]["text"]
    assert "allowlist" in text and "What it is" not in text and g["canary"] in text
    assert out[2]["matches"][0]["text"].startswith("## Why no corpus access")
    assert not out[3]["ok"] and "no slice" in out[3]["detail"]
    assert out[4]["ok"]

    msg = gw.store.list_requests("pending")[0]
    assert msg["client"] == f"grant:{g['grant_id']}" and msg["untrusted"]["from_name"] == "Sam"

    acts = call(gw.owner, "grant_activity", grant_id=g["grant_id"])
    tools = [c["tool"] for c in acts["calls"]]
    assert tools.count("read_slice") == 2 and "ask_slice" in tools
    assert acts["grant"]["reads"] == 2  # one read_slice + one ask_slice; the bad slice name cost nothing
    asked = next(c for c in acts["calls"] if c["tool"] == "ask_slice")
    assert "raw memory" in asked["untrusted"]["question"]

    call(gw.owner, "revoke_grant", grant_id=g["grant_id"])
    assert httpx.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                      headers={"Accept": "application/json, text/event-stream"}).status_code == 404


def test_unknown_token_is_plain_404(live):
    _, base = live
    r = httpx.post(f"{base}/g/not-a-real-token/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                   headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 404 and r.json() == {"error": "not_found"}


def test_author_comments_are_stripped_before_publish(tmp_path):
    gw = gw_on(tmp_path)
    publish(gw, md="<!-- note to self: skip the deadline -->\n" + SLICE)
    body = call(gw.owner, "preview_slice", slug="gateway-background")["slice"]["body"]
    assert "deadline" not in body and body.startswith("# Gateway background")

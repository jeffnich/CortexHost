"""Browsing rollup: an uploaded day of Chrome visits becomes one keyed memory.

Run: cd services/mcp && python -m pytest -q
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SECRET = "mcp-secret-for-tests-0123456789"  # gitleaks:allow (test fixture)


@pytest.fixture()
def srv(tmp_path, monkeypatch):
    for k, v in {"QDRANT_URL": "http://qdrant.invalid", "CORTEX_TENANT_ID": "t", "CORTEX_USER_ID": "u",
                 "OPENAI_API_KEY": "sk-test", "CORTEX_ACCESS_DB": str(tmp_path / "access.db")}.items():
        monkeypatch.setenv(k, v)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.modules.pop("server", None)
    import server  # noqa: PLC0415

    puts = []

    def fake_q(method, path, body=None):
        if method == "PUT":
            puts.append(body)
        return {"result": []}

    def fake_chat(**kw):
        content = json.dumps({"summary": "Mostly deploy work.", "topics": ["Railway deploys", "Candle chemistry"]})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    monkeypatch.setattr(server, "_q", fake_q)
    monkeypatch.setattr(server, "_embed", lambda text: [0.0])
    monkeypatch.setattr(server, "_access", None)
    monkeypatch.setattr(server._openai.chat.completions, "create", fake_chat)
    server.register_browsing_route(SECRET)
    server.puts = puts
    yield server
    sys.path.pop(0)


def _client(server):
    from starlette.testclient import TestClient  # noqa: PLC0415

    return TestClient(server.mcp.streamable_http_app())


BODY = {
    "source": "chrome-history",
    "day": "2026-11-29",
    "profiles": ["Default"],
    "visits": [
        {"domain": "railway.com", "title": "Deployments", "hour": 9},
        {"domain": "railway.com", "title": "Deployments", "hour": 10},
        {"domain": "etsy.com", "title": "Soy candles", "hour": 14},
    ],
    "searches": ["terpene linalool"],
}


def test_rollup_stores_one_keyed_memory_without_titles(srv):
    r = _client(srv).post(f"/{SECRET}/ingest/browsing", json=BODY, headers={"X-Cortex-Client": "chrome-history"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["stored"] and out["visits"] == 3 and out["domains"] == 2
    assert len(srv.puts) == 1
    p = srv.puts[0]["points"][0]
    payload = p["payload"]
    assert payload["source"] == "chrome-history" and payload["client"] == "chrome-history"
    assert payload["created_at"].startswith("2026-11-29")
    assert "daily-rollup" in payload["tags"]
    text = payload["text"]
    assert "3 page visits across 2 domains" in text
    assert "Railway deploys; Candle chemistry" in text
    assert "railway.com (2), etsy.com (1)" in text
    assert "9 AM to 2 PM" in text
    # titles and search terms are distill input only
    assert "Soy candles" not in text and "linalool" not in text
    # same day re-upload maps to the same id
    r2 = _client(srv).post(f"/{SECRET}/ingest/browsing", json=BODY)
    assert r2.json()["memory_id"] == out["memory_id"]


def test_bad_day_is_400_and_empty_day_stores_nothing(srv):
    c = _client(srv)
    assert c.post(f"/{SECRET}/ingest/browsing", json={**BODY, "day": "nope"}).status_code == 400
    r = c.post(f"/{SECRET}/ingest/browsing", json={**BODY, "visits": []})
    assert r.json() == {"stored": False, "reason": "no visits"}
    assert srv.puts == []


def test_store_memory_tool_unchanged(srv):
    out = json.loads(srv.store_memory("hello", dedupe_key="k:1"))
    assert out["stored"] and len(srv.puts) == 1

"""search_memory and recent_memories return each memory's id, so callers can cite it.

Run: cd services/mcp && python -m pytest -q
"""

import json
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def srv(tmp_path, monkeypatch):
    for k, v in {"QDRANT_URL": "http://qdrant.invalid", "CORTEX_TENANT_ID": "t", "CORTEX_USER_ID": "u",
                 "OPENAI_API_KEY": "sk-test", "CORTEX_ACCESS_DB": str(tmp_path / "access.db")}.items():
        monkeypatch.setenv(k, v)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.modules.pop("server", None)
    import server  # noqa: PLC0415

    monkeypatch.setattr(server, "_embed", lambda text: [0.0])
    monkeypatch.setattr(server, "_access", None)
    return server


def test_search_results_carry_point_id(srv, monkeypatch):
    hit = {"id": "abc-123", "score": 0.81234, "payload": {"text": "Jeff chose MIT.", "source": "mcp"}}
    monkeypatch.setattr(srv, "_q", lambda method, path, body=None: {"result": [hit]})
    out = json.loads(srv.search_memory("license"))
    assert out["memories"][0]["id"] == "abc-123"
    assert out["memories"][0]["score"] == 0.812


def test_recent_memories_fall_back_to_payload_id(srv, monkeypatch):
    pt = {"id": "p-1", "payload": {"memory_id": "p-1", "text": "x", "created_at": "2026-12-01T00:00:00+00:00"}}
    monkeypatch.setattr(srv, "_q", lambda method, path, body=None: {"result": {"points": [pt]}})
    out = json.loads(srv.recent_memories(days=3))
    assert out["memories"][0]["id"] == "p-1"

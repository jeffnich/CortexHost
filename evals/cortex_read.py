"""Read-only access to production Cortex.

Two layers keep this read-only: the Qdrant key is the server's read-only key, and
this client refuses any endpoint not on the allowlist below before a request is
sent. The MCP client only ever calls `search_memory`.
"""

import asyncio
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from evals import config

_READ_ENDPOINTS = (
    ("GET", re.compile(r"^/$")),
    ("GET", re.compile(r"^/collections/[\w-]+$")),
    ("POST", re.compile(r"^/collections/[\w-]+/points/(scroll|count|query|query/batch)$")),
    ("POST", re.compile(r"^/collections/[\w-]+/points$")),  # retrieve by ids
)


class WriteRefused(RuntimeError):
    pass


def _allowed(method: str, path: str) -> bool:
    return any(m == method and rx.match(path) for m, rx in _READ_ENDPOINTS)


class QdrantReader:
    def __init__(self, url: str = config.QDRANT_URL, key: str = config.QDRANT_KEY,
                 collection: str = config.COLLECTION, scoped_user: str = config.SCOPED_USER):
        if not url:
            raise SystemExit("CORTEX_EVALS_QDRANT_URL is not set")
        self.url, self.key, self.collection, self.scoped_user = url, key, collection, scoped_user
        self._http = requests.Session()

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        if not _allowed(method, path):
            raise WriteRefused(f"{method} {path} is not a read endpoint")
        r = self._http.request(method, f"{self.url}{path}", json=body,
                               headers={"api-key": self.key}, timeout=60)
        r.raise_for_status()
        return r.json()

    def _points(self, suffix: str = "") -> str:
        return f"/collections/{self.collection}/points{suffix}"

    def identity(self, *extra_must: dict) -> dict:
        return {"must": [{"key": "user_id", "match": {"value": self.scoped_user}}, *extra_must]}

    def server_version(self) -> str | None:
        return self._call("GET", "/").get("version")

    def point_count(self) -> int:
        return self._call("POST", self._points("/count"), {"filter": self.identity(), "exact": True})["result"]["count"]

    def scroll(self, flt: dict, with_vectors: bool = False, page: int = 512):
        """Yield every point matching `flt`."""
        offset = None
        while True:
            body = {"filter": flt, "limit": page, "with_payload": True, "with_vector": with_vectors}
            if offset is not None:
                body["offset"] = offset
            res = self._call("POST", self._points("/scroll"), body)["result"]
            yield from res["points"]
            offset = res.get("next_page_offset")
            if offset is None:
                return

    def retrieve(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        res = self._call("POST", self._points(), {"ids": list(ids), "with_payload": True})["result"]
        return {str(p["id"]): p for p in res}

    def neighbors(self, queries: list[dict]) -> list[list[dict]]:
        """Batch nearest-neighbor lookups. Each query: {query, filter, limit, score_threshold}."""
        out: list[list[dict]] = []
        for i in range(0, len(queries), 64):
            chunk = [{**q, "with_payload": True} for q in queries[i:i + 64]]
            res = self._call("POST", self._points("/query/batch"), {"searches": chunk})["result"]
            out.extend(r["points"] for r in res)
        return out


def _with_client_label(url: str) -> str:
    parts = urlsplit(url)
    q = dict(parse_qsl(parts.query))
    q["client"] = config.MCP_CLIENT_LABEL
    return urlunsplit(parts._replace(query=urlencode(q)))


class CortexSearch:
    """Calls the live `search_memory` tool, so retrieval is measured exactly as clients see it."""

    def __init__(self, url: str = config.MCP_URL):
        if not url:
            raise SystemExit("CORTEX_EVALS_MCP_URL is not set")
        self.url = _with_client_label(url)

    def search_many(self, queries: list[str], limit: int) -> list[list[dict]]:
        return asyncio.run(self._search_many(queries, limit))

    async def _search_many(self, queries, limit):
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        results = []
        async with streamablehttp_client(self.url) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                for q in queries:
                    res = await s.call_tool("search_memory", {"query": q, "limit": limit})
                    results.append(json.loads(res.content[0].text)["memories"])
        return results

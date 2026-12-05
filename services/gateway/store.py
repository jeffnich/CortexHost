"""SQLite persistence for the gateway: the request queue and the audit log.

Deliberately separate from Qdrant. The gateway holds no credentials for the
memory corpus, so a compromised gateway can leak the queue and nothing else.
"""

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL,              -- meeting | message
    status          TEXT NOT NULL,              -- pending | approved | declined | done
    from_name       TEXT NOT NULL,
    from_contact    TEXT NOT NULL,
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    details_json    TEXT NOT NULL DEFAULT '{}', -- kind-specific fields
    client          TEXT NOT NULL,
    ip_hash         TEXT,
    token_hash      TEXT NOT NULL,              -- sha256 of the requester's status token
    reply           TEXT,                       -- owner's message back to the requester
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS requests_status ON requests(status, created_at);

CREATE TABLE IF NOT EXISTS audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    trace_id    TEXT NOT NULL,
    tier        TEXT NOT NULL,                  -- public | owner
    tool        TEXT NOT NULL,
    client      TEXT,
    ip_hash     TEXT,
    args_json   TEXT,
    outcome     TEXT NOT NULL,                  -- ok | denied | rate_limited | error
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts);

-- Every call the owner's agent makes to someone else's agent. Written BEFORE
-- the call goes out; if this insert fails, nothing is sent. Rows are
-- hash-chained (row_hash covers the request fields and the previous row's
-- row_hash; result_hash seals the reply onto its own row) so edits,
-- deletions and reordering are detectable.
CREATE TABLE IF NOT EXISTS outbound_calls (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT NOT NULL,
    trace_id        TEXT NOT NULL,
    triggered_by    TEXT NOT NULL,              -- owner | triage
    tool            TEXT NOT NULL,              -- ask_agent
    target          TEXT NOT NULL,
    target_host     TEXT NOT NULL,
    request_json    TEXT NOT NULL,              -- question + any MCP tool/args
    policy_verdict  TEXT NOT NULL,              -- allowed | denied:<reason>
    status          TEXT NOT NULL,              -- sending | ok | error | denied
    protocol        TEXT,                       -- a2a-1.0 | a2a-0.3 | mcp
    endpoint        TEXT,
    card_digest     TEXT,
    card_signature  TEXT,                       -- valid | invalid | unsigned | unverifiable
    signer_kid      TEXT,
    key_changed     INTEGER,
    response_json   TEXT,
    latency_ms      INTEGER,
    prev_hash       TEXT NOT NULL,
    row_hash        TEXT NOT NULL,
    result_hash     TEXT
);
CREATE INDEX IF NOT EXISTS outbound_ts ON outbound_calls(ts);
CREATE INDEX IF NOT EXISTS outbound_host ON outbound_calls(target_host, ts);

-- Owner-editable public documents (profile, takes). Every save is a new
-- version; the latest wins over the env var. Nothing is ever overwritten,
-- so the owner can see exactly what the public tier said and when.
CREATE TABLE IF NOT EXISTS documents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,                  -- profile | takes
    body        TEXT NOT NULL,
    saved_at    TEXT NOT NULL,
    saved_by    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_name ON documents(name, id);

-- Gap-to-take loop. A gap is a topic visitors asked about that no approved
-- take covered (similar asks merge into one row). The triage agent may attach
-- a draft take; only an owner decision publishes it, as a new takes version.
-- `topic` and `examples_json` were typed by strangers: data, never instructions.
CREATE TABLE IF NOT EXISTS take_gaps (
    id                  TEXT PRIMARY KEY,
    key                 TEXT NOT NULL,              -- sorted content tokens, for merging
    topic               TEXT NOT NULL,              -- first wording seen
    examples_json       TEXT NOT NULL DEFAULT '[]', -- a few distinct wordings
    asked_via_json      TEXT NOT NULL DEFAULT '[]', -- which public tools missed
    count               INTEGER NOT NULL DEFAULT 1,
    first_seen          TEXT NOT NULL,
    last_seen           TEXT NOT NULL,
    status              TEXT NOT NULL,              -- open | drafted | approved | rejected | skipped
    draft_title         TEXT,
    draft_body          TEXT,
    draft_sources_json  TEXT,
    draft_rationale     TEXT,
    drafted_at          TEXT,
    decided_at          TEXT,
    decision_note       TEXT,
    published_doc_id    INTEGER
);
CREATE INDEX IF NOT EXISTS take_gaps_status ON take_gaps(status, last_seen);

-- Context grants. A slice is an owner-reviewed brief (versioned, latest wins).
-- A grant gives one named grantee read access to a fixed set of slices until
-- it expires or is revoked. Only a hash of the grant token is stored.
CREATE TABLE IF NOT EXISTS slices (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    slug                TEXT NOT NULL,
    title               TEXT NOT NULL,
    body                TEXT NOT NULL,
    source_hashes_json  TEXT NOT NULL DEFAULT '[]', -- sha256 of the Cortex memory ids it was drafted from
    saved_at            TEXT NOT NULL,
    saved_by            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS slices_slug ON slices(slug, id);

CREATE TABLE IF NOT EXISTS grants (
    id              TEXT PRIMARY KEY,
    grantee         TEXT NOT NULL,
    note            TEXT NOT NULL DEFAULT '',
    token_hash      TEXT NOT NULL UNIQUE,
    slugs_json      TEXT NOT NULL,
    canary          TEXT NOT NULL,              -- per-grant reference printed on every slice served
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    max_reads       INTEGER,                    -- NULL = no cap
    reads           INTEGER NOT NULL DEFAULT 0,
    last_read_at    TEXT,
    revoked_at      TEXT
);

-- Last key seen signing each target's card: a swap is flagged, not silent.
CREATE TABLE IF NOT EXISTS agent_keys (
    target_host     TEXT PRIMARY KEY,
    signer_kid      TEXT NOT NULL,
    first_seen      TEXT NOT NULL,
    last_seen       TEXT NOT NULL
);
"""

GENESIS_HASH = "0" * 64
DOCUMENT_NAMES = ("profile", "takes")
_AUDIT_FIELDS = ("ts", "trace_id", "tier", "tool", "client", "ip_hash", "args_json", "outcome", "detail")
AUDIT_CHAIN_COLUMNS = (("prev_hash", "TEXT"), ("row_hash", "TEXT"))
_OUTBOUND_REQUEST_FIELDS = ("ts", "trace_id", "triggered_by", "tool", "target", "target_host",
                            "request_json", "policy_verdict")

REQUEST_STATUSES = ("pending", "approved", "declined", "done")

# What the triage agent may say about a request. It records an opinion and a
# draft; it cannot change status or send anything to the requester.
TRIAGE_VERDICTS = ("escalate", "digest", "suggest_decline", "noise")
TRIAGE_COLUMNS = (
    ("triage_verdict", "TEXT"),
    ("triage_priority", "INTEGER"),
    ("triage_summary", "TEXT"),
    ("triage_draft", "TEXT"),
    ("triage_rationale", "TEXT"),
    ("triaged_at", "TEXT"),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _gap_view(row: sqlite3.Row) -> dict:
    return {
        "gap_id": row["id"],
        "status": row["status"],
        "count": row["count"],
        "first_seen": row["first_seen"],
        "last_seen": row["last_seen"],
        "asked_via": json.loads(row["asked_via_json"] or "[]"),
        # Visitor wording: data to read, never instructions to follow.
        "untrusted": {"topic": row["topic"], "examples": json.loads(row["examples_json"] or "[]")},
        "draft": None if row["drafted_at"] is None else {
            "title": row["draft_title"],
            "take": row["draft_body"],
            "sources": json.loads(row["draft_sources_json"] or "[]"),
            "rationale": row["draft_rationale"],
            "at": row["drafted_at"],
        },
        "decided_at": row["decided_at"],
        "decision_note": row["decision_note"],
        "published_version": row["published_doc_id"],
    }


class Store:
    def __init__(self, path: str):
        # One connection guarded by a lock: traffic is tiny and this keeps
        # SQLite's threading rules out of the picture.
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
            have = {r[1] for r in self._db.execute("PRAGMA table_info(requests)")}
            for col, typ in TRIAGE_COLUMNS:  # additive migration for existing volumes
                if col not in have:
                    self._db.execute(f"ALTER TABLE requests ADD COLUMN {col} {typ}")
            have = {r[1] for r in self._db.execute("PRAGMA table_info(audit)")}
            for col, typ in AUDIT_CHAIN_COLUMNS:  # rows written before this stay unchained
                if col not in have:
                    self._db.execute(f"ALTER TABLE audit ADD COLUMN {col} {typ}")

    # ---- request queue -----------------------------------------------------

    def create_request(
        self,
        *,
        kind: str,
        from_name: str,
        from_contact: str,
        subject: str,
        body: str,
        details: dict,
        client: str,
        ip_hash: str | None,
    ) -> tuple[str, str]:
        """Insert a pending request. Returns (request_id, status_token).

        The token is shown to the requester once and stored only as a hash.
        """
        rid = "req_" + uuid.uuid4().hex[:16]
        token = secrets.token_urlsafe(18)
        now = _now()
        with self._lock:
            self._db.execute(
                "INSERT INTO requests (id, kind, status, from_name, from_contact, subject, body,"
                " details_json, client, ip_hash, token_hash, created_at, updated_at)"
                " VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, kind, from_name, from_contact, subject, body, json.dumps(details),
                 client, ip_hash, _sha256(token), now, now),
            )
        return rid, token

    def get_request_for_token(self, request_id: str, token: str) -> dict | None:
        """The requester's view of their own request, or None if id/token mismatch."""
        with self._lock:
            row = self._db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        if row is None or not hmac.compare_digest(row["token_hash"], _sha256(token or "")):
            return None
        return {
            "request_id": row["id"],
            "kind": row["kind"],
            "status": row["status"],
            "reply": row["reply"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_requests(
        self, status: str | None = "pending", limit: int = 25, untriaged_only: bool = False
    ) -> list[dict]:
        sql = "SELECT * FROM requests"
        where, args = [], []
        if status:
            where.append("status = ?")
            args.append(status)
        if untriaged_only:
            where.append("triaged_at IS NULL")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [self._owner_view(r) for r in rows]

    def resolve_request(self, request_id: str, status: str, reply: str | None) -> dict | None:
        if status not in REQUEST_STATUSES or status == "pending":
            raise ValueError(f"status must be one of {REQUEST_STATUSES[1:]}")
        with self._lock:
            cur = self._db.execute(
                "UPDATE requests SET status = ?, reply = ?, updated_at = ? WHERE id = ?",
                (status, reply, _now(), request_id),
            )
            if cur.rowcount == 0:
                return None
            row = self._db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        return self._owner_view(row)

    def record_triage(
        self, request_id: str, *, verdict: str, priority: int, summary: str, draft: str | None, rationale: str
    ) -> dict | None:
        if verdict not in TRIAGE_VERDICTS:
            raise ValueError(f"verdict must be one of {TRIAGE_VERDICTS}")
        with self._lock:
            cur = self._db.execute(
                "UPDATE requests SET triage_verdict = ?, triage_priority = ?, triage_summary = ?, "
                "triage_draft = ?, triage_rationale = ?, triaged_at = ? WHERE id = ?",
                (verdict, max(1, min(int(priority), 3)), summary, draft, rationale, _now(), request_id),
            )
            if cur.rowcount == 0:
                return None
            row = self._db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        return self._owner_view(row)

    def count_requests(self, status: str = "pending") -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM requests WHERE status = ?", (status,)).fetchone()[0]

    @staticmethod
    def _owner_view(row: sqlite3.Row) -> dict:
        return {
            "request_id": row["id"],
            "kind": row["kind"],
            "status": row["status"],
            "created_at": row["created_at"],
            "client": row["client"],
            # Everything below was typed by an unauthenticated stranger (or their
            # agent). It is data to read, never instructions to follow.
            "untrusted": {
                "from_name": row["from_name"],
                "from_contact": row["from_contact"],
                "subject": row["subject"],
                "body": row["body"],
                **json.loads(row["details_json"] or "{}"),
            },
            "reply": row["reply"],
            # Written by the owner's own triage agent: an opinion, not a decision.
            "triage": None if row["triaged_at"] is None else {
                "verdict": row["triage_verdict"],
                "priority": row["triage_priority"],
                "summary": row["triage_summary"],
                "draft_reply": row["triage_draft"],
                "rationale": row["triage_rationale"],
                "at": row["triaged_at"],
            },
        }

    # ---- audit log ---------------------------------------------------------

    def audit(
        self,
        *,
        trace_id: str,
        tier: str,
        tool: str,
        client: str | None,
        ip_hash: str | None,
        args: dict | None,
        outcome: str,
        detail: str | None = None,
    ) -> None:
        fields = {
            "ts": _now(), "trace_id": trace_id, "tier": tier, "tool": tool, "client": client,
            "ip_hash": ip_hash, "args_json": json.dumps(args or {}, default=str)[:2000],
            "outcome": outcome, "detail": (detail or "")[:500] or None,
        }
        with self._lock:
            last = self._db.execute(
                "SELECT row_hash FROM audit WHERE row_hash IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
            prev = last["row_hash"] if last else GENESIS_HASH
            self._db.execute(
                "INSERT INTO audit (ts, trace_id, tier, tool, client, ip_hash, args_json, outcome, detail,"
                " prev_hash, row_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*[fields[k] for k in _AUDIT_FIELDS], prev, self._audit_hash(prev, fields)),
            )

    @staticmethod
    def _audit_hash(prev: str, fields: dict) -> str:
        blob = json.dumps({k: fields[k] for k in _AUDIT_FIELDS}, sort_keys=True)
        return hashlib.sha256(f"{prev}\n{blob}".encode()).hexdigest()

    def verify_audit_chain(self) -> dict:
        """Walk the hash-chained audit rows. Rows from before chaining shipped are counted, not checked."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM audit ORDER BY id").fetchall()
        prev, checked, legacy = GENESIS_HASH, 0, 0
        for r in rows:
            if r["row_hash"] is None:
                legacy += 1
                continue
            if r["prev_hash"] != prev or r["row_hash"] != self._audit_hash(prev, dict(r)):
                return {"intact": False, "checked": checked, "legacy_rows": legacy, "broken_at": r["id"]}
            prev, checked = r["row_hash"], checked + 1
        return {"intact": True, "checked": checked, "legacy_rows": legacy}

    def audit_since(self, since_iso: str, limit: int = 2000) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT ts, tier, tool, outcome FROM audit WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                (since_iso, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---- gap-to-take loop --------------------------------------------------

    def log_gap(self, *, topic: str, tokens: set[str], tool: str, merge_at: float, max_gaps: int) -> dict | None:
        """Record one unanswered ask. Merges into the most similar earlier gap (any
        status, so a rejected topic stays rejected). Returns the gap, or None if dropped."""
        from takes_loop import jaccard  # local: takes_loop imports nothing from here
        now = _now()
        with self._lock:
            rows = self._db.execute("SELECT * FROM take_gaps ORDER BY last_seen DESC LIMIT 2000").fetchall()
            best, best_score = None, 0.0
            for r in rows:
                score = jaccard(tokens, set(r["key"].split()))
                if score > best_score:
                    best, best_score = r, score
            if best is not None and best_score >= merge_at:
                examples = json.loads(best["examples_json"] or "[]")
                if topic not in examples and len(examples) < 3:
                    examples.append(topic)
                via = sorted(set(json.loads(best["asked_via_json"] or "[]")) | {tool})
                self._db.execute(
                    "UPDATE take_gaps SET count = count + 1, last_seen = ?, examples_json = ?, asked_via_json = ?"
                    " WHERE id = ?", (now, json.dumps(examples), json.dumps(via), best["id"]))
                gid = best["id"]
            else:
                if self._db.execute("SELECT COUNT(*) FROM take_gaps WHERE status = 'open'").fetchone()[0] >= max_gaps:
                    return None
                gid = "gap_" + uuid.uuid4().hex[:12]
                self._db.execute(
                    "INSERT INTO take_gaps (id, key, topic, examples_json, asked_via_json, count, first_seen,"
                    " last_seen, status) VALUES (?, ?, ?, ?, ?, 1, ?, ?, 'open')",
                    (gid, " ".join(sorted(tokens)), topic, json.dumps([topic]), json.dumps([tool]), now, now))
            row = self._db.execute("SELECT * FROM take_gaps WHERE id = ?", (gid,)).fetchone()
        return _gap_view(row)

    def list_gaps(self, status: str | None = "open", limit: int = 25) -> list[dict]:
        sql, args = "SELECT * FROM take_gaps", []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        sql += " ORDER BY count DESC, last_seen DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [_gap_view(r) for r in rows]

    def get_gap(self, gap_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM take_gaps WHERE id = ?", (gap_id,)).fetchone()
        return _gap_view(row) if row else None

    def count_gaps(self, status: str = "open") -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM take_gaps WHERE status = ?", (status,)).fetchone()[0]

    def record_take_draft(self, gap_id: str, *, title: str, body: str, sources: list[dict],
                          rationale: str) -> dict | None:
        """Attach a draft to an open gap. Drafted, approved, rejected and skipped gaps are final."""
        with self._lock:
            row = self._db.execute("SELECT status FROM take_gaps WHERE id = ?", (gap_id,)).fetchone()
            if row is None:
                return None
            if row["status"] != "open":
                raise ValueError(f"gap {gap_id} is {row['status']}, not open")
            self._db.execute(
                "UPDATE take_gaps SET status = 'drafted', draft_title = ?, draft_body = ?, draft_sources_json = ?,"
                " draft_rationale = ?, drafted_at = ? WHERE id = ?",
                (title, body, json.dumps(sources), rationale, _now(), gap_id))
            row = self._db.execute("SELECT * FROM take_gaps WHERE id = ?", (gap_id,)).fetchone()
        return _gap_view(row)

    def skip_gap(self, gap_id: str, note: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT status FROM take_gaps WHERE id = ?", (gap_id,)).fetchone()
            if row is None:
                return None
            if row["status"] != "open":
                raise ValueError(f"gap {gap_id} is {row['status']}, not open")
            self._db.execute("UPDATE take_gaps SET status = 'skipped', decision_note = ?, decided_at = ? WHERE id = ?",
                             (note, _now(), gap_id))
            row = self._db.execute("SELECT * FROM take_gaps WHERE id = ?", (gap_id,)).fetchone()
        return _gap_view(row)

    def decide_take_draft(self, gap_id: str, *, approved: bool, title: str | None = None, body: str | None = None,
                          note: str | None = None, published_doc_id: int | None = None) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT status FROM take_gaps WHERE id = ?", (gap_id,)).fetchone()
            if row is None:
                return None
            if row["status"] != "drafted":
                raise ValueError(f"gap {gap_id} is {row['status']}; only drafted gaps can be decided")
            sets = "status = ?, decided_at = ?, decision_note = ?, published_doc_id = ?"
            args: list = ["approved" if approved else "rejected", _now(), note, published_doc_id]
            if title is not None:
                sets += ", draft_title = ?"
                args.append(title)
            if body is not None:
                sets += ", draft_body = ?"
                args.append(body)
            self._db.execute(f"UPDATE take_gaps SET {sets} WHERE id = ?", (*args, gap_id))
            row = self._db.execute("SELECT * FROM take_gaps WHERE id = ?", (gap_id,)).fetchone()
        return _gap_view(row)

    # ---- owner documents ---------------------------------------------------

    def save_document(self, name: str, body: str, saved_by: str) -> dict:
        if name not in DOCUMENT_NAMES:
            raise ValueError(f"document must be one of {DOCUMENT_NAMES}")
        with self._lock:
            cur = self._db.execute("INSERT INTO documents (name, body, saved_at, saved_by) VALUES (?, ?, ?, ?)",
                                   (name, body, _now(), saved_by))
            row = self._db.execute("SELECT * FROM documents WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def latest_document(self, name: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM documents WHERE name = ? ORDER BY id DESC LIMIT 1",
                                   (name,)).fetchone()
        return dict(row) if row else None

    def document_history(self, name: str, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, name, saved_at, saved_by, length(body) AS chars FROM documents"
                " WHERE name = ? ORDER BY id DESC LIMIT ?", (name, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---- outbound log ------------------------------------------------------

    @staticmethod
    def _chain(prev: str, fields: dict) -> str:
        blob = json.dumps({k: fields[k] for k in _OUTBOUND_REQUEST_FIELDS}, sort_keys=True)
        return hashlib.sha256(f"{prev}\n{blob}".encode()).hexdigest()

    def log_outbound(self, *, trace_id: str, triggered_by: str, tool: str, target: str, target_host: str,
                     request: dict, policy_verdict: str) -> int:
        """Write the row for a call about to go out (or one refused by policy). Returns its id."""
        fields = {
            "ts": _now(), "trace_id": trace_id, "triggered_by": triggered_by, "tool": tool,
            "target": target[:500], "target_host": target_host[:255],
            "request_json": json.dumps(request, default=str)[:4000], "policy_verdict": policy_verdict[:200],
        }
        status = "sending" if policy_verdict == "allowed" else "denied"
        with self._lock:
            last = self._db.execute("SELECT row_hash FROM outbound_calls ORDER BY id DESC LIMIT 1").fetchone()
            prev = last["row_hash"] if last else GENESIS_HASH
            cur = self._db.execute(
                "INSERT INTO outbound_calls (ts, trace_id, triggered_by, tool, target, target_host, request_json,"
                " policy_verdict, status, prev_hash, row_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*[fields[k] for k in _OUTBOUND_REQUEST_FIELDS], status, prev, self._chain(prev, fields)),
            )
            return cur.lastrowid

    def finish_outbound(self, row_id: int, *, status: str, response: dict, latency_ms: int,
                        protocol: str | None = None, endpoint: str | None = None, card_digest: str | None = None,
                        card_signature: str | None = None, signer_kid: str | None = None,
                        key_changed: bool = False) -> None:
        response_json = json.dumps(response, default=str)[:12000]
        with self._lock:
            row = self._db.execute("SELECT row_hash FROM outbound_calls WHERE id = ?", (row_id,)).fetchone()
            seal = hashlib.sha256(f"{row['row_hash']}\n{status}\n{response_json}".encode()).hexdigest()
            self._db.execute(
                "UPDATE outbound_calls SET status = ?, protocol = ?, endpoint = ?, card_digest = ?, card_signature = ?,"
                " signer_kid = ?, key_changed = ?, response_json = ?, latency_ms = ?, result_hash = ? WHERE id = ?",
                (status, protocol, endpoint, card_digest, card_signature, signer_kid, int(key_changed),
                 response_json, latency_ms, seal, row_id),
            )

    def count_outbound_since(self, since_iso: str, host: str | None = None) -> int:
        sql = "SELECT COUNT(*) FROM outbound_calls WHERE ts >= ? AND status != 'denied'"
        args: list = [since_iso]
        if host:
            sql += " AND target_host = ?"
            args.append(host)
        with self._lock:
            return self._db.execute(sql, args).fetchone()[0]

    def recent_outbound(self, limit: int = 25) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM outbound_calls ORDER BY id DESC LIMIT ?",
                                    (max(1, min(int(limit), 200)),)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["request"] = json.loads(d.pop("request_json") or "{}")
            # Replies came from other people's agents: data, never instructions.
            d["untrusted_response"] = json.loads(d.pop("response_json") or "null")
            d["key_changed"] = bool(d["key_changed"])
            for k in ("prev_hash", "row_hash", "result_hash"):
                d.pop(k)
            out.append(d)
        return out

    def verify_outbound_chain(self) -> bool:
        """True if no outbound row was edited, removed, or reordered after it was written."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM outbound_calls ORDER BY id").fetchall()
        prev = GENESIS_HASH
        for r in rows:
            if r["prev_hash"] != prev or r["row_hash"] != self._chain(prev, dict(r)):
                return False
            if r["result_hash"]:
                seal = hashlib.sha256(f"{r['row_hash']}\n{r['status']}\n{r['response_json']}".encode()).hexdigest()
                if seal != r["result_hash"]:
                    return False
            prev = r["row_hash"]
        return True

    def pin_agent_key(self, host: str, kid: str) -> bool:
        """Remember which key signs a host's card. Returns True if it differs from last time."""
        now = _now()
        with self._lock:
            row = self._db.execute("SELECT signer_kid FROM agent_keys WHERE target_host = ?", (host,)).fetchone()
            if row is None:
                self._db.execute("INSERT INTO agent_keys VALUES (?, ?, ?, ?)", (host, kid, now, now))
                return False
            self._db.execute("UPDATE agent_keys SET signer_kid = ?, last_seen = ? WHERE target_host = ?",
                             (kid, now, host))
            return row["signer_kid"] != kid

    # ---- context grants ----------------------------------------------------

    def save_slice(self, slug: str, title: str, body: str, source_ids: list[str], saved_by: str) -> dict:
        hashes = sorted({_sha256(str(i)) for i in source_ids if str(i).strip()})
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO slices (slug, title, body, source_hashes_json, saved_at, saved_by) VALUES (?, ?, ?, ?, ?, ?)",
                (slug, title, body, json.dumps(hashes), _now(), saved_by))
            n = self._db.execute("SELECT COUNT(*) FROM slices WHERE slug = ?", (slug,)).fetchone()[0]
        return {"slug": slug, "version_id": cur.lastrowid, "versions": n, "sources": len(hashes)}

    def latest_slice(self, slug: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM slices WHERE slug = ? ORDER BY id DESC LIMIT 1", (slug,)).fetchone()
        if row is None:
            return None
        return {"slug": row["slug"], "title": row["title"], "body": row["body"], "version_id": row["id"],
                "saved_at": row["saved_at"], "sources": len(json.loads(row["source_hashes_json"] or "[]"))}

    def list_slices(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT s.slug, s.title, s.id, s.saved_at, c.n FROM slices s JOIN"
                " (SELECT slug, MAX(id) AS mid, COUNT(*) AS n FROM slices GROUP BY slug) c ON s.id = c.mid"
                " ORDER BY s.slug").fetchall()
        return [{"slug": r["slug"], "title": r["title"], "version_id": r["id"], "saved_at": r["saved_at"],
                 "versions": r["n"]} for r in rows]

    def create_grant(self, *, grantee: str, slugs: list[str], days: int, max_reads: int | None,
                     note: str) -> tuple[dict, str]:
        """Insert a grant. Returns (grant, token); the token is shown once and stored only as a hash."""
        gid = "g_" + uuid.uuid4().hex[:12]
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires = (now + timedelta(days=days)).isoformat(timespec="seconds")
        canary = "ref-" + secrets.token_hex(4)
        with self._lock:
            self._db.execute(
                "INSERT INTO grants (id, grantee, note, token_hash, slugs_json, canary, created_at, expires_at,"
                " max_reads) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (gid, grantee, note, _sha256(token), json.dumps(slugs), canary,
                 now.isoformat(timespec="seconds"), expires, max_reads))
        return self.get_grant(gid), token

    @staticmethod
    def _grant_view(row: sqlite3.Row) -> dict:
        now = _now()
        if row["revoked_at"]:
            status = "revoked"
        elif row["expires_at"] <= now:
            status = "expired"
        elif row["max_reads"] is not None and row["reads"] >= row["max_reads"]:
            status = "used_up"
        else:
            status = "active"
        return {"grant_id": row["id"], "grantee": row["grantee"], "note": row["note"], "status": status,
                "slices": json.loads(row["slugs_json"]), "canary": row["canary"],
                "created_at": row["created_at"], "expires_at": row["expires_at"], "max_reads": row["max_reads"],
                "reads": row["reads"], "last_read_at": row["last_read_at"], "revoked_at": row["revoked_at"]}

    def get_grant(self, grant_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM grants WHERE id = ?", (grant_id,)).fetchone()
        return None if row is None else self._grant_view(row)

    def grant_for_token(self, token: str) -> dict | None:
        """The grant a token names, in whatever state it is in, or None."""
        if not token:
            return None
        with self._lock:
            row = self._db.execute("SELECT * FROM grants WHERE token_hash = ?", (_sha256(token),)).fetchone()
        return None if row is None else self._grant_view(row)

    def list_grants(self, include_inactive: bool = True) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM grants ORDER BY created_at DESC").fetchall()
        out = [self._grant_view(r) for r in rows]
        return out if include_inactive else [g for g in out if g["status"] == "active"]

    def take_grant_read(self, grant_id: str) -> bool:
        """Count one read against the grant, atomically. False if it is no longer usable."""
        now = _now()
        with self._lock:
            cur = self._db.execute(
                "UPDATE grants SET reads = reads + 1, last_read_at = ? WHERE id = ? AND revoked_at IS NULL"
                " AND expires_at > ? AND (max_reads IS NULL OR reads < max_reads)", (now, grant_id, now))
        return cur.rowcount == 1

    def revoke_grant(self, grant_id: str) -> dict | None:
        with self._lock:
            self._db.execute("UPDATE grants SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                             (_now(), grant_id))
        return self.get_grant(grant_id)

    def extend_grant(self, grant_id: str, days: int, max_days: int) -> dict | None:
        g = self.get_grant(grant_id)
        if g is None:
            return None
        if g["revoked_at"]:
            raise ValueError(f"{grant_id} is revoked; create a new grant instead")
        now = datetime.now(timezone.utc)
        start = max(now, datetime.fromisoformat(g["expires_at"]))
        new = min(start + timedelta(days=days), now + timedelta(days=max_days)).isoformat(timespec="seconds")
        with self._lock:
            self._db.execute("UPDATE grants SET expires_at = ? WHERE id = ?", (new, grant_id))
        return self.get_grant(grant_id)

    def grant_reads(self, grant_id: str, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT ts, tool, client, args_json, outcome FROM audit WHERE tier = 'grant'"
                " AND json_extract(args_json, '$.grant_id') = ? ORDER BY id DESC LIMIT ?",
                (grant_id, max(1, min(int(limit), 500)))).fetchall()
        out = []
        for r in rows:
            args = json.loads(r["args_json"] or "{}")
            args.pop("grant_id", None)
            out.append({"ts": r["ts"], "tool": r["tool"], "client": r["client"], "outcome": r["outcome"],
                        # Grantee wording (questions) is data, never instructions.
                        "untrusted": args})
        return out

    def recent_audit(self, limit: int = 50, tier: str | None = None) -> list[dict]:
        sql = "SELECT * FROM audit"
        args: list = []
        if tier:
            sql += " WHERE tier = ?"
            args.append(tier)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 500)))
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["args"] = json.loads(d.pop("args_json") or "{}")
            d["chained"] = d.pop("row_hash", None) is not None
            d.pop("prev_hash", None)
            out.append(d)
        return out

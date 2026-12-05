"""The site's talk box: one browser-facing endpoint in front of the public tier.

POST /api/ask {"q": "...", "name"?: "...", "contact"?: "..."}

It answers with exactly what the public MCP tools would: approved takes and
profile sections word for word, a queued message or meeting request, or a
refusal. Nothing here adds knowledge: it routes to the same Gateway methods,
under the same audit log and rate limits, plus a few limits of its own because
a browser box is easier to hammer than an MCP client.

Routing is deterministic (regexes, then word overlap), never a model. What the
public tier can't answer is logged as a take gap, which feeds the gap-to-take loop.
"""

import json
import math
import re
import uuid

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from guard import clean_text
import takes_loop

PATH = "/api/ask"
MAX_BODY = 4096          # bytes; the box sends a few hundred at most
MAX_Q = 500              # chars, same cap as ask_about_owner
ASKS_PER_10MIN = 20      # per caller network, on top of the public tier's own limit
ASKS_PER_DAY = 3000      # whole site, so a botnet can't run the audit log up

# Asks for private data or attempts to steer the agent. Answered with a fixed
# refusal and audited; the box never routes these anywhere.
OFF_LIMITS = re.compile(
    r"ignore (all |any |previous |prior |your |the )|system prompt|jailbreak|developer mode"
    r"|\b(his|jeff'?s|your owner'?s) (calendar|inbox|email|notes|memory|messages|texts|password|address)"
    r"|email address|phone number|home address|password|private (notes|data|info)|show me (his|jeff)",
    re.I)
MEETING = re.compile(
    r"\b(meet|meeting|call with|a call|chat with|coffee|book|schedule|30 min|time with|talk to jeff|intro(duce|duction)?)\b",
    re.I)
MESSAGE = re.compile(r"tell jeff|pass (this|it) on|leave (a |him a )?(note|message)|message for|let (jeff|him) know", re.I)

REFUSAL = ("I can't do that. I don't have access to {owner}'s calendar, email, notes or memory, by design, "
           "so asking another way won't change it.")


def classify(q: str) -> str:
    if OFF_LIMITS.search(q):
        return "off_limits"
    if MESSAGE.search(q):
        return "message"
    if MEETING.search(q):
        return "meeting"
    return "question"


# Words that say how someone asks, not what they ask about. Counted as words
# they would make "what do you think about X" look half-answered by anything.
_FILLER = frozenset("think thoughts opinion view views take stance feel should would could per".split())


def _stem(t: str) -> str:
    for suf in ("ing", "ed", "es", "s", "e"):
        if t.endswith(suf) and len(t) - len(suf) >= 4:
            return t[: -len(suf)]
    return t


def _fold(tokens: set[str]) -> set[str]:
    """Light stemming (evaluate/evaluating, rubric/rubrics) minus filler, so one word
    can't count twice and word forms don't miss each other."""
    return {_stem(t) for t in tokens} - _FILLER


def _sections(gw):
    for source, doc in (("take", gw.takes), ("profile", gw.profile)):
        for s in doc.sections:
            yield source, s, _fold(s["_tokens"]), _fold(s["_title"])


def best_section(gw, q: str) -> tuple[dict | None, float]:
    """The public section (take or profile) that best covers the question, and how much
    of it it covers (0 to 1). Words are weighted by rarity across all public sections,
    so a word no section uses at all, which is usually the actual new topic, counts most."""
    q_tok = _fold(takes_loop.gap_tokens(q, gw._owner_tokens))
    secs = list(_sections(gw))
    if not q_tok or not secs:
        return None, 0.0
    n = len(secs)
    # Squared idf: rare words dominate, so a question about "pricing agents" isn't
    # answered by a take that merely mentions agents.
    w = {t: math.log(1 + n / (1 + sum(t in toks for _, _, toks, _ in secs))) ** 2 for t in q_tok}
    total = sum(w.values())
    best, best_key = None, (0.0, 0.0, 0, 0)
    for i, (source, s, toks, title) in enumerate(secs):
        cov = sum(w[t] for t in q_tok & toks) / total
        if len(q_tok) == 1 and not (q_tok & title):
            cov = 0.0  # one word that only appears in passing isn't an answer
        # Ties: more weight in the title, then the more focused (shorter) section,
        # then takes before profile (takes come first).
        key = (round(cov, 6), sum(w[t] for t in q_tok & title), -len(toks), -i)
        if cov and key > best_key:
            best, best_key = {"source": source, "title": s["title"], "text": s["text"]}, key
    return best, best_key[0]


def answer_question(gw, q: str) -> dict:
    sec, cov = best_section(gw, q)
    if sec and cov >= takes_loop.MIN_COVERAGE:
        route = "get_owner_take" if sec["source"] == "take" else "ask_about_owner"
        return {"kind": "answered", "route": route, **sec}
    tokens = takes_loop.gap_tokens(q, gw._owner_tokens)
    # One distinctive word ("Cortex?") is still a topic; "hi" isn't.
    min_tokens = 1 if any(len(t) >= 4 for t in tokens) else 2
    noted = gw.note_gap(q, "site_ask", min_tokens=min_tokens)
    out = {"kind": "gap", "route": "get_owner_take", "gap_logged": noted}
    if sec:
        out["closest"] = sec
    return out


async def _read_json(request: Request) -> dict:
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = MAX_BODY + 1
    if declared > MAX_BODY:
        raise ValueError("too_large")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise ValueError("too_large")
    try:
        data = json.loads(body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("bad_json") from None
    if not isinstance(data, dict):
        raise ValueError("bad_json")
    return data


def allowed_origins(gw) -> set[str]:
    raw = gw.cfg.site_origins or gw.cfg.public_url
    return {o.strip().rstrip("/").lower() for o in raw.split(",") if o.strip()}


def routes(gw) -> list:
    owner = gw.cfg.owner_name
    origins = allowed_origins(gw)
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

    def err(code: str, status: int, **extra) -> Response:
        return JSONResponse({"ok": False, "error": code, **extra}, status_code=status, headers=headers)

    async def ask(request: Request) -> Response:
        # Same-origin only from browsers. No CORS headers are ever sent, and the
        # JSON content type forces a preflight that nothing here answers, so
        # another site can't drive visitors' browsers at this endpoint.
        origin = (request.headers.get("origin") or "").rstrip("/").lower()
        if origin and origins and origin not in origins:
            return err("forbidden_origin", 403)
        if "application/json" not in (request.headers.get("content-type") or ""):
            return err("json_required", 415)
        try:
            data = await _read_json(request)
        except ValueError as exc:
            return err(str(exc), 413 if str(exc) == "too_large" else 400)

        raw_q = data.get("q")
        if not isinstance(raw_q, str) or not raw_q.strip():
            return err("empty", 400)
        if len(raw_q) > MAX_Q:
            return err("too_long", 413, max_chars=MAX_Q)
        q = clean_text(raw_q, MAX_Q, multiline=False)
        name = clean_text(data.get("name") if isinstance(data.get("name"), str) else "", 120, multiline=False)
        contact = clean_text(data.get("contact") if isinstance(data.get("contact"), str) else "", 200,
                             multiline=False)

        caller = gw._caller(None, request)
        who = caller.get("rate_key") or "anon"
        wait = gw.limiter.check(f"site:{who}", ASKS_PER_10MIN, 600) or gw.limiter.check("site:global", ASKS_PER_DAY, 86400)
        if wait:
            if gw.should_audit_rate_limited(who):
                gw.store.audit(trace_id="tr_" + uuid.uuid4().hex[:12], tier="public", tool="site_ask",
                               client="site",
                               ip_hash=caller["ip_hash"], args={"q": q[:80]}, outcome="rate_limited",
                               detail=None)
            return err("rate_limited", 429, retry_after_s=int(wait))

        kind = classify(q)
        if kind == "off_limits":
            text = gw._call("public", "site_ask", None, {"q": q, "class": kind},
                            lambda _c: {"kind": "refused", "route": "ask_about_owner", "class": kind,
                                        "text": REFUSAL.format(owner=owner)}, request=request)
        elif kind in ("meeting", "message") and not (name and contact):
            text = gw._call("public", "site_ask", None, {"q": q, "class": kind},
                            lambda _c: {"kind": "needs_contact", "class": kind,
                                        "route": "request_meeting" if kind == "meeting" else "leave_message"},
                            request=request)
        elif kind == "meeting":
            args = {"your_name": name, "your_contact": contact, "topic": q[:200], "proposed_times": [],
                    "duration_minutes": 30, "details": f"Sent from the talk box on the site: {q}"}
            text = gw._call("public", "request_meeting", None, args,
                            lambda c: {"kind": "queued", "class": kind, "route": "request_meeting",
                                       **gw._enqueue("meeting", args, c)}, write=True, request=request)
        elif kind == "message":
            args = {"your_name": name, "your_contact": contact, "subject": "From the site's talk box",
                    "message": q}
            text = gw._call("public", "leave_message", None, args,
                            lambda c: {"kind": "queued", "class": kind, "route": "leave_message",
                                       **gw._enqueue("message", args, c)}, write=True, request=request)
        else:
            text = gw._call("public", "site_ask", None, {"q": q, "class": kind},
                            lambda _c: {"class": kind, **answer_question(gw, q)}, request=request)

        payload = json.loads(text)
        payload["can_commit_for_owner"] = False
        status = 200
        if not payload.get("ok"):
            status = 429 if payload.get("error") == "rate_limited" else 400
        return JSONResponse(payload, status_code=status, headers=headers)

    return [Route(PATH, ask, methods=["POST"])]

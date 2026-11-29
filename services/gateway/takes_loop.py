"""Gap-to-take loop: questions the public tier couldn't answer become candidate takes.

1. A visitor's agent asks something no approved take (or profile section) covers.
   The gateway logs the topic as a *gap*, merged with similar earlier asks.
2. The owner's triage agent (which, unlike this service, can search Cortex) drafts
   a candidate take for an open gap and records it with the memories it used.
3. The owner approves or rejects the draft with one tap (dashboard or owner tier).
   Approved takes are appended to the takes document as a new version.

This service still never touches the corpus. What it does enforce is the line
between a draft and the public: drafts are stored apart from the takes document,
only an owner decision moves one across, and every draft must pass a hard filter
(below) before it is even stored, so a tricked or sloppy triage agent can't park
private material in the owner's review queue dressed up as a take.
"""

import re

from public_profile import _tokens

GAP_STATUSES = ("open", "drafted", "approved", "rejected", "skipped")
MAX_GAPS = 500
MERGE_JACCARD = 0.6
MAX_EXAMPLES = 3
# Below this share of the question's words covered by the best take or profile
# section, the answer only grazed the question and the ask counts as a gap.
MIN_COVERAGE = 0.5
TITLE_MAX = 80
TAKE_MAX = 1200

# Cortex sources a draft may never cite. Substring match on the source name, so
# "imessage-export" and "apple-health" are caught too. Private channels and body data.
DENIED_SOURCE_PARTS = (
    "imessage", "message", "sms", "whatsapp", "signal", "mail", "contact",
    "health", "oura", "whoop", "watch", "fitness", "sleep",
    "photo", "calendar", "location", "finance", "bank", "cashflow",
)

# Content no public take should ever contain. Deliberately blunt: a false
# positive costs one rejected draft; a false negative puts it in front of the
# owner, who is the last line, not the only one.
_SENSITIVE = {
    "contact details": re.compile(
        r"[\w.+-]+@[\w-]+\.[\w.-]+"                       # email
        r"|(?<!\w)(?:\+?\d[\s().-]?){10,}(?!\w)"          # phone-ish digit run
        r"|\b\d{1,5}\s+\w+(?:\s\w+)?\s+(?:st|street|ave|avenue|rd|road|blvd|lane|ln|dr|drive|ct|court)\b",
        re.I),
    "identifiers or secrets": re.compile(
        r"\b\d{3}-\d{2}-\d{4}\b|\b(?:\d[ -]?){13,19}\b"
        r"|\b(?:password|passcode|api[\s_-]?key|secret[\s_-]?key|access[\s_-]?token|ssn)\b", re.I),
    "health": re.compile(
        r"\b(?:diagnos\w*|medication\w*|prescri\w*|therap(?:y|ist)\w*|symptom\w*|blood pressure|heart rate"
        r"|hrv|resting hr|sleep score|readiness score|oura|glucose|bmi|weight loss|surgery|hospital\w*"
        r"|doctor\w*|illness|injur\w*|anxiety|depress\w*|adhd|medical|clinic\w*)\b", re.I),
    "private messages": re.compile(
        r"\b(?:imessage\w*|text(?:ed)? (?:me|him|her|them)|in a text|dm(?:ed|'d)?|whatsapp)\b", re.I),
    "family or relationships": re.compile(
        r"\b(?:my|his|jeff's|owner's)\s+(?:wife|husband|partner|girlfriend|boyfriend|ex|kids?|son|daughter"
        r"|mom|mother|dad|father|brother|sister|family)\b|\bdivorc\w*", re.I),
    "money": re.compile(r"[$€£]\s?\d|\b\d+(?:\.\d+)?\s?(?:k|m)\s+(?:salary|comp|raise)\b|\bsalary\b", re.I),
}


def gap_tokens(topic: str, exclude: set[str] = frozenset()) -> set[str]:
    return _tokens(topic or "") - exclude


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def sensitive_hits(*texts: str) -> list[str]:
    blob = "\n".join(t or "" for t in texts)
    return [name for name, rx in _SENSITIVE.items() if rx.search(blob)]


def check_sources(sources) -> list[dict]:
    """Validate the memories a draft cites. Returns them cleaned, or raises ValueError."""
    if not isinstance(sources, list) or not sources:
        raise ValueError("sources is required: list the Cortex memories the draft is built from")
    out = []
    for s in sources[:12]:
        if not isinstance(s, dict):
            raise ValueError("each source must be an object with `source` and `timestamp`")
        src = str(s.get("source") or "").strip().lower()[:60]
        ts = str(s.get("timestamp") or "").strip()[:40]
        if not src:
            raise ValueError("each source needs its Cortex `source` name")
        if any(part in src for part in DENIED_SOURCE_PARTS):
            raise ValueError(f"source '{src}' is private (messages, health, calendar, photos, money) and can "
                             f"never back a public take; drop it and draft from other memories, or skip the gap")
        out.append({"source": src, "timestamp": ts})
    return out


def check_draft(title: str, take: str) -> None:
    if not title or not take:
        raise ValueError("title and take are both required")
    hits = sensitive_hits(title, take)
    if hits:
        raise ValueError("draft refused: it looks like it contains " + ", ".join(hits)
                         + ". Public takes are positions and frameworks only. Rewrite without it, or skip the gap.")


def append_take(markdown: str, title: str, take: str) -> str:
    existing = {m.group(1).strip().lower() for m in re.finditer(r"^##\s+(.+?)\s*$", markdown or "", re.M)}
    if title.strip().lower() in existing:
        raise ValueError(f"a take titled '{title}' already exists; change the title")
    base = (markdown or "").rstrip()
    if not base:
        base = "# Takes"
    return f"{base}\n\n## {title.strip()}\n{take.strip()}\n"

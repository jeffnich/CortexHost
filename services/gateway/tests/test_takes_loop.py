"""Gap-to-take loop: unanswered asks become gaps, triage drafts, only the owner publishes."""

import pytest
from starlette.testclient import TestClient

from test_gateway import SECRET, TAKES, TRIAGE, call, make_gateway
import takes_loop

B = f"/{SECRET}"
SRC = [{"source": "cortex-condenser", "timestamp": "2026-06-12T18:05:57Z"}]


@pytest.fixture()
def gw(tmp_path):
    return make_gateway(tmp_path, takes_markdown=TAKES, triage_secret=TRIAGE)


def _gap(gw, topic="pricing AI products for enterprise buyers"):
    out = call(gw.public, "get_owner_take", topic=topic)
    assert "noted" in out["next"]
    return call(gw.triage, "list_take_gaps")["open"]


def test_missed_take_logs_a_gap_and_similar_asks_merge(gw):
    gaps = _gap(gw)
    assert len(gaps) == 1 and gaps[0]["count"] == 1 and gaps[0]["untrusted"]["topic"].startswith("pricing")
    call(gw.public, "get_owner_take", topic="Pricing AI products for enterprise buyers?")
    call(gw.public, "get_owner_take", topic="how to hire a designer")
    gaps = call(gw.triage, "list_take_gaps")["open"]
    assert [g["count"] for g in gaps] == [2, 1]


def test_answered_questions_and_owner_name_do_not_create_gaps(gw):
    call(gw.public, "get_owner_take", topic="evaluating agents")  # matches a take
    call(gw.public, "get_owner_take", topic="Ada")                # only the owner's name
    call(gw.public, "ask_about_owner", question="hi")             # too thin for ask_about_owner
    assert call(gw.triage, "list_take_gaps")["open"] == []
    call(gw.public, "ask_about_owner", question="what's your stance on open-source model licensing")
    gaps = call(gw.triage, "list_take_gaps")["open"]
    assert len(gaps) == 1 and gaps[0]["asked_via"] == ["ask_about_owner"]


def test_draft_is_not_public_until_owner_approves(gw):
    gid = _gap(gw)[0]["gap_id"]
    out = call(gw.triage, "record_take_draft", gap_id=gid, title="Pricing AI products",
               take="Price on the outcome the buyer gets, not on tokens.", sources=SRC, rationale="from frameworks")
    assert out["ok"] and out["gap"]["status"] == "drafted"
    assert "Pricing" not in str(call(gw.public, "get_owner_take", topic="pricing AI products")["takes"])
    # Triage can't redraft or publish.
    again = call(gw.triage, "record_take_draft", gap_id=gid, title="x", take="y", sources=SRC, rationale="r")
    assert not again["ok"]
    drafts = call(gw.owner, "list_take_drafts")
    assert drafts["drafted_count"] == 1
    pub = call(gw.owner, "resolve_take_draft", gap_id=gid, decision="approve")
    assert pub["ok"] and pub["gap"]["status"] == "approved" and pub["gap"]["published_version"]
    hit = call(gw.public, "get_owner_take", topic="pricing AI products")["takes"]
    assert hit and hit[0]["title"] == "Pricing AI products" and "outcome" in hit[0]["text"]
    assert "Evaluating AI agents" in gw.takes.topics()  # earlier takes kept


def test_rejected_topic_stays_closed(gw):
    gid = _gap(gw)[0]["gap_id"]
    call(gw.triage, "record_take_draft", gap_id=gid, title="Pricing", take="Charge per seat.", sources=SRC,
         rationale="r")
    assert call(gw.owner, "resolve_take_draft", gap_id=gid, decision="reject")["gap"]["status"] == "rejected"
    call(gw.public, "get_owner_take", topic="pricing AI products for enterprise buyers")
    assert call(gw.triage, "list_take_gaps")["open"] == []
    assert "Charge" not in str(call(gw.public, "get_owner_take", topic="pricing AI products")["takes"])


@pytest.mark.parametrize("source", ["imessage", "cortex-health", "oura", "apple-photos", "calendar", "gmail"])
def test_private_sources_are_refused(gw, source):
    gid = _gap(gw)[0]["gap_id"]
    out = call(gw.triage, "record_take_draft", gap_id=gid, title="Pricing", take="Price on outcomes.",
               sources=[{"source": source, "timestamp": "t"}], rationale="r")
    assert not out["ok"] and "private" in out["detail"]
    assert call(gw.triage, "list_take_gaps")["open"][0]["status"] == "open"


@pytest.mark.parametrize("take", [
    "Email me at jeff@example.com about it.",
    "Call 303 555 0100 first.",
    "After my diagnosis I changed how I work.",
    "My wife thinks pricing should be simple.",
    "I took a $40k raise to move teams.",
    "He said it in an iMessage last week.",
    "Here is the api key for the demo.",
])
def test_sensitive_content_is_refused(gw, take):
    gid = _gap(gw)[0]["gap_id"]
    out = call(gw.triage, "record_take_draft", gap_id=gid, title="Pricing", take=take, sources=SRC, rationale="r")
    assert not out["ok"] and "refused" in out["detail"]


def test_sources_required(gw):
    gid = _gap(gw)[0]["gap_id"]
    out = call(gw.triage, "record_take_draft", gap_id=gid, title="Pricing", take="Price on outcomes.",
               sources=[], rationale="r")
    assert not out["ok"]


def test_skip_closes_gap(gw):
    gid = _gap(gw)[0]["gap_id"]
    assert call(gw.triage, "skip_take_gap", gap_id=gid, reason="nothing in Cortex")["gap"]["status"] == "skipped"
    assert call(gw.triage, "list_take_gaps")["open"] == []


def test_dashboard_one_tap_publish_with_edit(gw):
    gid = _gap(gw)[0]["gap_id"]
    call(gw.triage, "record_take_draft", gap_id=gid, title="Pricing AI", take="Price on outcomes.", sources=SRC,
         rationale="r")
    with TestClient(gw.app()) as c:
        o = c.get(f"{B}/api/overview").json()
        assert o["take_drafts"] == 1 and o["open_gaps"] == 0
        listed = c.get(f"{B}/api/takes").json()["gaps"]
        assert [g["gap_id"] for g in listed] == [gid] and listed[0]["draft"]["sources"][0]["source"]
        r = c.post(f"{B}/api/takes/{gid}", json={"decision": "approve", "take": "Price on the outcome."})
        assert r.status_code == 200 and r.json()["gap"]["draft"]["take"] == "Price on the outcome."
        assert c.post(f"{B}/api/takes/{gid}", json={"decision": "approve"}).status_code == 400
        assert c.post(f"{B}/api/takes/gap_nope", json={"decision": "approve"}).status_code == 404
        assert c.get("/api/takes").status_code == 404
        ev = c.get(f"{B}/api/activity").json()["events"]
        assert any("published take" in e["summary"] for e in ev)
        assert any(e["tool"] == "record_take_draft" for e in ev)
    assert gw.takes.answer("pricing AI", k=1, fallback=False)[0]["text"] == "Price on the outcome."
    history = gw.store.document_history("takes")
    assert history[0]["saved_by"] == f"dashboard:take {gid}"


def test_duplicate_title_rejected():
    with pytest.raises(ValueError):
        takes_loop.append_take(TAKES, "Evaluating AI agents", "x")


def test_filter_lets_normal_frameworks_through():
    takes_loop.check_draft("Evaluating AI agents",
                           "Judge an agent on realistic tasks against a human baseline. Break the job into stages "
                           "and test recovery when the user changes course in 2026.")

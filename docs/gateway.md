# Agent gateway

A public front door that lets **other people's agents** interact with yours,
without ever touching your memory corpus.

```
visitor's agent ──MCP──► /mcp  (public tier)
                          ask_about_owner   ← answers only from your public profile
                          get_owner_take    ← answers only from your approved takes file
                          check_availability← free/busy blocks from your calendar feed
                          request_meeting   ┐
                          leave_message     ├► request queue (SQLite) ──► you approve
                          check_request     ┘
you ──MCP──► /<GATEWAY_OWNER_SECRET>/mcp  (owner tier)
                          list_requests · resolve_request
                          gateway_activity · preview_public_profile
```

## Why it is safe to expose

The guardrail is **what doesn't exist**, not what a prompt says.

- The gateway has no Qdrant URL or key and no OpenAI key. No input, however
  adversarial, can reach `search_memory` through it, because there is no path.
  A test fails the build if those credentials ever appear in its code.
- Public answers are whole sections of a markdown file you wrote
  (`gateway-profile.md`). No model generates them, so nothing is inferred
  from private context. HTML comments in the file are stripped.
- Owner tools are a separate MCP server on a secret path. They never appear
  in a public session's tool list.
- Nothing commits you. Meetings and messages are queued; the requester gets a
  `request_id` + `status_token` and sees your reply only after you resolve it.
- Visitor text is normalized (invisible and bidi characters stripped, lengths
  capped) and shown to you under an `untrusted` key. Treat it as data.
- Every call lands in an audit log with a trace id, the calling app's label,
  and a salted hash of its IP (raw IPs are never stored).
- Rate limits: 60 calls per 10 min and 5 queue writes per hour per IP, 100
  queue writes per day overall, 200 pending requests max. All tunable via env.
- The public endpoint is stateless: no server-side sessions to exhaust.

## Tools and permission levels

Every public response carries `permission`: `auto` (answered from material
you approved) or `queued` (filed for your decision).

| Tool | Permission | Source |
| --- | --- | --- |
| ask_about_owner | auto | `GATEWAY_PROFILE`, verbatim |
| get_owner_take | auto | `GATEWAY_TAKES`, verbatim; no match = "no approved take", never improvised |
| check_availability | auto | `GATEWAY_FREEBUSY_ICS_URL`, start/end times only |
| request_meeting | queued | visitor input |
| leave_message | queued | visitor input |
| check_request | auto | the requester's own request, token-gated |

### Availability feed

Use a feed that is free/busy only at the source. In Google Calendar: Settings
for your calendar → Access permissions → "Make available to public" with
"See only free/busy (hide details)", then copy the public iCal address into
`GATEWAY_FREEBUSY_ICS_URL`. The gateway also discards titles, attendees and
locations itself, but a free/busy-only feed means a leaked URL reveals nothing
either. Avoid the "secret address", which carries full event details.
`CORTEX_TZ`, `GATEWAY_WORK_HOURS` (default 09:00-17:00) and
`GATEWAY_WORK_DAYS` (default mon-fri) shape the answer.

## Triage: an agent reads first

The gateway is agent-to-agent, so you should not see every request. A third
tier, the triage tier at `/<GATEWAY_TRIAGE_SECRET>/mcp`, lets your own triage
agent list new requests and record a verdict (`escalate`, `digest`,
`suggest_decline`, `noise`), a one-line summary and a draft reply. It has no
tool to resolve, reply, or reach memory: the agent reads strangers' text, so it
gets nothing that acts on it. You see the triage on `list_requests` and send
a draft with `resolve_request` when you say go.

The triage agent's standing prompt is `services/gateway/triage_agent.md`. It
runs as a scheduled Claude task twice a day (a digest with push notification
only when something is noteworthy). Optionally set `GATEWAY_WAKE_URL` and
`GATEWAY_WAKE_TOKEN` to a Claude routine's API fire URL so each new request
wakes the agent at once. The payload is only the request id; the agent reads
the request itself through the triage tier. Wakes are capped at 20 an hour.

Autonomy is a dial, raised one capability at a time: draft-only today; later,
let the triage tier auto-send `suggest_decline` drafts or answer routine asks
inside a written policy, each as a separately granted tool.

## Instant pings

Every new meeting request or message pings the owner with
"name: subject · request id". Pick one channel (first configured wins):

- **SMS.** Set `GATEWAY_NOTIFY_SMS_TO` (your phone, E.164), plus
  `GATEWAY_TWILIO_SID`, `GATEWAY_TWILIO_TOKEN` and `GATEWAY_TWILIO_FROM`.
  US numbers need carrier registration (toll-free verification) before
  texts deliver, so allow a few business days.
- **Email.** Set `GATEWAY_NOTIFY_EMAIL` and
  `GATEWAY_RESEND_API_KEY`. One Resend API call sends a plain-text email
  (no HTML part) to your inbox, so the ping lands in the mail app you
  already have. The default sender `onboarding@resend.dev` needs no domain
  but only delivers to your Resend account's own address. Set
  `GATEWAY_NOTIFY_FROM` once you verify a domain. The subject is fixed text
  plus the request ID, never visitor text.
- **ntfy.** Set `GATEWAY_NTFY_URL` to `https://ntfy.sh/<long random topic>`
  and subscribe to it in the ntfy app. The topic name is the secret.

Visitor text only goes in the body, as plain
text, with links neutered and length capped. Contact details and message
bodies are never sent. After `GATEWAY_PINGS_PER_HOUR` (default 10) pings in
an hour you get one "paused" notice, then nothing until the hour rolls over.
Requests still queue normally.

Why not push into the Claude app? It has no inbound notification API. A
Claude Code routine can be fired over HTTP, but every ping would start an
agent session (usage cost, and visitor text in an agent's context), which
is the wrong tool for a doorbell.

## Rate limits and hosted agents

Hosted agents (claude.ai's connector proxy and similar) rotate through a pool
of IPs, so limits key on the caller's network (/24 IPv4, /48 IPv6) rather
than the exact address. The catch: every visitor coming through the same
hosted proxy shares one budget. Per-visitor limits arrive with phase 2
OAuth grants, which give each caller a real identity.

## Run it

Locally it is part of `docker compose up` on port 8303. Write your profile:

```bash
cp services/gateway/profile.example.md gateway-profile.md   # setup.sh does this
$EDITOR gateway-profile.md
docker compose up -d gateway
```

On Railway: new service from `services/gateway`, attach a volume at `/data`,
and set `GATEWAY_OWNER_SECRET`, `CORTEX_USER_NAME`, and `GATEWAY_PROFILE`
(the profile markdown inline). Do **not** give it `QDRANT_*` or
`OPENAI_API_KEY`.

## Discovery and outbound

The gateway has a public identity and can ask other agents questions on your
behalf. Both are off until you set a key.

**Discovery.** Three unauthenticated routes:

| Route | What |
| --- | --- |
| `/.well-known/agent-card.json` | A2A Agent Card: name, skills, and the MCP endpoint. JWS-signed when a key is set. |
| `/.well-known/jwks.json` | The public key that signs the card (`jku` in the signature header). |
| `/.well-known/http-message-signatures-directory` | The same key as a Web Bot Auth key directory. |

The card lists the MCP endpoint under `supportedInterfaces` with
`protocolBinding: "MCP"`. That binding is our convention, not part of A2A, so
A2A clients that don't know it skip it. A native A2A door is phase 2.

**Identity.** One Ed25519 key signs the card and every outbound request. Set
`GATEWAY_PUBLIC_URL` and the gateway creates the key on first boot at
`/data/signing.key` (mode 0600, on the volume) and reuses it, so the private
key never leaves the server. `GATEWAY_SIGNING_KEY` overrides it.
Outbound requests carry RFC 9421 HTTP Message Signatures in the Web Bot Auth
shape: `Signature-Agent: sig1="<GATEWAY_PUBLIC_URL>"`, covering `@method`,
`@authority`, `@path` and `signature-agent`, with a 5-minute expiry, a nonce,
and `tag="web-bot-auth"`. A valid signature proves the request came from the
holder of the key published at that origin, nothing more.

**ask_agent** (owner tier). Asks one question of another agent and returns
the reply under `untrusted`. Targets: a domain or URL with an Agent Card (A2A
v1.0 `SendMessage` or v0.3 `message/send`, JSON-RPC), or an MCP endpoint
ending in `/mcp`. On MCP it may call only read-only tools: a fixed list
(`ask_about_owner`, `ask_question`, ...) plus any tool the server marks
`readOnlyHint`. `leave_message`, `request_meeting` and other tools that carry
your words somewhere are always refused. It never follows redirects and
refuses hosts that resolve to private addresses.

**Policy.** `outbound_policy.example.yaml`, loaded from
`GATEWAY_OUTBOUND_POLICY` or `GATEWAY_OUTBOUND_POLICY_PATH`, enforced in
code: a kill switch, a mode per tool (`"off"`, `ask_me`, `auto`), a host
allowlist and denylist, hourly and per-target daily caps, and a question
length cap. No policy means outbound is off.

**Log.** Every outbound call is written to `outbound_calls` before it is
sent; if that write fails, nothing goes out. Rows are hash-chained, so an
edited, reordered or deleted row (other than the newest) shows up as
`chain_intact: false` in `outbound_activity`. Each target's card signing key
is pinned on first contact, and a changed key is flagged as `key_changed`.

## Context grants

Off unless `GATEWAY_GRANTS=on`. A grant is the middle tier between the public
profile and nothing: one named person's agent gets read access to a few briefs
you chose, until the grant expires (default 14 days, max 90), runs out of reads,
or you revoke it.

1. Draft a brief (a *slice*) in your own Claude session from your memory, and read it.
2. Publish it with the owner tool `publish_slice` (`## Heading` sections, 4,000 words max).
   Grantees see it word for word. Republishing makes a new version; the latest wins.
3. `create_grant(grantee, slices, days)` returns a connector URL, once. Send it yourself.
4. The grantee adds it as a custom connector. Their agent gets `list_slices`,
   `read_slice`, `ask_slice` and `leave_message`, nothing else.
5. `list_grants`, `grant_activity`, `extend_grant`, `revoke_grant` on the owner connector.

The token in the URL is stored only as a hash and is checked on every request,
so a revoke lands on the next call. Every slice served carries a per-grant
reference line, so a forwarded copy traces back to its grant. Like the public
tier, grants have no path into the memory corpus: they serve only published
slice text. The triage tier gets no grant tools.

The URL uses the origin you reached the owner connector on, so it routes
wherever your owner connector does, even if your public domain sits behind an
edge that forwards only `/mcp` and `/.well-known/`.

## Connect

- Visitors: `https://<gateway-host>/mcp`. Add `?client=<name>` so the audit
  log can tell apps apart (e.g. `/mcp?client=duet`).
- You: add `https://<gateway-host>/<GATEWAY_OWNER_SECRET>/mcp` as a connector
  and ask "what's in my gateway queue?" or "ask agentbin's echo agent hello".
- You, in a browser: `https://<gateway-host>/<GATEWAY_OWNER_SECRET>/` is the
  owner dashboard. See [dashboard.md](dashboard.md).

## Tests

```bash
cd services/gateway && pip install -r requirements.txt pytest && python -m pytest -q
```

## Roadmap

Phase 2 adds OAuth grants and a per-project collaborator tier, so a
coworker's agent can read context you publish for one shared project.
Phase 3 adds A2A tasks for long-running work that waits on your approval.
Outbound next: verify signatures on inbound calls (a visitor shows as a
verified agent of its domain), a native A2A endpoint, then `propose_meeting`.

# portfolio

Jeff's site at https://jeffnicholson.ai: one static page behind a small Caddy edge.

- `/` serves `index.html`.
- `/trial-by-machine` and `/trial-by-machine/privacy` serve two small static pages for
  Jeff's YouTube channel. Google's app settings link to them, so keep the URLs working.
- Every other path (`/mcp`, `/.well-known/agent-card.json`, the owner dashboard) is
  passed to `cortex-gateway` over Railway's private network with the original Host
  and X-Forwarded-For, so the gateway behaves exactly as it did when the domain
  pointed at it directly.

Railway: service `portfolio`, root directory `/services/portfolio`, watch pattern
`/services/portfolio/**`, custom domain `jeffnicholson.ai`.

`index.html` is generated from the design comp. Regenerate it from the comp rather
than hand-editing. The "talk to my agent" box is live: `talk.js` posts what the
visitor types to the gateway's `POST /api/ask` (same origin, proxied like `/mcp`;
see `services/gateway/site_ask.py`) and renders the answer, queue receipt, refusal,
or take gap that comes back. The page itself decides nothing.

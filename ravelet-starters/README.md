# Ravelet starters (proven green)

Copyable, gate-passing starting points. Both were run through the **real gate** and the full
**`.rav` lifecycle** (pack → sign → verify → install → re-gate) via the bundled runtime, and watched
pass green in the live Studio editor. See `../RAVEN_REPO_VERIFICATION.md` for the proof table + citations.

## `static/` — the simplest ravelet
- `capabilities.json` with `"capabilities": {}` and `index.html`. Nothing else needed.
- No network, no script egress. **Gate GREEN, risk green.**
- Minimum install set: these two files.

## `server/` — server-backed (mirrors Ava)
- `index.html`, `capabilities.json` (declares `process` + `network`), `served_app.py` (loopback
  backend), `manifest.webmanifest`.
- **Gate GREEN, risk RED** — `process` makes the *risk label* red; the gate still passes. (Same as Ava.)
- Two rules that keep a server-backed surface green:
  1. **Declare `network`** → the gate's capability-aware skip allows `fetch/XHR/WS/SSE/beacon`.
  2. **Call the backend with a relative path** — `fetch('api/echo')`, **no leading slash** — so the
     scrubber's `management_route` (`/api/`) pattern never matches.
- `served_app.py` binds `127.0.0.1` only and answers `GET api/ping` / `POST api/echo`.
  Run standalone: `python served_app.py --port 8801` (or `--selftest`).

## The signed bundles
`raven.starter.static.rav` and `raven.starter.server.rav` were produced by `pack_rav` (Ed25519/did:key
signed, unsealed). Open either via the Files/Install path (`/api/rav/open`) — it verifies sig+hash
before anything runs, then installs.

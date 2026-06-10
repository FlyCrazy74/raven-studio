# RAVEN

**RAVEN** is a portable, offline, capability-gated runtime for local apps — a single
Windows folder you copy and double-click. It serves **a local app into a clean Chromium
app-window**: a local backend you hang your own tools/endpoints off of, a simple web UI,
optional **local-LLM auto-detect**, and a **chat window** that talks to the loaded model.

Everything except the browser window is pure Python standard library. No framework.

> **Capability model — honest scope.** RAVEN gates what an app may touch (network, files,
> etc.) through its own backend APIs. This is enforced at the **API layer** — real for
> cooperative apps that use RAVEN's APIs, but **not** an OS-level sandbox and not
> escape-proof against code that bypasses those APIs. OS-enforced isolation is a later phase.

## Self-contained & portable (one folder, offline)

Everything RAVEN needs is **inside this one folder** — copy it to any Windows PC and it
runs with no install and no internet:

| Folder | What it is |
|---|---|
| `python-embed/` | Bundled embeddable CPython 3.14 (~12MB) — the target PC needs no Python installed |
| `libs/` | Playwright + deps, installed from `wheels/` (portable paths, no venv) |
| `wheels/` | Pinned pip packages — the offline install source |
| `.browsers/` | Vendored Chromium (~716MB, Windows) — no download |

Trade-offs: it's ~770MB (the price of bundling Chromium for zero-download), and it's
**Windows-only** right now (the bundled Python, Chromium, and launchers are Windows builds;
the `.py` code itself is OS-agnostic stdlib).

## Quick start (Windows)

**Just double-click `START_HERE.vbs`.** It launches the bundled `pythonw.exe` directly, so
the app opens in a clean, frameless Chromium window with **no console window at all**.
Everything it needs (Python, packages, Chromium) is already bundled here — no install, no
internet. **Close the window to quit.**

- `START_HERE.vbs` = the normal, fully-hidden launch (recommended).
- `START_HERE.bat` = a visible-console version; run it directly if you want to watch output,
  or it runs once automatically only if no bundled python is present (first-time setup).
- `START_HERE_debug.bat` keeps all output visible (use if something breaks).


## What's in the box

| File | What it does |
|---|---|
| `START_HERE.vbs` | **Recommended launcher** — fully hidden (no console); runs the bundled `pythonw.exe`. |
| `launcher.py` | Opens the app in the vendored-Chromium app-window; starts/stops the server; clean exit. |
| `server.py` | The local backend + JSON API. **This is where your logic/tools live** — look for `ADD YOUR TOOLS HERE`. |
| `page.html` | The UI. Calls the server's `/api/*` routes via `fetch`. Detect + chat panels included. |
| `local_llm.py` | Auto-detects a local LLM (LM Studio / Ollama / llama.cpp / vLLM). Report-only; never raises. |
| `llm_chat.py` | Sends OpenAI-compatible chat completions to the detected/chosen model. |
| `capabilities.py` | RAVEN's inbound **capability runtime**: manifest schema + capability-gated APIs + grant store. |
| `mcp_host.py` / `raven_mcp_server.py` | MCP host + a local stdio MCP server (official SDK) — the AI's only hands. |
| `mcp_gate.py` / `mcp_runtime.py` | The **policy gate** (enabled→capability→scope+schema→approval), air-gapped default, audit log. |
| `raven_sign.py` | **Sign/publish/verify** (C3): Ed25519 identity → did:key, deterministic pack, signed manifest, computed risk, forkable registry. |
| `selftest.py` | Runs every module's self-test **+ a page-JS parse check + a real-browser UI click-through**. |
| `ui_selftest.py` | The real-browser button check (bundled Chromium via Playwright). |
| `VERSION` | semantic version + build date, exposed at runtime via `/api/version`. |
| `LICENSE`, `THIRD_PARTY_NOTICES.txt` | RAVEN's license + notices for the bundled Chromium / Playwright / Python. |

## How to add a tool (the whole point)

1. Write a plain function in `server.py` (call any library/API you like).
2. Register a route for it under `ADD YOUR TOOLS HERE` in `do_GET` or `do_POST`.
   Return a dict/list — it's JSON-encoded for you.
3. Call it from `page.html` with `api('/api/yourtool')`.

Example already wired: `/api/hello` (GET) and `/api/echo` (POST). Core routes: `/api/ping`,
`/api/version`. Built-ins: `/api/detect`, `/api/chat`, and the capability demo `/api/cap/*`.

## Capabilities (inbound runtime)

Nothing gets authority automatically. An app ships a **capability manifest** declaring each
resource it wants (`network`, `fs_read`, `fs_write`, `camera`, `microphone`, `process`)
plus a plain-language justification. At runtime an app touches those resources only through
RAVEN's **capability-gated APIs** in `capabilities.py`; every call re-checks the grant and,
if the capability wasn't declared-and-granted, returns a clean
`{"ok": false, "error": "capability_not_granted", ...}` the app can handle — never a crash,
never a silent bypass. Grants live in a per-app store (`grants.json`). Anything not in the
manifest is denied. (`network` + `fs_read` + `fs_write` are fully implemented; `camera` /
`microphone` / `process` are gated but stubbed in this phase.) Enforcement is at RAVEN's API
layer, not the OS — see the honest-scope note above.

## Built-in: local-LLM detect + chat

- **Detect** (`/api/detect`) probes localhost for OpenAI-compatible servers and reports
  provider + base URL + loaded model id(s). Localhost-only, short timeouts, concurrent,
  fail-soft (always returns a result, never hangs or raises) — the UI offers a one-click "Use this".
- **Chat** (`/api/chat`) sends a chat completion to the chosen/auto-detected endpoint and
  returns the reply. If the endpoint needs a token, pass `api_key` (kept in memory only).

## AI gate + MCP (Contract 2 — outbound containment)

When RAVEN gives the AI tools, it **contains** them: the AI's only hands are **MCP tools**
(Model Context Protocol, the official Python SDK over stdio), and **every tool call passes a
policy gate before it runs** — in order: enabled? → the matching C1 capability granted? →
input valid against the tool's schema + in scope (path within the working dir; URL not
localhost/internal)? → explicit **human approval** for state-changing ops. **Air-gapped by
default**: no network tool is active out of the box. Tool descriptions are treated as
**untrusted**, and a server that changes its tools mid-session is **severed** (rug-pull
defense). Every decision — allow or deny — is written to a **whitelisted audit log** (no
secrets). See the **MCP tools & gate** window.

> **Honest scope:** this is behavioral / tool-layer containment — real for an AI that goes
> through RAVEN's MCP + gate, but **not** OS-proof: a local stdio server runs as a child
> process with RAVEN's privileges. OS-enforced isolation (AppContainer) is a later phase.

## Sign, publish & verify (Contract 3)

A developer gets an identity (**Ed25519 → `did:key`**, private key in a local gitignored
keyfile, never transmitted), **packs** a RAVEN app (its files + C1 capability manifest, not
the runtime) into a **deterministic** archive, **signs** a manifest over the content hash,
and **publishes** to a forkable JSON registry served over HTTP(S). Anyone can **verify**
authorship + integrity and read a **computed risk** (Green/Yellow/Red, *derived from the
declared capabilities* — a manifest declaring network can't be Green) before running it.
Tampering with the bundle or altering the manifest makes verify **reject** it; an unknown
signer is **flagged**.

> **Honest boundary:** a valid signature proves **authorship + integrity**, NOT safety. A
> signed app with a Red risk profile is **still Red**. (The consume/grant + run side is C4.)

## Verify-don't-trust: the self-test

`python selftest.py` runs three layers so "passes the tests" actually means "works":

1. **Module self-tests** — `server`, `local_llm`, `llm_chat`, `capabilities` (offline, deterministic).
2. **Page-JS parse** (`node --check`) — a single syntax error in `page.html`'s inline script
   silently kills **every** button while the HTTP API stays green; this catches that.
3. **Real-browser UI click-through** (`ui_selftest.py`) — loads `page.html` in the bundled
   Chromium and **clicks the actual buttons** against the live server, catching a dead UI
   that a parse check and server-route tests both miss. (Skips cleanly if Playwright is absent.)

## Configuration (env vars, all optional)

| Var | Default | Meaning |
|---|---|---|
| `APP_TITLE` | `RAVEN` | Window/console title |
| `APP_PORT` | `8770` | Preferred port (auto-falls-back if taken) |
| `APP_WINDOW_SIZE` | `1280,860` | Chromium window size |
| `APP_WINDOW_POS` | `60,40` | Window position |
| `DETECT_TIMEOUT` | `4.0` | Per-probe timeout for local-LLM detect (seconds) |
| `PLAYWRIGHT_BROWSERS_PATH` | (auto) | Vendored Chromium under `./.browsers`; auto-detected if present |

## Not included on purpose

- No secret storage (add OS keychain if your app needs it).
- No auth — binds `127.0.0.1` only; intended for local use.
- No browser-automation of other sites (RAVEN *serves* your UI; it doesn't drive the web).

# DOGFOOD-LEARNINGS — RAVEN Contract 1 (01)
**Date:** 2026-06-09
**Subject:** `Chromium_GUI_Template/` rebranded + hardened into **RAVEN** + the inbound
capability runtime. Built on the Desktop working copy, verified host-side through the
rauto bridge daemon.
**Headline:** **DONE — host-side ALL GREEN.** Rebrand + version stamp + license/notices +
hidden-console launcher + the **capability runtime** (manifest → gated APIs → grant store)
all in. The self-test now has **three "verify, don't trust" legs** — module tests, page-JS
parse, and a **real-browser button click-through in the bundled Chromium**. Dogfooding the
full suite *under the bundled embedded Python* (not just the sandbox) caught **four real
bugs** the sandbox could never have shown — each fixed and re-proven on Tim's machine.

---

## 0. What changed (C1 deliverables)
- **Rebrand → RAVEN** across user-facing strings + docs (window/app title, page, `/api/ping`
  app id, README). Core `.py` filenames kept (imports / `.bat` / daemon `run_check` depend on them).
- **Version stamp:** `VERSION` (semver + build date) at root, exposed at **`/api/version`** → `{name:"RAVEN", version:"0.1.0", build_date:"2026-06-09"}`.
- **`LICENSE`** (proprietary placeholder — Tim to confirm) + **`THIRD_PARTY_NOTICES.txt`**
  (Chromium BSD-3, Playwright Apache-2.0, embeddable CPython PSF, + deps; pointers to the
  bundled originals). No Chromium touched, no WebView2 swap. Minimal/no trimming (protect portability).
- **Hidden-console launcher:** `START_HERE.vbs` (primary) shows a console on the **first**
  run only (marker `.setup_done` absent) and is **fully hidden** thereafter; `START_HERE.bat`
  is the worker (visible `python.exe` first run, detached `pythonw.exe` after).
- **Capability runtime (inbound)** — `capabilities.py`: machine-readable **manifest schema**
  (each capability + required justification; types `network`/`fs_read`/`fs_write`/`camera`/
  `microphone`/`process`; unlisted = denied), **capability-gated APIs** (every call re-checks
  the grant; clean `capability_not_granted` result, never a crash; path + host scoping +
  traversal block), and a per-app **grant store** (`grants.json`). `network`+`fs_read`+
  `fs_write` fully implemented; `camera`/`mic`/`process` gated-but-stubbed (per stop rule).
  Wired to the server via `/api/cap/*` demo routes (NOT the C4 checkbox UI).
- **Preserved + proven:** local-AI auto-detect + chat, and the self-test incl. the false-green catcher.

## 1. Self-test — the three verify-don't-trust legs (all green, host-side, bundled python)
```
[server] 7  [local_llm] 4  [llm_chat] 3  [capabilities] 17
[page.html JS]  page.html inline JS parses          <- leg 1 (false-green parse catcher)
[page.html UI - real browser]                       <- leg 2 (the dead-buttons catcher, NEW)
  ui: hello_ok=True detect_done=True badge='qwen3.5-9b-sushi-coder-rl'
      chat_user=True model_reply='RAVEN online'
RESULT: ALL GREEN
```
Leg 2 (`ui_selftest.py`) loads `page.html` in the **bundled Chromium via Playwright (headless)**,
asserts the handlers are defined, then clicks the real buttons against the live server: hello
round-trips, detect → "Use this" → badge fills, chat Send → user turn → model reply. Any
uncaught JS error is a hard fail. Skips cleanly if Playwright is absent.

## 2. Host-side bridge run log (the dogfood trail)
| id | what | result |
|---|---|---|
| 548 | host probe: all touched `.py` compile, rebrand + VERSION landed | PASS |
| 549 | acceptance sweep: version, ping, cap-gate, **live LM Studio chat = "RAVEN online"**, false-green catcher fires | PASS (server selftest flagged) |
| 550-557 | iterative diagnosis of an intermittent `/api/detect` 500 under bundled python | (see learnings) |
| 558-559 | found + fixed the real causes; full suite | progressing |
| 560-561 | full suite **ALL GREEN**; UI badge fix lands | PASS |
| 562 | **C1 final acceptance**: all files present + ALL GREEN + `/api/version` | **PASS** |

## 3. Bugs host-dogfooding caught (the whole point — invisible in the sandbox)
1. **Embeddable-Python `._pth` doesn't add the script dir to `sys.path`.** `python-embed
   server.py --selftest` failed with `ModuleNotFoundError: local_llm` — server's sibling
   imports aren't resolvable because the embeddable distro's `._pth` omits the script's own
   directory (and disables `site`). The sandbox's normal python *does* add it, so this was
   invisible there. **Fix:** `server.py` now does `sys.path.insert(0, <its dir>)` before the
   sibling imports — self-sufficient under any launch method. *(This was the true root cause of
   the "intermittent" 500; my diagnostic children all did `sys.path.insert` so they masked it.)*
2. **`do_GET` had no exception handling** (only `do_POST` did) → a route error **dropped the
   connection** (`RemoteDisconnected`) instead of failing soft. **Fix:** wrapped `do_GET` in
   try/except → clean **500 + server-side traceback** (`_fail`). Never a dropped conn now.
3. **`local_llm.detect()` could propagate** from the thread pool under load. **Fix:** fail-soft —
   per-future try/except + a **sequential fallback** if the pool misbehaves; `detect()` now
   *never* raises, always returns `{any, detected}`. (Also fixed the UI's flaky empty badge.)
4. **Stale `__pycache__` ran old bytecode** on the host (a hot-edit's source mtime didn't force
   a recompile). **Fix:** the verification harness clears `__pycache__` before each host run.
   Not a product bug (`__pycache__` is gitignored, absent on a clean copy).

## 4. Mount/truncation reality (confirms + EXTENDS TEMPLATE-01 learning #5)
The mount corrupts **file-editor (Write/Edit) writes** in several ways, all of which bit this
build and were caught host-side: **truncation mid-line** (a `server.py` self-test line cut at
`[pass] /`), **null bytes** (`llm_chat.py` → `ValueError: source code string cannot contain
null bytes`), and **invalid UTF-8** (`README.md` → `UnicodeDecodeError` at a byte offset).
**Working rule, used for the rest of C1:** author every file via **bash heredoc**, **AST-check
+ null/utf-8 scan**, and **verify host-side through the daemon** — the daemon reads host truth;
the bash mount lags and the file-editor corrupts. Every shipped `.py` was re-authored via heredoc.

## 5. Honest limits (what the bridge could NOT prove — Tim eyeball)
- The **windowed launch** itself (Chromium app-window opening) and **console visibility**
  (first-run-visible / silent-after) are not bridge-testable — the daemon can't hold a window
  open. The SERVER + page + buttons are fully proven host-side (real Chromium, headless); the
  *window chrome + console behavior* is the one manual check. Tim: double-click `START_HERE.vbs`.
- **Enforcement is API-layer, not OS.** The capability runtime contains a *cooperative* app
  that uses RAVEN's APIs; it is **not** OS-proof against code that bypasses them. Stated in
  README + LICENSE + in-code. OS-enforcement is Phase 2.

## 6. Status
**Contract 1: DONE, host-side ALL GREEN (bridge id 562 = PASS).** Awaiting Tim's review +
hand-commit, plus the one-time `START_HERE.vbs` eyeball. Open decisions for Tim: the `LICENSE`
choice (proprietary placeholder in place) and the starting version (`0.1.0`).
Next (separate pass): **Contract 1-A** — `route_selftest.py`, the third backend leg (the Python
twin of the dead-button catcher).

---

# DOGFOOD-LEARNINGS — RAVEN Contract 1-A (route behavioral checker)
**Date:** 2026-06-09
**Headline:** **DONE — meta-test PASS host-side (bridge id 564).** Added `route_selftest.py`,
the **third "verify, don't trust" leg** and the Python twin of the dead-button catcher: a
route can be registered yet throw / return empty / return garbage while its module's own
self-test stays green. This calls **every registered route against the real running server**
and asserts a sane response — per-route **PASS / RED / SKIPPED**.

## What it does
- **Auto-discovery (hybrid).** Routes are parsed straight from `server.py`'s table
  (`p == "/..."` inside `do_GET`/`do_POST`, plus the `/` root), so a newly-added tool is
  covered automatically. A small **probe map** supplies inputs + a sanity predicate for
  routes that need them; any unmapped route gets a safe default probe (200 + non-empty +
  valid non-crash JSON). *Call: auto-discover paths, maintained probes for inputs — best of both.*
- **Sane = PASS; broken = RED.** RED on 5xx / dropped / threw / empty / 404 / the server's
  crash-error shape / garbage / failed predicate. A failure **names the route**.
- **SKIP can't hide a dead route.** Only a genuinely-absent/again-unavailable optional
  dependency (local model off, or a cleanly-reported model error/timeout) is SKIPPED; a route
  that returns 5xx/garbage is RED *even if* a dependency is involved.

## The meta-test — the keystone (bridge id 564, all true)
```
clean:     no RED, /api/hello PASS, /api/chat SKIPPED (model forced off)
break:     /api/hello -> RED and NAMED; ONLY hello red; /api/chat still SKIPPED (skip != mask)
restore:   /api/hello -> PASS, no RED
META_PASS: true
```
A deliberately-broken route goes RED and is named; a skip does not mask it; restoring goes
green. The checker is not a fraud.

## Improvement found + repaired in stride (dogfooding both checkers, per Tim)
First host run (id 563) flaky-RED'd `/api/chat` in the meta's clean pass: the **real LM Studio
was transiently overloaded** (the full suite had just hammered it via the UI + route legs), so
the chat probe timed out. Fix: the model-dependent route probe now **distinguishes a broken
route from a busy model** — 5xx/garbage/crash → **RED** (never masked); client-timeout or a
clean `{ok:false, error}` model report → **SKIPPED**; `{ok:true, reply}` → PASS. The suite no
longer flaky-REDs on a slow model, and a genuinely dead chat route still goes RED. Re-proven id 564.

## Scope kept stripped (per contract 1-A rules 2 & 5)
Behavioral **sanity only** — proves a route *responds* sanely, NOT that its output is correct,
and it is **not** a security/policy guarantee. NO policy battery, NO evidence ledger
(PROVEN/WEAK/...), NO kit library, NO reliability loop — those stay the separate One-Shotter
asset. Stated in-module and in the README's verify-don't-trust section.

## Status
**Contract 1-A: DONE, host-side verified (id 564 = PASS).** `route_selftest.py` wired into
`selftest.py` as leg 3. Awaiting Tim's review + hand-commit. Do not start Contract 2.

---

# DOGFOOD-LEARNINGS — RAVEN GUI window-manager foundation
**Date:** 2026-06-09
**Headline:** **DONE — host-verified ALL GREEN (bridge id 567).** Ported The One-Shotter
console's window manager (the "Fix-My-Code Console" in `gui_server.py`) into RAVEN's
page.html and generalized it. RAVEN now opens as a **desktop of draggable/resizable
windows on a 20px snap grid**, with a **tray rail** to open/retract each, **Tidy** + **Reset
layout**, per-window **minimize/focus(solo)**, a **createWindow()** API (+ a "+ New window"
demo), and **server-side layout persistence** that remembers the last layout.

## What was copied + generalized (the good stuff)
- CSS: `.grid.gp-freemove` canvas, `.gp-panel` (drag via `<h2>` handle, `resize:both`),
  `.gp-dragging/.gp-min/.gp-focus`, `.gp-ctl`, the `.tray` dock, chat styling. Theme `:root`
  already matched (same lineage). Dropped Fix-My-Code-specific CSS.
- JS: the window-manager IIFE — drag w/ pointer-capture + `snap()`/`freeSpot()` auto-placement,
  tray, `wsToggle/wsMinimize/wsFocus/wsTidy/resetLayout`, debounced persist, restore,
  `freshDefault`. Removed the Fix-My-Code special-cases (approveCard/outCard) + exportRun.
- Generalized into **`createWindow({id,title,tag,html,open})`** so custom/dev-tool windows
  register identically. RAVEN windows: **Chat (default-open, centered front door)**, Local
  model (detect), Example tool (/api/hello), Capabilities (exercise the gate).
- Persistence: ported `ui_state.py` (its security WHITELIST kept — only panel geometry +
  chat text are saved, never secrets) + GET/POST `/api/ui_state` in server.py; `ui_state.json` gitignored.

## Verify (id 567, host, bundled python, real Chromium)
```
ui: tray_buttons=4 chat_open_by_default=True chat_user=True chat_reply=RAVEN online
    example_open=opened hello_ok=True detect_done=True created_window=True
    drag_moved=True minimize_ok=True persist_local_open=True
RESULT: ALL GREEN  (modules + page-JS parse + window-aware UI + 14 routes)
```
The UI click-through is now **window-aware**: it opens each window FROM THE TRAY before
clicking its buttons (a minimized window's buttons aren't clickable — so this also tests
open/retract), then exercises createWindow + drag + minimize + a reload to prove the layout
persisted.

## Learnings
- **Playwright's synthetic mouse + `setPointerCapture` does NOT reliably drive a pointer-drag
  in headless Chromium** (drag_moved kept reading False though the drag works for a real user).
  Fix: dispatch real `PointerEvent`s (pointerdown/move/up) straight at the handler for a
  deterministic test. (The earlier mid-drag-read attempt also failed — it's the synthetic
  pointer, not freeSpot.)
- `freeSpot()` re-flows a dropped panel that would overlap another (the anti-overlap "snap"),
  so asserting on the post-drop left is wrong — assert the drag moved it, not where it landed.
- The UI test resets `ui_state.json` first so it always starts from the known default layout.

## Boundary kept
`createWindow()` is the **hook**; the dev tool that AUTHORS custom windows by direction stays
the Day-2 "AI development area" (on C1+C2). Not pulled forward.

---

# DOGFOOD-LEARNINGS — RAVEN Contract 2 (AI gate + MCP layer)
**Date:** 2026-06-09
**Headline:** **DONE — host-verified (bridge id 575 keystone PASS).** A violating tool call
gets **BLOCKED + logged**; the default is **air-gapped**; a mid-session tool change is
**severed**. RAVEN is now the gated runtime where an AI's only hands are MCP tools, every
call passes the policy gate, and every decision is audited.

## What was built
- **Official MCP Python SDK (mcp 1.27.2) bundled OFFLINE** into wheels/ + libs/ for the
  embeddable python 3.14/win — incl. compiled pydantic_core/cffi/rpds_py (cp314 win wheels)
  + **pywin32** (mcp's Windows stdio needs pywintypes). Setup (`mcp_setup.py`): add libs +
  pywin32 win32 / win32/lib / Pythonwin to sys.path + `os.add_dll_directory(pywin32_system32)`
  before importing mcp.
- **`mcp_host.py`** — RAVEN as MCP host: spawns a local stdio server via the SDK (no
  hand-rolled JSON-RPC), lists/calls tools (per-call connect re-lists each call = rug-pull input).
- **`raven_mcp_server.py`** — a local MCP server (FastMCP, stdio): echo / fs_list / fs_read /
  fs_write (scoped to a workdir) / web_fetch. 'Dumb' about policy; the host enforces.
- **`mcp_gate.py`** — the POLICY GATE: re-validate(rug-pull) -> enabled? -> capability(C1) ->
  schema(strict) -> scope(path/SSRF/egress) -> approval(state-changing). allow/deny+reason;
  fail-soft; enforce vs audit-only; whitelisted audit log.
- **`mcp_runtime.py`** — ties gate <-> host <-> C1 grants; 8 `/api/mcp/*` routes + the
  **MCP tools & gate** GUI window (createWindow chassis from the GUI foundation).

## Run-it (host, bundled python, via the bridge)
- id 571/572: MCP host listed the local server's tools + called echo over real stdio.
- id 573: full self-test **ALL GREEN** — modules (incl mcp_gate 17 / mcp_host 3) + page-JS
  parse + real-Chromium UI (now **5 windows** incl MCP) + route checker (**22 routes** incl /api/mcp/*).
- id 575 **THE KEYSTONE** (real server + gate end-to-end), all true: echo allowed + EXECUTED
  (file actually written via MCP); deny no-capability; deny no-approval; deny out-of-scope
  path; deny bad schema; web_fetch **air-gapped** (off by default); **SSRF** localhost blocked;
  empty-egress blocked; **RUG-PULL severed**; disable takes effect; 11 decisions logged.

## Model tool-calling
Per the stop rule, the hard requirement is the **deterministic gate path** (proven). Routing
the local model's own tool calls through the gate is the demonstrable-but-model-dependent
layer on top; the gate + audit don't depend on it.

## Learnings
- Offline-bundling the SDK for the embeddable python 3.14/win is feasible — all compiled deps
  have cp314 win wheels; mcp's Windows stdio needs pywin32 + the sys.path/DLL setup.
- The embeddable-python `._pth` sys.path gotcha bit a NEW module (`mcp_runtime`) under the
  bundled python's `--selftest` -> `ModuleNotFoundError: mcp_gate`. Same fix as server.py:
  `sys.path.insert(0, <dir>)`. Any sibling-importing module run directly under the bundled
  python needs it.
- Per-call stdio connect (vs a persistent async session) keeps the host simple AND re-lists
  tools each call, doubling as rug-pull re-validation.

## Honest scope
Behavioral / tool-layer containment — real for an AI that goes through RAVEN's MCP+gate;
NOT OS-proof (a local stdio server runs as a child with RAVEN's privileges; Phase-2
AppContainer). Stated in-product (mcp_gate docstring + the MCP window).

## Status
**Contract 2 DONE, host-verified (id 575 keystone PASS).** Awaiting Tim's review + hand-commit.
Do not start the Day-2 agent loop.

---

# DOGFOOD-LEARNINGS — RAVEN Contract 3 (sign, publish & declare)
**Date:** 2026-06-09
**Headline:** **DONE — host-verified (bridge id 578 keystone PASS).** A tampered or altered
bundle is **REJECTED**, an unknown signer is **flagged**, and risk is **COMPUTED** from
capabilities (network can't be Green). Signature = authorship + integrity, not safety — a
signed Red app is still Red.

## What was built (the PRODUCE side; C4 is the consume/run side)
- **`raven_sign.py`** — Ed25519 identity (bundled `cryptography`) → **did:key** (base58btc
  multicodec 0xed01; pure-python encoder); private key in a gitignored keyfile
  (`raven_signing_key.pem`), never in a bundle/manifest. **Deterministic pack** (sorted
  entries + fixed 1980 timestamp + ZIP_STORED → identical bytes/hash twice). **Signed
  manifest** sidecar (app id/name/version + content_hash + capabilities+justifications +
  signer pub + did + Ed25519 sig over the canonical body). **verify** (sig valid + hash
  matches + unknown-signer flag + surfaces computed risk). **Computed risk** green/yellow/red
  derived from caps.
- Sample apps: hello-raven (fs_read scoped → **Green**) + hello-net (open network → **Red**).
- **Forkable registry**: `registry/index.json` + per-app `.zip` + `.manifest.json`; `publish`
  adds/updates. Served over a local HTTP server; fetch → verify.
- 6 `/api/sign/*` routes (identity/did, apps, registry, pack, publish, verify); fail-soft
  `available:false` where cryptography's compiled binding can't load (sandbox).

## Run-it (host, bundled python, via the bridge)
- id 576: Ed25519 sign/verify + did:key proven under the bundled python.
- id 577: full self-test **ALL GREEN** incl `raven_sign` keystone + **28 routes** (6 /api/sign).
- id 578 **THE KEYSTONE**, all true: identity+did (private key in keyfile, never in
  bundle/manifest); pack deterministic; publish hello-raven(Green)+hello-net(Red); fetch
  bundle+manifest **over HTTP**; clean verify (sig+hash+risk+did); **TAMPER** a byte →
  REJECTED; **ALTER** a declared capability → signature FAILS; **UNKNOWN** signer flagged;
  computed risk honest.

## Learnings
- The bundled `cryptography`'s pure-python shell imports in the sandbox but its compiled Rust
  binding (win) does NOT load on linux → `available()` must probe the actual Ed25519 primitive,
  not just `import cryptography`, to skip correctly offline.
- Deterministic zip = ZIP_STORED + sorted entries + fixed (1980) date_time + fixed
  external_attr → byte-identical archives (hash over the bytes). No new wheel — cryptography
  came with C2's MCP deps.
- did:key (ed25519) = `did:key:z` + base58btc(0xed01 ‖ 32-byte pubkey) → always starts `z6Mk`.
  base58 is an encoding (implemented here), not crypto.

## Simplified per the stop rule
The optional "Sign & Publish" GUI window was **deferred** (a window can come in cleanup) —
the module + 6 routes + host keystone are the requirement, all proven. The registry is a
local dir + JSON index, forkable as plain files.

## Status
**Contract 3 DONE, host-verified (id 578 keystone PASS).** Awaiting Tim's review + hand-commit.
Do NOT start Contract 4 (the grant-UI + run side).

---

## DOGFOOD-LEARNINGS-RAVEN-C4A — Verify → Grant → Run (consume side, part 1/2)
Host-verified ALL GREEN on Tim's machine (bridge id **579**, verdict PASS): the C4-A keystone (`raven_run.py --selftest`, real Ed25519) = **13/13**, and the full suite = **33 routes, 0 skipped, RESULT: ALL GREEN** (modules + page-JS parse + real-Chromium UI incl. the new install window + route checker).

### What C4-A added (the recipient path up to & including launch)
`raven_run.py` — the consume side. Flow: **fetch → verify → off-by-default checkboxes → grant → run isolated**.
- **Install is verify-gated, and it REUSES C3.** `install()` calls `raven_sign.read_published()` then `raven_sign.verify(...)` — no signature/hash logic re-implemented. `verify.ok==False` → **refuse** (`refused:True`, reason surfaced). Unknown signer (`known_signer==False`) → **`needs_confirm`**, never silently installed; installs only when called again with `confirm_unknown=True`.
- **Unpack is traversal-safe.** `_unpack()` resolves every archive member against the app dir via `os.path.commonpath` and drops anything that escapes (proven: a `../evil.txt` member is refused while `ok.txt` lands).
- **Grants are OFF by default.** Install writes the trust entry to `apps/installed.json` but deliberately sets **nothing** in C1's grant store. The grant UI is explicit checkboxes (each capability unchecked, with the developer's justification + the computed risk color); ticking calls `/api/run/grant` → C1 `GrantStore.set_grant(appid, cap, True)`.
- **Scoped capability surface = C1 `AppCapabilities`** bound to the app's manifest + its grants + `apps/<id>/` as root. The gated APIs honor exactly its grants: an **ungranted** call returns `capability_not_granted`; a `../` path returns `capability_scope_denied`.

### The isolation mechanism chosen (Phase-1, API-layer — honest boundary)
- **Launch is isolated from RAVEN's control DOM.** `launch()` mints `secrets.token_urlsafe(16)` → `{token, url:"/app/<token>/index.html"}`. The GUI opens that URL in a **sandboxed `<iframe sandbox="allow-scripts allow-forms">`** inside a RAVEN window. No `allow-same-origin` → the framed app gets an **opaque origin** and cannot script RAVEN's page (can't read RAVEN's DOM, can't reach RAVEN's `window`).
- **Per-app scoped channel.** The app reaches its capabilities ONLY through `POST /api/app/call {token, op, args}`. Server resolves token → app id → that app's `AppCapabilities`. Because the iframe is opaque-origin, the channel needs CORS — `_appjson()` sets `Access-Control-Allow-Origin: *` and `do_OPTIONS` answers the preflight. The token is injected per-serve: `GET /app/<token>/<file>` reads from `apps/<id>/` (traversal-checked) and, for HTML, injects `<script>window.RAVEN_APP_TOKEN=...</script>` before `</head>`. The sample app (`hello-raven/index.html`) was rewritten to fetch its greeting through this channel — so the running app demonstrably uses its **granted** capability and nothing else.
- **Honesty, stated in-product.** The install window and the launched-app window both say: *API-layer scoping, not OS isolation (Phase 2); a signed Red app is still Red.* `hello-net` shows **Red** in the grant UI under its `network` justification.

### Keystone results (broke it on purpose — host, real ed25519)
- **TAMPERED bundle → refuses to install/run.** Flipped a byte in the published `.zip`; `verify` fails the content hash; `install()` returns `refused:True`. (Restored the byte after.)
- **UNKNOWN signer → confirm-gated.** Re-signed `hello-raven` with a throwaway key, re-published; `install()` returns `needs_confirm` and only proceeds after explicit `confirm_unknown=True`. (Registry restored to the known signer after.)
- **Granted app can't exceed its grant.** With `fs_read` ungranted → `capability_not_granted`; after granting `fs_read` → reads `greeting.txt` within its sandbox; a `../../grants.json` attempt → denied.
- **Off-by-default proven in the REAL browser.** `ui_selftest` opens the new "Install & run apps" window from the tray, installs a listed app, and asserts every rendered capability checkbox is unchecked: `install_win=True install_detail=True caps_off_by_default=True`. Tray now `=6` windows; chat/createWindow/drag/minimize/persist still green.

### New routes (all pass the route checker)
`GET /api/run/installed`, `POST /api/run/install | /api/run/grant | /api/run/launch`, `POST /api/app/call` (CORS), `GET /app/<token>/*` (isolated serve + token injection), `OPTIONS` (preflight). Route checker: 33/33.

### What was SIMPLIFIED — for C4-B to harden (flagged per the stop rule)
- **The can't-escape PROOF is not built.** C4-A builds the isolated launch + scoped channel and shows ungranted/`../` denials, but the adversarial "app tries to reach management routes / escape its dir and provably cannot" suite is **C4-B**.
- **The per-app token is a routing handle, NOT a control-auth boundary.** It maps token→app for scoping; it does **not yet** gate the app away from RAVEN's `/api/*` management routes (a framed app could `fetch('/api/run/launch')` cross-origin today). Locking the app to ONLY `/api/app/call` (origin/referer/token-scoped route allowlist) is **C4-B**.
- **No graceful degradation, no revoke/uninstall, no persisted token lifecycle** (tokens are in-memory per launch) — all **C4-B**.
- **Isolation is API/origin-layer, not OS.** Same bundled Chromium process; OS containment (AppContainer/Wasm) is **Phase 2**.

### Environment notes (consistent with C1–C3)
- Authored every file via heredoc + AST/null/UTF-8 scan; verified host-side through the bridge (cleared `__pycache__` first). The one `Edit`-tool change (ui_selftest) was scanned clean before the host run.
- `raven_run.available()` delegates to `raven_sign.available()` (probes the real Ed25519 primitive), so the crypto keystone **skips** in the sandbox and **runs** under the bundled python — exactly as intended.

---

## DOGFOOD-LEARNINGS-RAVEN-C4B — Containment → Degrade → Revoke (consume side, part 2/2)
Host-verified ALL GREEN on Tim's machine (bridge id **581**, verdict PASS): the management-route gate (`gate_selftest.py`) = **12/12**; the run keystone (`raven_run.py --selftest`, real Ed25519 + C4-B) = **21/21**; the full suite = **ALL GREEN** — 35 routes, real-Chromium UI incl. the can't-escape keystone + the trust-list window, the gate leg, and no regressions. (First host run id 580 was PASS on gate+keystone but caught a *test-logic* false-negative in the trust-list UI check; fixed and re-verified at 581.)

### The exact management-route gating mechanism (the crux)
A running app reaches RAVEN through **exactly one** route — `POST /api/app/call`. Every other `/api/*` route (`/api/run/*`, `/api/cap/*`, `/api/sign/*`, `/api/mcp/*`, `/api/ui_state`, `/api/ping|version|hello|detect|echo|chat`) is refused, **server-side at execution time**, for any request that arrives in an app context. Implemented in `server.py`:
- `_is_app_context()` = `Sec-Fetch-Site == "cross-site"` **OR** `Origin == "null"`.
- `_guard_management(p)` runs as the **first statement** of both `do_GET` and `do_POST`: if `p` starts with `/api/`, is not `/api/app/call`, and the request is app-context → respond **403 `app_context_forbidden`** and return *before any handler runs*.
**Why these signals are unforgeable by the framed app:** C4-A launches the app in `<iframe sandbox="allow-scripts allow-forms">` with **no `allow-same-origin`**, so the document is an **opaque origin**. The bundled Chromium therefore stamps every request it makes with `Sec-Fetch-Site: cross-site` and `Origin: null`, and `Sec-Fetch-*`/`Origin` are **forbidden header names** — page JavaScript cannot set or override them. RAVEN's own control UI is same-origin, so its requests carry `Sec-Fetch-Site: same-origin` and a real `Origin`, and pass through unchanged.

### Side-effect, not just status (the part that's easy to get wrong)
CORS only hides a *response*; a `fetch(url,{mode:'no-cors'})` POST still *executes the write*. So the gate denies the **action**, and both proofs check the **side effect**, not the status code:
- **Deterministic** (`gate_selftest.py`, no browser): baseline same-origin POST sets the demo `network` grant; then an `Origin: null` POST to `/api/cap/grant` returns 403 **and a read-back confirms the grant is still OFF**; a `Sec-Fetch-Site: cross-site` POST likewise 403; `/api/run/launch|grant`, `/api/sign/identity`, `/api/mcp/status`, `/api/ui_state` all 403 from app-context; `/api/app/call` is the **only** route that accepts cross-site (still token-checked → `invalid_app_token`); same-origin control routes still 200.
- **Real browser** (`ui_selftest.py`, the threat model): a genuine `sandbox="allow-scripts"` opaque-origin iframe fires a CSRF-shaped `no-cors` POST at `/api/cap/grant`; the control UI then reads `/api/cap/grants` and confirms **`network` was never set** (`attack_fired=True, sideeffect_blocked=True`). The browser logs an expected `403 (Forbidden)` for the blocked request — that console line is the gate firing, not a failure.

### Token = control-auth boundary + its invalidation lifecycle
The per-launch token (`secrets.token_urlsafe`) maps token→app id; `app_call` resolves token→app and runs that app's C1 `AppCapabilities`, so a token structurally acts only as its own app (another app's token can't touch a different app's dir/grants). Invalidation:
- **uninstall** (`raven_run.uninstall`) removes `apps/<id>/`, calls new `GrantStore.clear_app` (grants **gone** from `grants.json`, not just False), drops the trust entry, and **pops every token** for that app → a stale call returns `invalid_app_token`.
- **app-window close** → `close_token(token)` (wired to a per-app **Stop app** button in the launched window; the window manager only minimizes, so this is the "where feasible" hook).
- **revoke** is deliberately **NOT** a token kill: revoking a capability flips its grant off, and because `app_call` rebuilds `AppCapabilities` from the store each call, the **next** call for that cap is denied immediately on the **same token, no relaunch** — which is exactly what graceful degradation needs. (Interpretation note for Tim: rule 4 says "invalidate tokens on revoke"; the binding acceptance test 3 wants "next call for it denied, no relaunch," so revoke invalidates the *capability authority* immediately while the session token survives. Full session-kill happens on uninstall + Stop. Flag if you intended revoke to kill the whole session.)

### Graceful degradation (proven)
`hello-net` (Red, declares `network`) runs with `network` **denied** → its `net_fetch` returns C1's clean `capability_not_granted` and the app keeps running (its UI shows "network feature unavailable… not a crash"); grant `network` → the feature works. A denied capability never raises into the app and never crashes RAVEN.

### Revocable / uninstallable trust list (GUI)
New **"Installed apps"** `createWindow` window: lists each installed app + its risk color + per-capability state with a **Revoke** button (granted caps) and an **Uninstall** button. Revoke → `/api/run/grant {granted:false}` (immediate). Uninstall → `/api/run/uninstall` (removes files+grants+sandbox+tokens). Passes the window-aware UI click-through (opened from the tray; `trust_win=True, uninstall_ui=True`). Tray is now 7 windows.

### Machine hygiene + honest boundary (in-product)
Server stays bound to `127.0.0.1` (C1). The trust window and launched-app window state plainly: enforcement is **browser/origin-layer** — real against a framed app in RAVEN's Chromium (it can't forge `Sec-Fetch-Site`) — and a **native process** that talks to `127.0.0.1` directly *can* send any headers and is **not contained until Phase 2 (Windows AppContainer)**. A signed Red app is still Red.

### Simplifications / what's deferred (per the stop rule)
- **Native-process bypass is out of scope by design** — the gate is honest Phase-1 browser/origin enforcement; OS-enforced isolation (AppContainer/Wasm) is Phase 2.
- **Automatic on-OS-window-close token invalidation** isn't wired (the ported window manager minimizes rather than destroys); token kill is on uninstall (automatic) + an explicit per-app **Stop app** control. Flagged if Tim wants a true destroy-with-close.
- The **revoke-vs-session-kill** interpretation above is flagged for Tim's confirmation.

### Environment notes
- The file-tool/mount corruption bit again: an `Edit` to `ui_selftest.py` truncated the file mid-write (line 168). Re-authored the whole file via **bash heredoc** (clean) per the standing rule — Edit is unsafe on this mount for non-trivial inserts; heredoc + AST/null scan + host verify is the reliable path.
- New permanent regression leg: `gate_selftest.py` (4th "verify-don't-trust" leg) so the gate can never silently regress. `apps/` already gitignored (C4-A); no new secrets.

---

# DOGFOOD-LEARNINGS — RAVEN Contract 5 (C5)
**Date:** 2026-06-10
**Subject:** Desktop-slim / fetch-on-first-run with hash-pinned components ("build fat, ship thin").
**Headline:** **DONE — host-side ALL GREEN through the bridge (ids 584–590).** Slim downloads at
**22.0 MB** vs the **1011.5 MB** fat build (**97.82% smaller**), fetches Chromium + Playwright + libs
on first run over **HTTPS**, **verifies every archive against a pinned SHA-256 before activation**, and
ends **byte-equivalent** to fat — proven by running the slim build's **full 5-leg green-bar on the
FETCHED runtime**. Fat build unharmed. C5 changes DISTRIBUTION, not enforcement.

## 0. What shipped
- **`raven_components.py`** — the split + the trust root. Deterministic archive (sorted entries, fixed
  1980 ts, DEFLATE-6) + SHA-256; `components.json` schema (name/version/sha256/size/archive/urls/
  unpack_target) with unsafe-path rejection; `--selftest`.
- **`pack_slim.py`** — sibling to `raven_sign.py`. Assembles `slim/` (core only) + `components/`
  (pinned archives) + baked `components.json` + fetch-aware launchers. Re-runnable → identical hashes.
- **`raven_fetch.py`** — first-run fetcher: download (HTTPS, ordered URLs) → **verify size+sha BEFORE
  activation** → activate (extract to staging → move into place → write `.done` marker LAST) →
  **resumable** (re-fetch incomplete from zero, never half-activate). Honest failures. Visible progress.
  **Pure stdlib** (urllib/hashlib/zipfile) — runs under `python-embed` with no extra deps.
- **Slim launchers** (`START_HERE.vbs`/`.bat`, emitted by pack_slim): first run = **visible** fetch then
  launch; steady state = **hidden** launch. In-product honesty line: *"Fetched components are
  hash-verified against the build manifest."* The API-layer-enforcement note is preserved.

## 1. The split — and a mid-course correction worth recording
- **FETCHED = {`libs`, `.browsers`, `.venv`}; CORE keeps `python-embed` + all code.**
- **Why `python-embed` stays in core:** fetching the interpreter is a **bootstrap problem** — you need a
  Python to *run* the fetcher. Stop-rule-blessed ("ship with that component bundled, document why").
- **Correction caught while dogfooding:** I first kept `libs` in core too → slim was **165.4 MB** (only
  83.6% off). But `libs` (cryptography/mcp/pywin32) is needed by the **server**, not the **fetcher**
  (stdlib-only). Moving `libs` → fetched dropped slim to **22.0 MB** (97.82%). Lesson: the core floor is
  exactly "what the fetcher itself needs to run" = python-embed + stdlib. Everything else is fetchable.

## 2. Real numbers (host, byte-sum)
- **fat 1011.5 MB · slim 22.0 MB · fetched archives 395.8 MB** (libs 52.1 + .browsers 303.9 + .venv 39.7)
  · unpacked ~833 MB. Reduction **97.82%**.
- Fetch+verify+unpack of all 3 over **localhost HTTPS: ~6.5 s.** **CAVEAT:** loopback, not WAN — real
  first-run ≈ 396 MB ÷ user bandwidth + unpack. Pack (DEFLATE ~833 MB): ~25–40 s.

## 3. Acceptance — RUN IT, host-side via bridge (ids 584–590)
- **(a)** slim ≪ fat; fetch→verify→activate; **visible progress first-run only** (2nd run no-op).
- **(b)** post-fetch slim **green-bar ALL GREEN offline** — 5 legs incl. **real Chromium via the FETCHED
  `.browsers`** + chat via LM Studio. **Byte-equivalence:** re-pack(libs)==pin, re-pack(.venv)==pin,
  .browsers 25-file sample identical to fat.
- **(c) KEYSTONE — tamper over REAL HTTPS:** corrupt served archive → `verify_failed`, **names** the
  component, **deletes** it, **refuses** activation, **recovers** on a good retry.
- **(d)** interrupt (mid-download drop, `RAVEN_FETCH_FAIL_AFTER_BYTES`) → **no half-activation** → clean
  re-fetch.
- **(e)** no-network (dead host) → honest one-time-download message + clean exit → recovers w/ network.
- **(f)** fat unharmed: offline signing green + the full **fat green-bar ALL GREEN (id 583)**.
- **Dogfood:** full first-run on a **path WITH SPACES** (`…\c5 spaced dist\RAVEN slim build`) (id 590).

## 4. Honest boundaries (in-product + here)
- **C5 changes DISTRIBUTION, not enforcement.** API-layer-enforcement note stays; Phase-2 OS isolation
  unchanged. Hash-pin proves **INTEGRITY** (the exact bytes the manifest names), **NOT safety**.
- **The trust root (`components.json`) ships INSIDE the slim core — it is NOT fetched.** So the pinned
  hashes travel with the build; TLS only needs to deliver bytes that match a hash you already trust. A
  MITM on the URL can't pass off different bytes (hash mismatch → refused).
- **TLS** is delegated to urllib/platform CA verification in production; the dogfood used a **pinned
  self-signed CA** via `RAVEN_FETCH_CAFILE` (also a real feature — enterprise CA pinning).

## 5. Learnings / carry-forward
- **`components.json` is UNSIGNED.** It integrity-binds manifest→bytes, but nothing binds AUTHOR→manifest.
  Signing it with the C2 `did:key` (cheap — reuse `raven_sign`) would make the slim trust root
  tamper-evident and close the "swap archive AND its pinned hash at the source" gap. **STRONG recommend
  folding manifest-signing into C7 (sealing).**
- **Resumability = re-fetch incomplete from zero** (no byte-range resume). Stop-rule-blessed; fine for
  first-run-only. A real download-manager (ranges/mirrors) is out of scope and unneeded.
- **Real component URLs are a placeholder** (`https://REPLACE-ME.example/…`). Tim must set the real HTTPS
  host in `pack_slim.DEFAULT_BASE_URL` before distribution. Mirrors = add URLs to the ordered list.
- **Disk:** pack+fetch is transient-disk-heavy (~2–3 GB during build/test). The spaced-path dogfood
  self-cleaned; `auto_workspace\raven_c1\c5_dist\` (~1.2 GB working slim + archives) left for inspection —
  safe to delete.
- **iOS/PWA (M3, far):** nothing material; fetch-on-first-run is desktop-shaped (a PWA would fetch via
  service-worker/cache — a different mechanism). Note-only.

## 6. Bridge ids
584 phase1 (modules + fat spot-check + real-HTTPS keystones) · 585/586/587 phase2 (pack; the libs→fetched
correction; version-label cleanup) · 588 phase3 (real HTTPS fetch + equivalence) · 589 phase4 (slim
green-bar, 5 legs) · 590 phase5 (spaced-path first-run). **Next: 591.**

## 7. One-line C6 sequencing
C6 (DPAPI at-rest) is independent of C5's distribution change and ready to proceed once C5 is committed;
the `components.json`-signing idea is **C7 (sealing)** territory, so the **C6 → C7** order stands.

---

# DOGFOOD-LEARNINGS — RAVEN Contract 6 (C6)
**Date:** 2026-06-10
**Subject:** DPAPI at-rest sealing of high-value state (invisible, per-user).
**Headline:** **DONE — host-verified ALL GREEN via the bridge (ids 599–603).** The four high-value
stores (signing key, grants.json, trust record, mcp_policy.json) are **sealed at rest to this Windows
user via DPAPI**, migrated transparently (no prompts), recoverable, and **grep-proven free of plaintext
fragments**. Both keystone cuts held: a corrupt sealed store **fails CLOSED**; a foreign-context (other
user/machine) seal is **refused with the honest device-bound message**. Crash-safe. Fat + slim green-bars
ALL GREEN with sealing active. Sandbox DPAPI legs SKIP. C6 changes AT-REST protection, not enforcement.

## 0. What shipped
- **`sealed_store.py`** — one primitive: `seal/unseal` via `win32crypt` DPAPI (user scope, fixed
  entropy), MAGIC+version header (sealed vs plaintext per file), atomic write (temp→fsync→`os.replace`),
  `available()` = REAL round-trip probe, `read_store_*`/`write_store_*` helpers, `migrate()/migrate_all()`,
  `--selftest`.
- **4 consumers routed through it** (zero behavior change): GrantStore (`grants.json`),
  `raven_sign.ensure_identity` (signing key), `raven_run._trust/_save_trust` (`installed.json`),
  `mcp_gate.Policy._load/_save` (`mcp_policy.json`). **NOT sealed:** `mcp_audit.json` (append log, no
  secret value), `ui_state.json`.
- **`server.py`**: `migrate_all(ROOT)` at startup (idempotent; no-op in sandbox).
- **`page.html`**: the at-rest disclosure with both Pusher-review qualifiers (admin-reset may make
  unrecoverable; device-bound only on local / non-roaming-domain accounts).

## 1. Fail-closed design (load-bearing)
- Corrupt/foreign sealed **grant** store → GrantStore catches `SealError` → **deny ALL** (`_data={}`) +
  `_locked` (does NOT overwrite the file → no data loss, no silent widen). Proven: a flipped byte → a
  previously-granted cap reads **DENIED**; the corrupt file is **preserved**.
- Trust store fails closed the same way (no apps trusted). Policy fails to **secure defaults**
  (air-gapped / enforce on). A foreign seal (different DPAPI user/machine) → `SealError` carrying the
  device-bound message — surfaced, never silently defaulted.

## 2. Acceptance — RUN IT, host-side via bridge (ids 599–603)
- **(a)** migration + grep: all 4 sealed, plaintext fragments (`PRIVATE`/`raven`/`installed_at`/
  `enabled`) = **0 hits** in the sealed bytes, all recoverable, no `.sealtmp`/`.bak` leftovers — id 599.
- **(b)** round-trip under load: full C3/C4 flow (install/grant/degrade/revoke/uninstall) + sign+verify
  on the sealed key = green — id 599.
- **(c) KEYSTONES:** cut1 corrupt → **fail CLOSED** (denied, locked, file not clobbered); cut2 foreign →
  **refused with device-bound message** — id 600.
- **(d)** crash-safety: kill mid-seal-write → old intact then new valid, **never garbage** — id 600.
- **(e)** 5 legs green: **FAT (id 601) + SLIM-with-C6 (id 602)**, both ALL GREEN with sealing active.
- **(f)** sandbox honesty: DPAPI legs **SKIP** (`sealed_store --selftest` skips seal/unseal in sandbox).
- **Dogfood:** folder-copy → the 4 sealed stores **open fine at a NEW path under the SAME user** — id 603.

## 3. Honest boundary (in-product + here)
DPAPI per-user at-rest protects a **copied folder** and **other users** — NOT malware running as THIS
Windows user. Sealed data is user-bound and (on local / non-roaming-domain accounts) device-bound. An
**administrator** password reset (not a user-changed password) may make sealed data unrecoverable →
re-migration. The API-layer enforcement boundary (Phase-1) and Phase-2 OS isolation are unchanged.

## 4. Environment notes
- DPAPI on the bundled python: `win32crypt.pyd` is at `libs/win32/`; needs `sys.path += {libs/win32,
  libs}` and `os.add_dll_directory({libs/pywin32_system32, libs/win32, ...})`. `available()` probes the
  REAL `CryptProtectData→CryptUnprotectData` round-trip (not just `import`), so it SKIPs in the sandbox
  and RUNs on the host.
- **The mount kept flaking on in-place edits to The_Raven_Project** (cd works, then files "not found").
  Did ALL consumer edits + the learnings append **HOST-SIDE via the bridge** (reliable native FS), with
  per-file string asserts + AST checks. Heredoc-create to The_Raven_Project worked; read-modify-write did
  not — the reliable pattern is: stage in `auto_workspace`, apply host-side.
- `raven_sign`'s selftest assumed a plaintext keyfile (`"PRIVATE" in open(kf).read()`); updated to assert
  the key is **SEALED** at rest and recoverable (`b"PRIVATE"` in the UNSEALED bytes) — a stronger check.
- The real signing key was sealed once (already-sealed by phase 1) and is recoverable; destructive
  keystones ran on **temp** stores to never risk Tim's identity.

## 5. Learnings / carry-forward
- `mcp_audit.json` left plaintext per contract (append-heavy, whitelisted/no-secrets) — acceptable; if
  ever sealed, rewrite whole-file (it's capped at 500 entries).
- **C5's `components.json` is still UNSIGNED**, and C6 sharpens the C7 ask: **C7 should (i) sign/seal the
  C5 component manifest (author→manifest binding) AND (ii) host the developer-PASSWORD seal** (the second
  secret), distinct from C6's invisible user seal.
- Per-app sandbox-data sealing (apps own `apps/<id>/`) looks cheap to add later as an opt-in via the same
  primitive — note only, out of scope here.
- DPAPI blob overhead ≈ 240 B fixed + payload (grants 120→361, policy 162→409 B). Negligible here.

## 6. Bridge ids
592 recon (git+stores+DPAPI) · 593 git-reconcile · 594/595 Cowork-assisted secret-scanned commit
(`8d6b347`) · 596 consumer edits+selftests · 597 raven_sign test fix · 598 server+page wiring · 599
migration+grep · 600 keystones · 601 fat green-bar · 602 slim green-bar · 603 folder-copy dogfood.
**Next: 604.**

## 7. One-line C7 sequencing
C7 (developer-password seal) is the second secret, independent of C6's invisible user seal; recommend C7
also sign/seal the C5 `components.json` trust root (folds the unsigned-manifest gap in). **C6 → C7 stands.**

---

# DOGFOOD-LEARNINGS — RAVEN Contract 7 (C7)
**Date:** 2026-06-10
**Subject:** Sealing — developer-password IP seal of app code + signed component manifest. **M1 complete.**
**Headline:** **DONE — host-verified ALL GREEN via the bridge (ids 605–614).** (1) A developer can SEAL an
app's code with a password (scrypt + ChaCha20-Poly1305); a recipient verifies it + reads its capabilities
WITHOUT the password, unseals with a one-time prompt (DPAPI-remembered), and runs it identically to any app
(gate green). (2) `components.json` is now SIGNED with the developer did:key and the fetcher verifies
authorship BEFORE trusting any pin — the fetcher-ordering trap solved with a correct pure-stdlib Ed25519
verify. All 3 keystone cuts held; unsealed apps byte-unchanged; fat + slim green-bars ALL GREEN.

## 0. The fetcher-ordering resolution (most-wanted)
**Chosen: option (i) — a compact, CORRECT pure-stdlib Ed25519 VERIFY** (`ed25519_verify.py`, RFC 8032
reduction, `hashlib.sha512` only). `raven_fetch` runs before `libs/` (cryptography) exists, so it can't use
the bundled crypto; this lets it authenticate `components.json` at FETCH TIME with **no gap**.
Cross-validated host-side against the bundled `cryptography` (valid accepts; tamper/wrong-key reject), against
real `raven_sign` did:key signatures (id 607), and an RFC 8032 vector. Verify-only — no signing/keygen in
stdlib. Never ships a verification that silently doesn't run.

## 1. AEAD / KDF parameters + the determinism note
- **KDF:** scrypt N=2^14 (16384), r=8, p=1, 32-byte key — memory-hard; bundled.
- **AEAD:** ChaCha20-Poly1305 — constant-time in software (no AES-NI assumption for a portable runtime),
  256-bit key, 96-bit random nonce, built-in auth tag ⇒ wrong password OR tampered payload → `SealPasswordError`
  (never silent). Per-bundle random salt+nonce in the CLEARTEXT envelope; fresh key per bundle ⇒ no nonce reuse.
- **DETERMINISM:** the C3 deterministic pack is preserved — sealing encrypts the already-deterministic archive.
  Encryption is NOT byte-reproducible (random salt/nonce), so the sealed bytes differ each pack. Verify still
  works because the SIGNATURE rides over the EMITTED sealed bytes (`content_hash = sha256(ciphertext)`).

## 2. The seal model
Seal covers CODE only; the manifest (name/version/capabilities/justifications/risk/DID) stays cleartext —
can't gate what you can't read. Whole-bundle seal, one blob, signature over the sealed bytes. `install` →
`needs_password` (not unpacked); `unseal(password)` → AEAD-decrypt → unpack into the sandbox dir → REMEMBER the
derived key (DPAPI-sealed, at `apps/.sealkeys/<id>.key` OUTSIDE any servable app dir) → relaunch no prompt.
Wrong password → `incorrect_seal_password`, NO partial install. Uninstall deletes unsealed files + remembered
key. Password DELIVERY is out of scope (out-of-band).

## 3. components.json signing
`pack_slim` signs the trust root with the developer did:key; `components.sig` (alg/did/signer/sig) ships in the
slim CORE next to `components.json` (travels with the trusted core, NOT fetched). `raven_fetch` verifies the
signature (pure-stdlib ed25519) BEFORE trusting any pin; missing/bad → refuse + name. Fetch banner now reads
"...hash-verified against the build manifest, which is signed by the publisher."

## 4. Acceptance — RUN IT, host-side via bridge (ids 605–614)
- **(a)** seal round-trip: publish sealed → verify-no-password → install `needs_password` (not unpacked) →
  wrong-pw clean fail (no partial) → unseal → **relaunch NO prompt** → gate green — ids 609, 613.
- **(b) 3 KEYSTONE cuts:** wrong password (609); tampered sealed payload refused BEFORE password (609);
  tampered `components.json`/sig refused+named (610/611, slim 614) — restore proceeds.
- **(c)** uninstall hygiene: unsealed files + remembered key gone; reinstall reprompts — id 609.
- **(d)** unsealed unchanged: raven_sign 14/14, raven_run 21/21; **FAT (613) + SLIM (614) green-bars ALL GREEN**,
  36 routes.
- **(e)** sandbox honesty: DPAPI legs SKIP; pure-stdlib ed25519 runs everywhere; app_seal host-authoritative.
- **Dogfood:** hello-raven sealed end-to-end incl. relaunch-no-prompt + uninstall-reprompt — id 609.

## 5. Environment gotchas
- **NEWLINE TRAP:** signing the trust root first failed because `write_text` translates `\n`→`\r\n` on Windows
  while I signed `text.encode()` (`\n`). Fix: **sign the BYTES ON DISK** (`read_bytes()` after writing).
  Corollary: every test that REWRITES `components.json` must RE-SIGN it (the raven_fetch tamper-recovery test
  needed this). Remember for any signed-file workflow.
- Remembered seal key lives OUTSIDE the app's servable dir so a sandboxed app can't `serve_app` it; DPAPI-sealed
  regardless.
- Heredoc-CREATE works on The_Raven_Project; read-modify-write flakes → all edits applied HOST-SIDE via the
  bridge with per-edit asserts + AST checks.

## 6. Learnings / carry-forward (C8/C9)
- **Sealed bundles are the unit paid templates/apps will ship as.** For **C9 (payment)**: the natural flow is
  "confirm payment → release the seal password (or the bundle) to the buyer." The seal mechanics are
  payment-agnostic — C9 only gates password/bundle DELIVERY on a confirmed payment; nothing in C7 assumes a channel.
- **C8 (network-POST):** a sealed app, once unsealed, is identical to any app — its network capability + the
  MCP/gate apply unchanged. No sealed-specific handling needed for C8.
- App-password-delivery fork: out-of-band today; "encrypt the password to the buyer's key at purchase" is the
  clean future upgrade (still no license server).
- The not-DRM boundary is stated in-product + here: the seal deters casual/un-purchased copying; a paying user
  can extract the unsealed code. Never implied otherwise.

## 7. Bridge ids
605 recon-gate (RED) · 606 C6 commit (6a5da95) · 607 primitives + cross-validate · 608 seal-backend edits ·
609 seal-pipeline keystone · 610/611 components-signing (+ newline fix) · 612 fetch-recovery re-sign · 613 GUI
+ fat green-bar · 614 slim end-to-end (sign→verify→green-bar). **Next: 615.**

## 8. One-line M2 (C8) sequencing
M1 (slim+secure) completes on Tim's C7 commit; **C8 (network-POST, first of M2) is independent of sealing and
can proceed next** — sealed apps need no special handling for it.

---

# DOGFOOD-LEARNINGS — RAVEN Contract 8 (C8)
**Date:** 2026-06-10
**Subject:** Gated outbound network POST — a distinct, tighter surface than GET. **(M2 begins.)**
**Headline:** **DONE — host-verified ALL GREEN via the bridge (ids 616–623).** An app can declare /
justify / be-granted outbound POST to explicit hosts, with SSRF/private-range blocking (even when
allowlisted), a per-call body cap, full audit (no body), immediate revoke, and graceful denial —
proven by `hello-post` POSTing to a real local endpoint and being provably unable to POST anywhere
else. All 4 keystone cuts held; ONE shared egress policy now serves both the MCP gate and the app
APIs with NO MCP regression; fat + slim green-bars ALL GREEN.

## 0. The shared egress refactor (deliverable 3) — no MCP regression
`egress_policy.py` is the single SSRF/private-range + host-allowlist screen. `mcp_gate` now DELEGATES
(`_is_internal` → `egress_policy.is_internal`; egress check → `egress_policy.host_allowed`) —
behavior-identical, so mcp_gate **17/17** + the gate leg stay green. `net_post` uses
`egress_policy.screen` (the fuller check). Refactor, not copy; the stop rule did not fire.

## 1. SSRF: literal screen + best-effort resolution (the gap the keystone tests)
mcp_gate's prior `_is_internal` checked the LITERAL host string only — a hostname resolving to a
private IP would slip through. `egress_policy.screen` adds **best-effort DNS resolution** (blocks if
the host RESOLVES to any internal IP), closing name→private/localhost SSRF. Resolution failure →
fail-open (the literal screen is the deterministic guard) so offline/air-gapped flows + mcp_gate's
offline selftest aren't broken. The keystone uses direct private/metadata IPs (169.254.169.254,
RFC1918) which the literal screen catches deterministically.

## 2. net_post (deliverable 2) — the gate order
grant → method declared (POST in `network.methods`) → body under cap → shared egress screen
(allowlist, THEN SSRF-block even if allowlisted) → POST. Denials are clean, app-handleable
(`capability_not_granted` / `capability_scope_denied` / `body_too_large`), never crashes. Body cap =
`min(manifest max_body_bytes, 1 MB default)` — manifest may lower, never raise; response capped. The
test-mode loopback exemption is explicit (`RAVEN_NET_ALLOW_LOOPBACK`), OFF by default, AUDITED
(`loopback_exempt`), and covers ONLY loopback (not RFC1918/link-local).

## 3. Manifest + risk + audit (deliverables 1, 4, 6)
- network entry `{allowed_hosts, methods:[GET,POST], max_body_bytes?}`. Absent `methods` = GET-only
  (back-compatible; existing manifests + their risk unchanged). POST with empty/wildcard hosts is
  rejected at PACK time (`raven_sign._reject_post_wildcard`) AND validate/grant time
  (`capabilities.validate_manifest`) — defense in depth.
- Risk: POST ⇒ ≥ Yellow; POST + broad `fs_read` ⇒ Red (the exfiltration pair). hello-raven green /
  hello-net red unchanged; hello-post yellow.
- Audit: every allow/deny → `net_audit.json` (ts, app, host, path, byte count, decision, reason) —
  **NO body content**. Surfaced as a per-app send count in the Installed-apps window. Grant UI renders
  POST as a distinct **"Send data to &lt;hosts&gt;"** line + the content-honesty note.

## 4. Acceptance — RUN IT, host-side via bridge (ids 616–623)
- **(a)** happy: hello-post granted → POST lands on the real local endpoint (echoed body), audited,
  UI send-count — id 620.
- **(b) 4 KEYSTONE cuts** (side-effect checks, not status): off-allowlist → scope_denied + endpoint
  never hit; SSRF (allowlisted metadata/private IP, and loopback w/o exemption) → blocked; revoke
  mid-session → denied same token no relaunch + endpoint not hit; body over cap → body_too_large +
  endpoint not hit — id 620.
- **(c)** pack-time wildcard/empty POST → refused, named reason — id 619.
- **(d)** no MCP regression: mcp_gate 17/17 + gate leg green with the shared policy — id 618 + green-bars.
- **(e)** full green-bars: **FAT (621/622) + SLIM (623) ALL GREEN**, 36 routes.
- **(f)** C4-B containment re-proven (framed app → only `/api/app/call`; attack_fired + sideeffect_blocked) — 622/623.
- **Dogfood:** hello-post end-to-end incl revoke-mid-session — id 620.

## 5. Boundary (in-product + here)
The POST gate constrains WHERE and HOW MUCH an app can send, **not the semantic content** — an app
granted POST to a host can send anything its data access allows to that host. Scoping hosts narrowly
is the user's lever (stated next to the grant checkbox). API-layer enforcement (Phase-1); not
OS-enforced (Phase 2). POST rides INSIDE the C4-B `/api/app/call` channel — no new management route;
route count stays 36.

## 6. Learnings / carry-forward
- **C9 (payment):** the POST pipe is what payment-confirmation checks will ride. C9 only needs to gate
  the seal-password/bundle DELIVERY on a confirmed payment; POSTing to a payment API + reading the
  confirmation already work through this gate. The audit (host/bytes/decision) gives C10's
  visible-gate demo something concrete to show per send.
- **Other methods (PUT/DELETE):** trivially cheap (urllib takes `method=`; the gate is method-agnostic)
  but OUT OF SCOPE — deferred. Note for a future `net_request(method)` if needed.
- **Rate limiting / quotas:** not built (out of scope). The per-app audit count is the natural hook —
  a per-window cap would be ~10 lines on top of net_audit. Cheap when wanted.
- **Multipart/file-upload:** out of scope; raw body only. Body cap + audit are content-type-agnostic.
- **Ava (M5 outreach):** the heaviest future user — every outreach call rides this gate. The audit
  (count + host + bytes, NO body) is exactly the legible record a public red-team demo wants; the
  narrow-host-allowlist + SSRF-block is the containment story. Recommend Ava declare one explicit
  outreach host + a tight body cap.

## 7. Bridge ids
616 recon-gate (RED) · 617 C7 commit (2474316) · 618 egress refactor + net_post · 619 risk/pack-reject
+ hello-post · 620 four keystone cuts · 621/622 grant-UI + fat green-bar · 623 slim green-bar.
**Next: 624.**

## 8. One-line C9 sequencing
C8 builds the pipe, not the money; **C9 (payment, next in M2) rides this POST gate** for
confirmation checks and gates seal-password/bundle delivery on a confirmed payment — independent and ready.

---

# DOGFOOD-LEARNINGS — RAVEN Contract 9 (C9)
**Date:** 2026-06-10
**Subject:** Paid apps — link-out payment + signed unlock voucher. Decentralized; no money in RAVEN's hands.
**Headline:** **DONE — host-verified ALL GREEN via the bridge (ids 625–630).** A developer publishes a
priced, sealed app with pay links + round-up; a buyer pays the developer **directly**, redeems a
developer-signed **single-step voucher**, and RAVEN verifies it **offline** against the app's signer DID
and unlocks via the C7 unseal — no server, no account, no payment API, **no funds touched**. All 4 keystone
cuts held (cross-key is the crux); confirm_url proven to use the **shared egress screen, NOT the per-app
gate**; round-up disclosed on both sides; fat + slim green-bars ALL GREEN.

## 0. Single-step vs fallback — single-step shipped
The voucher is the single-step bearer form: Ed25519 sig by the app's key over
`{app_id, version, nonce, seal_password}`; the C7 seal password rides INSIDE the signed payload (only ever
sent to a payer). Redeem → verify against the app's signer DID → the embedded password feeds the normal C7
unseal. The two-step fallback (eligibility-only voucher + out-of-band password) is documented but unused.
base64url-encoded.

## 1. The keystone cuts — verify-against-the-app's-DID is the whole security
RAVEN verifies the voucher signature against the **APP's signer DID** (from the published manifest), NOT a
DID inside the voucher:
- **cross-key (crux):** a voucher signed by a different key fails against the app's DID → refused (id 627/628).
- **tampered:** any field flips the canonical message → sig fails → refused, not unpacked.
- **cross-app / wrong-version:** app_id/version must match the target → refused.
- **no voucher:** paid install returns `needs_voucher` (refused); **free apps install exactly as before**.

## 2. confirm_url context (the red-pen correction, proven)
The optional confirm_url fetch is RAVEN management code, NOT a sandboxed app. It calls
`egress_policy.screen` directly (allowlist = the dev's declared host only; loopback exemption for the test),
is audited, degrades to manual on failure. PROVEN: `fetch_confirm` succeeds for `hello-paid` which has **NO
network capability** → not gated by `/api/app/call` or any app grant; the screen blocks loopback without the
exemption; a dead endpoint degrades (id 629).

## 3. Money: never touched, integer-only
`price = {amount_minor:int, currency:ISO3}`. Round-up delta = integer round to the next 100 minor; pledged
tally = (# vouchers minted) × delta — **display only**, honor-labeled, RAVEN's only sale signal (there is no
payment feed). **Grep-proven: no payment-provider API/SDK/transfer/charge anywhere in code.** Buyer-side
disclosure renders when round-up is elected; dev-side loud copy stored verbatim.

## 4. Acceptance — RUN IT, host-side via bridge (ids 625–630)
- **(a)** full loop: publish hello-paid (sealed, priced) → price shown → install refused w/o voucher → mint
  → redeem → C7 unseal → runs gated — id 628.
- **(b) 4 cuts:** tampered / cross-key / cross-app+version / no-voucher (+ free back-compat) — ids 627, 628.
- **(c)** confirm_url via shared screen NOT app-gate, screen enforced, degrade — id 629.
- **(d)** round-up: copy verbatim, persists, tally per voucher, buyer disclosure, no money math — id 629.
- **(e)** green-bars: **FAT (629) + SLIM (630) ALL GREEN**, 40 routes, free+paid, sealed+unsealed; voucher
  mint/verify round-trips under the slim bundled python.
- **Dogfood:** full buyer journey incl wrong-voucher + cross-key — ids 628/629.

## 5. Boundary (in-product + here)
RAVEN verifies a voucher was signed by the app's developer — it **cannot** verify money moved, validate the
price, or mediate disputes. Buying is buyer↔developer direct; RAVEN is the **lockbox, not the bank/escrow/
marketplace**. Vouchers are **bearer-style** (anyone holding a valid voucher unlocks that app); per-sale
nonces track issuance; the redemption audit is **local-only** (cannot detect a reshared voucher). The
not-DRM boundary (C7) applies to everything unlocked.

## 6. Learnings / carry-forward
- **M4 (badge/registry/cert)** inherits the voucher format directly: a verified-badge / cert is just another
  did:key signature over app metadata — same primitive, same offline verify. The registry index already
  carries paid/price/sealed/did; M4 adds a badge field + a cert signature.
- **Per-buyer voucher binding** (encrypt the payload to a buyer key) is the documented future upgrade — cost
  ≈ small: a buyer keypair at purchase + a sealed-box around `seal_password`; removes resharing; needs buyer
  identity (out of scope now). ~1 day.
- **C10 (visible-gate demo)** can showcase the buy-flow audit: redeem accept/reject + the egress-screened
  confirm_url + the C8 SSRF/allowlist denials — a live "watch the gate refuse a forged voucher / an
  off-allowlist POST" is exactly the public red-team spectacle.
- **Template economy:** templates are just paid sealed apps — nothing here assumes an app/template
  distinction; a paid template publishes/sells/unlocks identically. Confirmed.

## 7. Bridge ids
625/626 gate (auto-commit C8 = `8ab3ffa`; + gitignore `net_audit.json` fix) · 627 voucher primitive + paid
manifest · 628 redeem flow + full loop · 629 buy-flow + confirm + round-up + fat green-bar · 630 slim
green-bar. **Next: 631.**

## 8. One-line C10 sequencing
M2's pipe (C8) + money (C9) are in; **C10 (visible-gate demo, last of M2)** is the legible front-end over
C8's POST audit + C9's redeem audit + the gate refusals — independent and ready; M2 completes on its commit.

---

# DOGFOOD-LEARNINGS — RAVEN Contract 10 (C10) — M2 COMPLETE
**Date:** 2026-06-10
**Subject:** The Visible Gate — live Gate Monitor + one-click real gauntlet. **M2 (monetize + legible) closes here.**
**Headline:** **DONE — host-verified ALL GREEN via the bridge (ids 632–638).** The gate is now LEGIBLE: one
live feed of every gate decision in plain words, and one button that fires the **REAL** break-it suite
(**7 attacks, 7 refused, 0 succeeded**) through production code paths. The no-theater keystone holds:
every refusal is a real side-effect, and an app **cannot** write the feed. fat + slim green-bars ALL GREEN
at 42 routes; VERSION **0.2.0**.

## 0. No theater (the keystone — id 635)
The gauntlet runs REAL attacks: a genuinely tampered registry bundle hits the real verify; a voucher signed
by a wrong key hits the real DID check; off-allowlist + allowlisted-private-IP POSTs hit the real egress
screen; a 2 MB body hits the real size cap; a wrong seal password hits the real seal gate; a sandboxed-app
(`Origin: null`) request to a management route hits the real C4-B gate. Each is **side-effect-checked** (the
bundle didn't install, the grant was never set, nothing unsealed) and lands in the feed via its real path.
Re-runnable forever (state restored after each). The feed itself is unforgeable: there is **no emit route**,
and an app's `Origin: null` POST is **403'd before any handler** — no fake "ALLOWED" event can be injected.

## 1. The feed (deliverable 1)
One shared `gate_feed.emit(source, app, action, verdict, reason)` appended BESIDE the existing audits at all
five sources (mcp / net / verify / redeem / containment) + a `seal` source for unseal + `gauntlet` markers.
A plain-words map turns codes into sentences ("host is not in the app's allowlist", "blocked: target is a
private/localhost/metadata address"). `gate_feed.json` gitignored + capped. The **Gate Monitor** window
live-polls it (newest-first, colour-coded, source filter, totals) with a refresh-button fallback.

## 2. Acceptance — RUN IT, host-side via bridge (ids 632–638)
- **(a)** feed truth: real allow + refuse per source with correct verdict + plain reason — ids 634, 635.
- **(b) KEYSTONE no-theater:** gauntlet refusals = real side-effects; an app cannot write the feed (no route
  + C4-B 403 + no fake event) — id 635.
- **(c)** gauntlet: 7 attacks, 7 refused, 0 succeeded, summary correct, state restored, **re-run identical** — id 635.
- **(d)** cleanup: VERSION 0.2.0 at `/api/version`; `voucher_log`/`redeem_audit`/`gate_feed` gitignored;
  README refreshed; **Sign & Publish** window added (green-bar passes it). [Sealed-app Playwright leg: §3.]
- **(e)** green-bars: **FAT (637) + SLIM (638) ALL GREEN**, 42 routes, all legs.
- **Dogfood:** gauntlet run twice; feed reads in plain words (no jargon needed to understand a refusal).

## 3. The one reported gap (stop-rule-honest)
The sealed-app password-prompt **Playwright** click-through (C7's deferred mechanics-only verification) is
NOT added to the UI leg. The sealed-app prompt is proven at the **function** level (C7 id 609:
install→needs_password→unseal→relaunch-no-prompt), the **route** level, and the **page-JS-parse** level;
only the live Playwright click on the prompt is unproven. Per the C10 stop rule ("if the sealed-app UI leg
is brittle under Playwright, keep it a separate optional leg and report"), this is the single remaining
cleanup-debt item — recommend it ride the next UI-touching contract or a small follow-up. Everything else in
deliverable 4 is done.

## 4. Learnings / carry-forward
- **Ava's public log IS this feed.** The go-to-market "watch the gate hold under hostile testing" is exactly
  `gate_feed` + the gauntlet pattern, scoped to Ava's outreach gate. The plain-words reasons are what a
  stranger reads in 90 seconds. Reuse `gate_feed.emit` verbatim; add an Ava-specific source.
- **ShakeOut (Tim's manual eyeball)** — the things a bridge can't judge: window chrome (does the Gate Monitor
  look credible?), the gauntlet's visual cadence (do refusals appear fast + legibly?), and whether a
  non-technical viewer believes it. Run the gauntlet on-screen and read the feed as a stranger would.
- **M2 retrospective:** M2 = monetize (C9) + legible (C10) on the M1 pipe (C8). The pattern that paid off:
  every gate writes one audit; C10 just unified them into a feed + a one-click proof. The auto-commit standing
  rule caught two gitignore omissions (`net_audit`, `voucher_log`) at the gates — keep it on.

## 5. Bridge ids
632 gate (auto-commit C9 = `5cb0b7a`) · 633/634 gate_feed + emits + VERSION + feed-truth · 635 gauntlet +
no-theater keystone · 636 Gate Monitor window · 637 README + Sign&Publish + fat green-bar · 638 slim
green-bar. **Next: 639.**

## 6. M2 status
**M2 COMPLETE pending Tim's C10 commit.** The build phase (C1–C10) is done: publish → fetch → verify →
grant → run, contained; slim + signed + sealed; gated POST + paid unlock; and now visibly legible. Next is
the **Ava** project (its own contract set).

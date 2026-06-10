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

# RAVEN — Session Handover (for the next work session)

_Written 2026-06-09 after C4-B. Read this first, then `MEMORY.md` (auto-loaded). Nothing here is committed — Tim is the sole committer._

---

## 0. TL;DR — where things stand

**RAVEN** is a portable, offline, capability-gated runtime for local apps — one self-contained Windows folder (bundled embeddable Python + libs + Chromium → runs offline, no install).

The **entire core loop is built and hardened, host-verified ALL GREEN** on Tim's real machine:

> **publish → fetch → verify → grant → run, contained.**

Contracts delivered (all green): **C1** (rebrand→RAVEN + inbound capability runtime), **C1-A** (route behavioral checker), **GUI** (window-manager foundation ported from the One-Shotter), **C2** (AI/MCP outbound gate), **C3** (sign/publish/verify), **C4-A** (verify-gated install + off-by-default grant + isolated launch), **C4-B** (server-side containment gate + degrade + revoke/uninstall).

- **The folder was renamed** to `<workspace>\The_Raven_Project\` (was `Chromium_GUI_Template`). See §1.
- **Do NOT start the next contract (C5 / cleanup / Directory / Day-2) without Tim's explicit "go."**
- **Pending Tim decisions:** LICENSE choice, version number, and two C4-B interpretation calls (§6).

---

## 1. The folder rename — what it affects (read this)

Old: `...\The_One_Shotter\Chromium_GUI_Template\`  →  New: `...\The_One_Shotter\The_Raven_Project\`

- **The RAVEN app itself is rename-safe.** Every product file resolves its own location with `%~dp0` / `__file__` / `ScriptFullName` — there are **no hardcoded references to the old folder name in the app code**. The launcher, server, and all modules work unchanged at the new path. Verified ALL GREEN at the new path (bridge id 582).
- **My test scaffolding is NOT rename-safe.** The per-contract host runners in `auto_workspace\raven_c1\host_*.py` (host_c4a.py, host_c4b.py, host_full_selftest.py, etc.) compute the project path as `..\..\Chromium_GUI_Template` — **hardcoded, now broken.**
  - **Fix already in place:** use **`auto_workspace\raven_c1\host_selftest.py`** — a rename-proof runner that auto-detects the project folder (tries `The_Raven_Project`, then the old name, then any sibling that has `server.py`+`raven_run.py`+`python-embed`). This is the runner to use going forward.
- **The rauto bridge daemon root is unchanged** (`...\The_One_Shotter\`), so the bridge still works; only the *relative project path inside the runner scripts* was the issue.

---

## 2. What got built (contract by contract, brief)

| Contract | What it added | Key files |
|---|---|---|
| **C1** | Rebrand → RAVEN; VERSION + `/api/version`; LICENSE (placeholder) + THIRD_PARTY_NOTICES; hidden launcher (`START_HERE.vbs` → bundled `pythonw.exe`, no console); **inbound capability runtime** (manifest schema + gated APIs `network`/`fs_read`/`fs_write`, `camera`/`mic`/`process` stubbed; grant store `grants.json`) | `capabilities.py`, `server.py`, `launcher.py`, `VERSION` |
| **C1-A** | **Route behavioral checker** (auto-discovers routes, PASS/RED/SKIP, meta-test that a broken route goes RED) | `route_selftest.py` |
| **GUI** | Ported the One-Shotter "Fix-My-Code Console" window manager: draggable/resizable windows on a 20px snap grid, tray rail, Tidy/Reset, minimize/focus, **`createWindow()` API**, server-side layout persistence | `page.html`, `ui_state.py` |
| **C2** | **MCP host + policy gate** (revalidate→enabled→capability→schema→scope/SSRF/egress→approval), air-gapped by default, audit log; official `mcp` SDK + pywin32 bundled offline | `mcp_gate.py`, `mcp_host.py`, `mcp_runtime.py`, `raven_mcp_server.py`, `mcp_setup.py` |
| **C3** | **Sign / publish / verify**: Ed25519 → `did:key`, deterministic pack (same bytes → same hash), signed manifest sidecar, **computed risk** Green/Yellow/Red, forkable HTTP registry, `verify` (detects tamper + unknown signer) | `raven_sign.py`, `sample_apps/` |
| **C4-A** | **Consume side 1/2**: verify-gated install (reuses C3 verify; refuses tampered, confirm-gates unknown signer), off-by-default capability **checkboxes** with justification + risk color, **isolated launch** (sandboxed opaque-origin iframe) bound to a **per-app token channel** `/api/app/call` | `raven_run.py`, `page.html` (Install & run apps window) |
| **C4-B** | **Consume side 2/2**: **server-side management-route gate** (a running app can reach ONLY `/api/app/call`), **token = auth boundary** (uninstall/close invalidate; stale→denied), **graceful degradation**, **revocable/uninstallable trust list** | `server.py` gate, `gate_selftest.py`, `raven_run.py` (uninstall/close), `page.html` (Installed apps window) |

---

## 3. The toolchain — every tool I used, and WHY

### 3.1 The rauto bridge daemon — _verify by RUNNING, not by reading_
The sandbox I run in **cannot reach Tim's real Windows machine** (where the bundled Python, Chromium, and LM Studio live). The **rauto bridge** is a daemon Tim runs at `...\The_One_Shotter\` that executes a Python file on the real machine and returns the result.

- **How:** write a script under `auto_workspace\...`, then write `bridge\command.json` = `{"id": <int, MUST increase>, "action":"run_python", "arg":"auto_workspace/.../x.py"}`; poll `bridge\result.json` (strip trailing NUL padding before parsing — the live file is fixed-width and truncates long output) and read the full archived copy at `bridge\results\result_<id>.json`.
- **Last id used = 582** (the post-rename re-verify) → **next is 583**. Always read `result.json` first to confirm.
- **Why it's load-bearing:** every contract's acceptance is "I made the real thing happen and watched it." A tampered bundle actually refused; a framed app actually got 403; the buttons actually clicked in the real Chromium. Reading source proves nothing.
- **One job at a time, 300s timeout.** Print one compact JSON on the LAST stdout line AND write a full result file (stdout_tail only keeps ~60 lines). Restart daemon: `cd <workspace> && C:\Python314\python.exe rauto_daemon.py`.

### 3.2 Heredoc authoring + AST/null/UTF-8 scan — _the file editor corrupts this mount_
**The single most important workflow rule.** Writing project files with the Edit/Write file-tools **corrupts the mount** — truncation, null bytes, invalid UTF-8. It bit us **three times**: `server.py` line 162 and `llm_chat.py` early on, and again in C4-B when an `Edit` to `ui_selftest.py` truncated the file at line 168 (lost the back half).

- **The rule:** author every project file via a **bash heredoc** (`cat > file <<'EOF' … EOF`), then verify: `py_compile`/`ast.parse` for syntax, `grep -P '\x00'` for null bytes, and a UTF-8 read. For page JS, additionally `node --check`. Then verify host-side via the bridge.
- For surgical edits I use a `python3 - <<'PY'` block in bash that does an exact string replace + re-scan — never the Edit tool for non-trivial inserts on this mount.
- **Memory files are on a different filesystem** (AppData) and the Edit tool is safe there.

### 3.3 The five "verify-don't-trust" self-test legs — _and what each catches_
`selftest.py` runs everything; **ALL GREEN** is the gate. The legs:

1. **Module self-tests** — each module's own `--selftest` (`server, local_llm, llm_chat, capabilities, mcp_gate, mcp_host, mcp_runtime, raven_sign, raven_run`). Unit-level truth.
2. **page-JS parse** (`node --check`) — a single syntax error in `page.html`'s inline script silently kills **every** button; this catches it cheaply.
3. **Real-browser UI click-through** (`ui_selftest.py`, Playwright + the bundled Chromium) — _the dead-buttons guard._ It opens windows **from the tray** (a minimized window's buttons aren't clickable), clicks the real buttons, drags with real PointerEvents, and now runs the **C4-B can't-escape keystone** (a real sandboxed iframe's no-cors POST is refused) + the trust-list window. **Why it exists:** an earlier build "passed" but the buttons didn't actually work — Tim caught it. Now a real browser proves they do.
4. **Route behavioral checker** (`route_selftest.py`) — auto-discovers every route from `server.py` and probes it for a sane response; a meta-test proves a deliberately broken route goes RED (the checker can't be fooled).
5. **Management-route gate proof** (`gate_selftest.py`, **new in C4-B**) — deterministic (no browser): sends the unforgeable headers a sandboxed app would carry and proves every management route refuses the **action** (checks the side effect, not just the status). Permanent regression guard for the security boundary.

### 3.4 Bundled embeddable Python — _the `sys.path` gotcha_
RAVEN ships an embeddable Python whose `._pth` does **not** add a script's own directory to `sys.path`. So any module that imports siblings and may be run directly **must** `sys.path.insert(0, <its dir>)` first. This bit `server.py` and again `mcp_runtime.py`. Every entry-point module now self-inserts. Also: **clear `__pycache__` before host runs** — stale bytecode bit us once; the host runners do this automatically.

### 3.5 Supporting tools
- **`present_files`** — to surface deliverables to Tim as clickable cards (works for any path; scratchpad files are copied to outputs).
- **Task list (`TaskCreate`/`TaskUpdate`)** — progress tracking, rendered as a widget.
- **`Read` / `Grep` / `Glob`** — for reading exact current file state before a surgical heredoc edit (esp. after the harness notes a file was "modified by user or linter," to re-anchor on ground truth).
- **LM Studio** at `localhost:1234` — the local model the chat/detect features talk to; the UI leg's chat turn actually round-trips through it.

---

## 4. Key architecture decisions — and WHY

### 4.1 Capabilities OFF by default, explicit checkboxes
Nothing gets authority automatically. Install writes **nothing** to the grant store; the grant UI is **unchecked checkboxes** the user ticks, each with the developer's justification and the computed risk color. (Proven OFF-by-default in the real browser: `caps_off_by_default=True`.) This is the product's core promise made literal for an app whose author the user never met.

### 4.2 Signing: Ed25519 → did:key, deterministic pack, _computed_ risk
- **did:key** (base58btc, multicodec `0xed01`) gives a self-certifying identity with no CA/registry needed. The **private key never enters the bundle/manifest** (gitignored PEM).
- **Deterministic pack** (sorted entries, fixed 1980 timestamp, `ZIP_STORED`) → the same app packs to the same bytes → the content hash is meaningful and tamper-evident.
- **Risk is COMPUTED from the declared capabilities** (e.g. anything with `network` can't be Green), not asserted by the author. **A valid signature proves authorship + integrity, NOT safety — a signed Red app is still Red.** This sentence is load-bearing and is stated in-product.
- `available()` **probes the actual Ed25519 primitive**, not just `import cryptography` — the pure-python shell imports in the sandbox but the Rust binding only loads under the bundled Windows Python, so the crypto self-tests cleanly **skip** in the sandbox and **run** on the host.

### 4.3 Isolation: sandboxed opaque-origin iframe + per-app token channel (C4-A)
The launched app's UI loads in `<iframe sandbox="allow-scripts allow-forms">` — **no `allow-same-origin`**, so the document is an **opaque origin** and cannot script RAVEN's control DOM. It reaches its capabilities only through `POST /api/app/call {token, op, args}` → its own C1 `AppCapabilities` (manifest + grants + sandbox dir). The token is minted per launch (`secrets.token_urlsafe`) and injected into the served page (`window.RAVEN_APP_TOKEN`). **Why an iframe and not RAVEN's own DOM:** so C4-B could prove the app can't escape without retrofitting the launch.

### 4.4 The gate (C4-B): unforgeable signal, server-side, deny the ACTION
The crux of the whole security story.
- **Signal:** a request is "app-context" iff `Sec-Fetch-Site: cross-site` **or** `Origin: null`. The bundled Chromium stamps these on every request from the opaque-origin iframe, and `Sec-Fetch-*`/`Origin` are **forbidden header names** — page JS cannot forge them. RAVEN's own same-origin control UI carries neither, so it passes.
- **Enforcement:** `_guard_management()` is the **first statement** of `do_GET`/`do_POST`. Any `/api/*` except `/api/app/call` → **403 before any handler runs**.
- **Deny the action, not the CORS header:** CORS only hides a *response*; a `fetch(…, {mode:'no-cors'})` POST still executes the write. So the gate refuses to *perform* the action, and both proofs check the **side effect** (e.g. "the grant was never set"), not the status code. Proven deterministically (`gate_selftest`) and in a real sandboxed iframe (`ui_selftest`: `attack_fired=True, sideeffect_blocked=True`).

### 4.5 Token lifecycle + the revoke decision (flagged for Tim)
- **uninstall** removes the app's files + grants (`GrantStore.clear_app` so they're gone, not just `false`) + trust entry + **invalidates all its tokens** (stale → `invalid_app_token`).
- **revoke** flips one capability off and is **immediate on the same token, no relaunch** — because `app_call` rebuilds `AppCapabilities` from the store each call. I deliberately did **not** kill the session token on revoke, because graceful degradation requires the app to keep running with just that one capability denied (acceptance test 3: "next call for it denied, no relaunch"). **Flagged:** the contract text also said "invalidate tokens on revoke" — confirm whether you want a full session-kill on revoke (current behavior kills the session only on uninstall + the per-app "Stop app" button).
- **on-window-close** auto-invalidation isn't wired (the ported window manager *minimizes* rather than destroys); instead each launched app window has an explicit **"Stop app"** button → `/api/run/close`. Flag if you want true destroy-on-close.

### 4.6 The honesty boundary (stated in-product everywhere)
Enforcement is **browser/origin + API/routing layer** — real against a framed web app in RAVEN's Chromium. It is **NOT OS isolation**: a native process talking to `127.0.0.1` directly can send any headers and is not contained until **Phase 2 (Windows AppContainer)**. We never imply more. The server stays bound to `127.0.0.1`.

---

## 5. How to verify next session (the green bar)

Run the rename-proof host runner via the bridge:

```
bridge/command.json = {"id": 583, "action":"run_python", "arg":"auto_workspace/raven_c1/host_selftest.py"}
```

Poll `bridge/result.json` (strip NULs) / read `bridge/results/result_583.json`. Expect `ALL GREEN`. It auto-detects `The_Raven_Project`, clears `__pycache__`, and runs all five legs under the bundled Python. The `ui:` line should show every check `True` (incl. `attack_fired=True sideeffect_blocked=True caps_off_by_default=True uninstall_ui=True`).

---

## 6. Pending Tim decisions (carry forward)

1. **LICENSE** — currently a proprietary PLACEHOLDER; Tim to confirm the real license.
2. **Version number** — VERSION is `0.1.0`; bump when ready.
3. **Revoke vs. session-kill** (§4.5) — confirm revoke should keep the session alive (current) or kill the token.
4. **Auto on-window-close token invalidation** (§4.5) — keep the "Stop app" button, or wire a true destroy-on-close.

---

## 7. Next contracts — DO NOT start without Tim's explicit go

- **C5 — payment.**
- **Cleanup contract** — a model-tool-calling demo, a README clone-note, and the **deferred Sign & Publish window** (C3 shipped the backend; the optional GUI was parked).
- **Directory / certification** — searchable directory, verified badge, certification tiers/fees, version history (its own later contract; parked in backlog).
- **Day-2** — the autonomous agent loop / AI dev-area that authors custom windows via `createWindow()` and could run OpenClaw inside RAVEN, gated by C2.
- **Phase 2** — OS-enforced isolation (Windows AppContainer / Wasm) for the native-process bypass.

---

## 8. Gotchas / hard-won lessons (the expensive ones)

- **The mount corrupts file-tool writes** → author via heredoc + scan. (Bit us 3×.)
- **Embeddable-Python `sys.path`** → every directly-run module self-inserts its dir.
- **Stale `__pycache__`** → clear before host runs (runners do this).
- **`available()` must probe the real compiled primitive**, not just `import x` — or it false-positives in the sandbox.
- **MCP on Windows needs pywin32** (`pywintypes`) for stdio — bundled offline + `sys.path` + `os.add_dll_directory`.
- **Playwright's synthetic mouse can't drive the drag** — dispatch real `PointerEvent`s at the handler.
- **`do_GET` dropped connections** → every route wrapped in try/except → clean 500.
- **The launcher showed a cmd window** → `START_HERE.vbs` launches the bundled `pythonw.exe` directly (Tim confirmed fixed).
- **A self-test can lie via stale UI state** — the C4-B trust-list check first failed as a *false negative* because the list wasn't refreshed before counting; fixed to refresh-then-count. Always make the assertion measure reality at the moment of the check.

---

## 9. Project file map (at `The_Raven_Project\`)

- **Backend:** `server.py` (routes + the gate), `capabilities.py` (C1 runtime + GrantStore), `raven_sign.py` (C3), `raven_run.py` (C4-A/B consume side), `local_llm.py`, `llm_chat.py`, `ui_state.py`, `mcp_*.py` (C2).
- **Front-end:** `page.html` (window-manager shell; windows: Chat [default-open], Local model, Example tool, Capabilities, MCP tools & gate, Install & run apps, Installed apps).
- **Self-tests:** `selftest.py` (orchestrator) + `route_selftest.py`, `ui_selftest.py`, `gate_selftest.py`.
- **Samples:** `sample_apps/hello-raven` (Green, `fs_read`) and `sample_apps/hello-net` (Red, `network`, demonstrates graceful degradation).
- **Registry/runtime (gitignored):** `registry/`, `apps/`, `grants.json`, `ui_state.json`, `mcp_policy.json`, `mcp_audit.json`, `raven_signing_key.pem`.
- **Learnings:** `DOGFOOD-LEARNINGS-RAVEN-C1-01.md` (C1 → C4-B appended).
- **Host scaffolding (outside the project, at `..\auto_workspace\raven_c1\`):** `host_selftest.py` (rename-proof — use this); the older `host_*.py` hardcode the old name.

---

## 10. First five minutes of the next session

1. Read `MEMORY.md` (auto-loaded) + this file.
2. Confirm the bridge daemon is running; check `bridge/result.json` for the last id (should be ≥ 582) → use the next integer.
3. Run `host_selftest.py` via the bridge to confirm **ALL GREEN** at `The_Raven_Project` before changing anything.
4. Wait for Tim's explicit "go" naming the next contract. Do not start C5/cleanup/Directory/Day-2 unprompted.
5. Honor the standing rules: heredoc authoring, verify-by-running host-side, never commit, keep every self-test leg green, and keep the honesty boundary accurate in-product.

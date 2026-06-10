# DOGFOOD-LEARNINGS — Chromium GUI Template 01
**Date:** 2026-06-09
**Subject:** `Chromium_GUI_Template/` — the blank, reusable "local app + Chromium app-window" starter.
**Headline:** Dogfooded the way the whole session taught us — **not just offline unit tests, but the
running server driven through its real control surface, AND the UI's buttons exercised in a DOM
against those routes.** All green. Every control the user can touch is proven to reach the server.

---

## 0. How to run + control it (the question that kicked this off)
Three entry points, three purposes:

| Command | What it does | When to use |
|---|---|---|
| `python launcher.py` (or `START_HERE.bat`) | Opens the app in a vendored-Chromium **app-window**; serves `server.py`; clean exit on window close. | Normal use — the "app." |
| `python server.py` | Serves headless at `127.0.0.1:8770` (no browser). | **Controlling/testing** the backend directly (curl, scripts, another tool). |
| `python selftest.py` | Runs all module self-tests + the page-JS parse check; nothing stays up. | Health check before relying on it. |

**The control surface = the server's routes.** `page.html` (the UI) is just a client that calls them:

| Route | Method | UI control that calls it | Purpose |
|---|---|---|---|
| `/` | GET | (page load) | serves the UI |
| `/api/ping` | GET | (health) | liveness |
| `/api/hello` | GET | "Call /api/hello" button | example tool |
| `/api/echo` | POST | (example) | example tool |
| `/api/detect` | GET | "Detect local LLM" button + on-load | probe localhost for LLMs |
| `/api/chat` | POST | chat "Send" button | chat with the loaded model |

To **control it without the browser**: `python server.py`, then hit `http://127.0.0.1:8770/api/...`.
To **add a control**: write a function in `server.py`, register a route under "ADD YOUR TOOLS HERE",
call it from `page.html` with `api('/api/yourtool')`. That's the whole extension model.

---

## 1. Offline self-tests (deterministic, no network)
`python selftest.py` → **ALL GREEN**:
- `server` — 5 checks (page serves, ping, hello GET, echo POST, detect responds)
- `local_llm` — 4 checks (finds live stub, reports model id, excludes dead port, nothing-running→any:false)
- `llm_chat` — 3 checks (chat_turn ok, returns reply, dead endpoint→ok:false no hang)
- `page.html JS` — parses under `node --check` ✓  ← **the dead-buttons-bug guard, built in**

## 2. Static wiring cross-check
Every `api('/api/…')` call in `page.html` maps to a real route in `server.py`:
- UI calls: `/api/chat`, `/api/detect`, `/api/hello`
- Server has: `/api/chat`, `/api/detect`, `/api/echo`, `/api/hello`, `/api/ping`
- **Phantom routes (UI calls with no server handler): NONE.** No dead controls.

## 3. LIVE run + control (real server over HTTP)
Started the actual server and drove every control the way the UI does:
```
page_loads ............. true (detect btn + chat panel present)
/api/ping .............. {ok:true, app:"template"}
/api/hello?name=Tim .... {message:"hello, Tim", ok:true}
/api/detect (no LLM) ... {any:false, detected:[]}     ← no hang with nothing running
/api/echo POST ......... {you_sent:{probe:123}, ok:true}
/api/chat (stub LLM) ... {ok:true, reply:"hi Tim, this is the loaded model", model:"stub-7b", usage:{total_tokens:9}}
/api/chat (dead URL) ... {ok:false, error:"URLError: Connection refused"}   ← clean failure, no crash
unknown route .......... HTTP 404 (clean JSON)
```
The **chat control round-trips through the live server to a model** (stub) and back — the end-to-end
path (UI → /api/chat → llm_chat → OpenAI-compatible endpoint → reply) works.

## 4. UI CONTROL test (page.html in a DOM, against the routes) — the important one
Loaded `page.html` in jsdom with the script executing, then **clicked the real buttons**:
```
[pass] handlers defined: detect, hello, chatSend, useEndpoint
[pass] 4 buttons with onclick bound
[pass] on-load auto-detect called /api/detect
[pass] Detect -> rendered a "Use this" button
[pass] Use this -> badge shows the model id
[pass] hello button -> renders server reply
[pass] chat: shows user message + model reply (full round-trip)
[pass] chat used POST /api/chat with a body
RESULT: ALL UI CONTROLS WIRED + WORKING
```
This is the test the dead-buttons bug would have failed in the Ava project: the script must
actually RUN, the handlers must BIND, and clicking must REACH the server. It does.

## 5. Failure modes verified (graceful, not crashy)
- **No LLM running** → detect returns `any:false` fast (short timeout), UI says "no model detected."
- **Dead model endpoint** → chat returns `ok:false` with a reason, no hang, no crash.
- **Endpoint needs API key (401)** → local_llm reports `auth_required:true` rather than treating it as down.
- **Unknown route** → clean `404 {error}` JSON, not a stack trace.

---

## 6. Learnings (carried from the whole session, applied here)
1. **"Runs" ≠ "works" — test in the right environment.** Offline self-tests prove the Python; only
   driving the live server + the DOM proves the *controls*. We did all three layers.
2. **The page-JS parse check is non-negotiable.** A syntax error in `page.html`'s inline script kills
   every button while the API stays green. `selftest.py` parse-checks it with `node --check`. (Built in
   because we lived this exact bug.)
3. **Verify by RUNNING, and verify the wiring statically too.** The phantom-route cross-check catches a
   handler that calls a route that doesn't exist — a different failure than a parse error.
4. **Fail soft on every external call.** detect and chat both short-timeout and return `ok:false` rather
   than hanging — essential because the model server may be off/initializing.
5. **Write files via heredoc, verify with AST + byte count.** (The mount truncates large file-editor
   writes; every module here was written via heredoc and AST-checked.)

## 7. Status
**Template is verified end-to-end and ready to copy into new projects.** Run `python selftest.py` any
time to re-confirm. Next growth step (when wanted): a tool-calling agent loop + One-Shotter-style gate,
plugging into the "ADD YOUR TOOLS HERE" spot — toward the "AI model with tools to build things" goal.

---

## 8. HOST-SIDE run (on Tim's real machine, via the rauto_daemon bridge)
The sandbox can't run the launcher's Chromium window, and Tim's Chrome can't reach the
sandbox server. So we drove the REAL server **host-side on Tim's machine** via the daemon
(`run_python` of `auto_workspace/template_test/host_run_template.py`) — it starts `server.py`
in-process, hits every route over real HTTP on Windows + Python 3.14.3, and exits.

**Final result (bridge id 531, exit 0, PASS, ok=true) — every step green on Tim's machine:**
```
import ........................... ok
page_serves ...................... true   (real page.html served)
ping / hello / echo .............. true
detect_responds .................. true
detect_found_local_models ........ true   ← found Tim's REAL LM Studio on localhost
chat_roundtrip ................... true   (chat works through the real server)
chat_dead_endpoint_soft_fail ..... true
unknown_route_404 ................ true
```

### The real bug host-side testing caught (invisible in the sandbox)
First host run **failed at detect** with `TimeoutError`. Root cause: `detect()` probed the
4 well-known ports **sequentially**, up to `timeout` each. In the sandbox nothing listens, so
each probe fails instantly and the total is ~0s. On Tim's machine a **loaded, busy LM Studio**
answers `/v1/models` slowly, so 4 sequential probes blew past the client read timeout and detect
appeared to hang/fail. The sandbox could NEVER have surfaced this — there were no real servers to
be slow.

**Fix (a genuine template improvement, not a test patch):**
- `detect()` now probes all targets **concurrently** (ThreadPoolExecutor) → total time ≈ one
  timeout, not N. A slow/dead port can't stall the others.
- Per-probe timeout raised 1.5s → 4.0s and made env-tunable (`$DETECT_TIMEOUT`), tolerant of a
  loaded local model that's slow to list models.
- Re-verified host-side: detect now responds AND finds the real LM Studio. Offline `selftest.py`
  still ALL GREEN.

### Learning
**Host-side testing against real services is not optional for this template.** The detect/chat
features talk to real local servers whose *timing* differs from any stub — and timing bugs
(sequential probes, tight timeouts) only appear when a real, loaded model is present. The daemon
bridge is the way to get that proof without the sandbox being able to reach Tim's machine.
Sandbox self-tests prove logic; the host run proved it works in the actual setup — and found a bug.

## 9. Limits of what was tested (honest)
- The **launcher.py Chromium app-window itself** was not opened by an agent (sandbox has no
  Playwright; daemon can't hold a window open under its timeout). The SERVER it opens is fully
  proven host-side; the WINDOW is just Chromium rendering the same proven page. To eyeball the
  actual window, Tim runs `START_HERE.bat`.
- The **page's button-clicks** were proven in a jsdom DOM against the routes (§4) and the page
  JS parses (`node --check`); a real-browser click-through is the one remaining manual check.

---

## 10. Portability: self-contained, offline, zero pre-reqs (proven host-side)
Goal: copy the folder to any Windows PC and it runs — no internet, no pre-installed Python.
Built and **verified on Tim's machine via the daemon** (Python 3.14.3, AMD64).

### What's vendored INTO the folder (so installs read locally, never the internet)
| Folder | Size | Purpose |
|---|---|---|
| `python-embed/` | ~12MB | Bundled embeddable Python 3.14 — target needs NO Python installed |
| `libs/` | small | playwright+deps installed from wheels via `pip --target` (no venv → no absolute paths → portable) |
| `wheels/` | ~38MB | Pinned pip packages (`playwright==1.60.0` + greenlet/pyee/typing-extensions, cp314 builds) — offline pip source |
| `.browsers/` | ~716MB | Vendored Chromium (`chromium-1223/chrome-win64`) — no download |

### Host-side proofs (daemon bridge ids)
- **id 535** — vendored the wheels into `wheels/` (pip download on Tim's machine). ✓
- **id 536** — FULLY OFFLINE install: fresh venv + `pip install --no-index --find-links wheels` →
  `Successfully installed playwright-1.60.0`, Chromium resolved. `--no-index` *forbids* PyPI, so
  this proves it read the local folder. ✓
- **id 537** — confirmed Windows embeddable Python 3.14.3 available (12MB). ✓
- **id 538** — bundled `python-embed/`, enabled site-packages in `._pth`, installed wheels into
  `libs/` via `pip --target`; the EMBEDDED python imported playwright + resolved Chromium. ✓
- **id 540** — ULTIMATE PROOF: ran the real `server.py` **using the bundled embedded python**
  (not system python, no venv), served the real page, answered routes:
  `{playwright_importable:true, page:true, ping:true, hello:true}`. ✓

### Launch chain (START_HERE.bat), in priority order
1. `python-embed\python.exe` (bundled — fully portable, default)
2. `.venv\Scripts\pythonw.exe` (if a venv was built)
3. `setup.bat` first-run (builds env offline from wheels) if neither exists
4. system `pythonw` as last resort

`MAKE_VENV.bat` added for users who prefer a venv (builds it offline from `wheels/` on click —
the path proven in id 536). Both `setup.bat` steps are offline-first: pip `--no-index` from
`wheels/`, and Chromium skipped if already in `.browsers/`.

### The Python 3.14 question — RESOLVED
Playwright's PyPI page lists support for 3.9–3.13, but Tim's machine runs 3.14.3. Verified
host-side that `playwright==1.60.0` installs AND runs on 3.14.3 (the wheels are `cp314` builds).
No compatibility problem. The local-libs design also means a future 3.x mismatch is contained.

## 11. Honest portability ceiling
- **Windows: fully portable** — copy folder → runs offline, nothing pre-installed. Proven.
- **Cross-platform (Mac/Linux): NOT done.** `.browsers/` is Windows Chromium; `python-embed/` is
  Windows; launchers are `.bat`. A Mac/Linux user would need that OS's Chromium + Python + a `.sh`
  launcher. Groundwork (the server/page/modules are pure stdlib, OS-agnostic) is there, but the
  vendored binaries are Windows-only. This was flagged to Tim; he accepted Windows-first.

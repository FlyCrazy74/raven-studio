# RAVEN (working title: Raven Studio)

A portable, offline, **capability-gated runtime for local apps and AI**. One self-contained Windows
folder: bundled embeddable Python + libraries + Chromium. It runs offline, no install.

**The spine:** nothing gets authority automatically. Every capability is explicit, off-by-default, and
revocable. Apps are verified coming in (signed) and gated coming out (the capability + MCP gate). Trust
lives in RAVEN, never in the model or the app.

## What's in it
- **Capability runtime** + **window-manager GUI** (C1)
- **MCP/AI gate** — the AI's only hands are gated tools, air-gapped by default (C2)
- **Sign / publish / verify** — Ed25519 -> did:key, deterministic pack, computed risk, tamper detection (C3)
- **Verify -> grant -> run, contained** — off-by-default grants, isolated launch, revoke, can't-escape (C4)
- **Desktop-slim** — tiny download, hash-pinned + publisher-signed fetch-on-first-run (C5/C7)
- **DPAPI at-rest sealing** of high-value state (C6)
- **Developer-password seal** of app code for paid distribution (C7)
- **Gated outbound POST** with SSRF screen + audit (C8)
- **Paid apps** — link-out payment + signed unlock voucher; RAVEN never touches money (C9)
- **The Visible Gate** — a live Gate Monitor + a one-click real gauntlet (C10)

## Honest boundary (stated in-product everywhere)
Enforcement is at RAVEN's **API / browser-origin layer** — real against an app that uses RAVEN's APIs or
runs framed in RAVEN's Chromium. It is **NOT OS isolation** yet (that is Phase 2 / Windows AppContainer):
a native process talking to 127.0.0.1 directly is not contained. A valid **signature proves authorship +
integrity, not safety** — a signed Red app is still Red. The Gate Monitor is **evidence of behaviour**, not
a guarantee. RAVEN binds to **127.0.0.1 only**.

## Run it
- **Start:** double-click `START_HERE.vbs` (hidden launch). Desktop-slim fetches its runtime on first run.
- **Green-bar (verify-don't-trust self-test):** `python-embed\python.exe selftest.py` -> expect `RESULT: ALL GREEN`
  (module tests, page-JS parse, real-Chromium UI click-through, route checker, the management-gate leg).
- **Run the gauntlet (the live demo):** open the **Gate Monitor** window and click **Run the gauntlet** -
  it fires the real break-it suite (tampered bundle, forged voucher, off-allowlist + SSRF POST, oversized
  body, wrong seal password, a sandboxed-app hit on a management route) and you watch every attack get
  refused, live, in the feed.

Version 0.2.0 (M2). Private build; not pushed.

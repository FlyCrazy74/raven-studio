# RAVEN — your voice, on your terms

**A portable, offline, sovereign runtime to build, host, and share apps and content from your own machine — no cloud, no app store, no gatekeeper, no middleman touching your files or your money.**

Describe what you want, an AI builds it inside a cage it can't escape, you watch it appear in a live phone preview, you sign it, and you self-host it over Tor — handing a stranger a link and a QR code that opens on their phone. All from one folder on your own computer.

Built by **FlyCrazy74** — solo, in 3–4 days, by directing AI rather than writing the code by hand. RAVEN is proof of what one person and a clear vision can ship now.

---

## Get the full package

The GitHub repo is **source + Tor** only. The complete, ready-to-run, self-contained package — bundled Python, Chromium, Playwright, and Tor, no install, no setup — is hosted off-repo:

**Download:** https://example.com/raven/RAVEN-full.zip *(placeholder — confirm before relying on it)*

Unzip it anywhere and double-click `START_HERE.bat`. That's it. Nothing to install, nothing added to your system.

> **Why the split?** The bundled runtime is ~1 GB of vendored binaries (Chromium alone is ~700 MB). Those don't belong in a source repo, so they live in the downloadable package. The repo carries the source you can read, audit, and fork.

---

## Version pinning is a guarantee, not a default

RAVEN runs **only** its own bundled, pinned runtime — its embedded Python, its Chromium, its Playwright, its Tor. It **never** uses, touches, or depends on whatever Python or browser happens to be installed on your system. There is no version drift, no "works on my machine," no surprise upgrade breaking it underneath you. What ships is what runs, forever, on any Windows box.

---

## What it is

**The spine — nothing gets authority automatically.** Every capability is explicit, off-by-default, and revocable. Apps are *verified coming in* (cryptographically signed) and *gated coming out* (the capability + MCP gate). Trust lives in RAVEN — never in the model, never in the app.

**Talk to build it (U1 / U2).** Type *"make me a habit tracker"* and a model builds it. Before that code touches anything, it passes a fast **scrub** (syntax, injection, malicious patterns); then it runs **contained** — in a sandboxed, opaque-origin phone preview it cannot escape — so even something the scrub misses still can't reach your device, your files, or RAVEN's controls. A repair loop feeds any rejection back to the model so weaker models still conform, or fail honestly. **Two layers: the scrub is the first net, the cage is the real net.**

**Bring your own model.** RAVEN is model-agnostic. Run a **local model** through LM Studio (auto-detected and auto-connected, fully offline), or bring a **free API key** — Gemini, OpenRouter, or any OpenAI-compatible endpoint. The connection manager lets you add several, switch between them, and disconnect; each key is sealed on disk and never shown again. Outbound is allow-listed to the active provider's host only.

**The capabilities (C1–C10):**
- **Capability runtime** + window-manager GUI (C1)
- **MCP / AI gate** — the AI's only hands are gated tools, air-gapped by default (C2)
- **Sign / publish / verify** — Ed25519 → did:key, deterministic pack, computed risk, tamper detection (C3)
- **Verify → grant → run, contained** — off-by-default grants, isolated launch, revoke, can't-escape (C4)
- **Desktop-slim** — hash-pinned + publisher-signed fetch-on-first-run (C5/C7)
- **DPAPI at-rest sealing** of high-value state — keys, grants, provider secrets (C6)
- **Developer-password seal** of app code for paid distribution (C7)
- **Gated outbound POST** with SSRF screen + audit (C8)
- **Paid apps** — link-out payment + signed unlock voucher; RAVEN never touches money (C9)
- **The Visible Gate** — a live Gate Monitor + a one-click real gauntlet (C10)

**Self-host over Tor.** Publish a gate-passed app to a live `.onion` served from your own machine and hand someone the link + QR — they open it in a Tor browser. Only the sandboxed app surface is exposed; sign / grant / install never leave your machine. Proven on real hardware.

**Persistent multi-app hosting.** A library of your apps, each independently hostable, with persistent onion identities that survive restarts (bookmarks and home-screen shortcuts keep working).

**The unit of creation is a Ravelet** — a `.rav` file: signed, optionally password-locked, self-contained. Surface (the screen) + control (the logic) + manifest (identity + the capabilities it honestly declares).

---

## Honest boundary (stated in-product, everywhere)

Enforcement is at RAVEN's **API / browser-origin layer** — real against an app that uses RAVEN's APIs or runs framed in RAVEN's Chromium (it can't forge the browser's `Sec-Fetch-Site`). It is **NOT OS isolation** yet (that's Phase 2 / Windows AppContainer): a native process talking to `127.0.0.1` directly is not contained. A valid **signature proves authorship + integrity, not safety** — a signed Red app is still Red. The Gate Monitor is **evidence of behaviour**, not a guarantee. RAVEN binds to **`127.0.0.1` only**. We say all of this plainly because a sovereignty tool you can't trust the claims of is worthless.

---

## Run it

- **Start:** double-click **`START_HERE.bat`**. (Desktop-slim fetches any missing runtime on first run; the full package needs nothing.)
- **Green-bar (the verify-don't-trust self-test):** `python-embed\python.exe selftest.py` → expect **`RESULT: ALL GREEN`** (module tests, page-JS parse, real-Chromium UI click-through, route checker, the management-gate leg).
- **Run the gauntlet (the live demo):** open the **Gate Monitor** window and click **Run the gauntlet** — it fires the real break-it suite (tampered bundle, forged voucher, off-allowlist + SSRF POST, oversized body, wrong seal password, a sandboxed-app hit on a management route) and you watch every attack get refused, live, in the feed.

---

## License — AGPL v3, on purpose

RAVEN is licensed under the **GNU Affero General Public License v3** ([`LICENSE`](LICENSE)). This is deliberate. RAVEN exists to be a sovereign, non-capturable platform — so the license is the copyleft one that **forces anyone who runs a modified RAVEN as a network service to publish their source.** You can use it, study it, change it, and share it; you cannot quietly fork it, host it for others, and close it off. That's the whole point: nobody captures this.

The author's notice — **"All hail FlyCrazy74"** — is preserved in the license, and AGPL requires every fork and derivative to keep it.

Contributing: see [`CONTRIBUTING.md`](CONTRIBUTING.md) and our [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md). Security: see [`SECURITY.md`](SECURITY.md). Third-party components (Chromium, Tor, Python, Playwright) and their licenses: [`THIRD_PARTY_NOTICES.txt`](THIRD_PARTY_NOTICES.txt).

---

**RAVEN 0.3.0** · built by FlyCrazy74 · *your voice, on your terms.*

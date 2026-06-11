# Security Policy

## Reporting a vulnerability

Please report security issues privately. Open a **GitHub Security Advisory**
("Security" tab → "Report a vulnerability") rather than a public issue, so a fix
can ship before details are public. We aim to acknowledge within a few days.

## What RAVEN protects (and what it does not)

RAVEN is **honest about its boundary** — this is load-bearing, not marketing:

- **Enforcement is at RAVEN's API / browser-origin layer.** It is real against an app
  that uses RAVEN's APIs or runs framed in RAVEN's bundled Chromium. It is **NOT OS
  isolation** (that is Phase 2 / Windows AppContainer). A native process talking to
  `127.0.0.1` directly is not contained.
- **A valid signature proves authorship + integrity, not safety.** A signed app with a
  Red risk profile is still Red.
- **At-rest sealing (DPAPI)** protects a copied folder and other users — **not** malware
  running as the same Windows user.
- **The developer-password seal protects IP, it is not DRM** — to run, code is unsealed on
  the user's machine and a legitimate user can recover it.
- **RAVEN never moves money.** Paid apps use link-out payment + a signed unlock voucher;
  RAVEN verifies authorship of the voucher, it cannot verify that funds moved.

## Hardening in place

- Backend binds to `127.0.0.1` only, and validates the `Host` header (loopback only) to
  block **DNS-rebinding** against the control plane.
- Sandboxed apps (opaque-origin iframes, `allow-scripts allow-forms` — **no**
  `allow-same-origin`) may reach only `/api/app/call`; all management routes are refused
  server-side for an app-context request.
- App manifests are signature-verified **and** string-validated (app id / capability names /
  pay-links constrained to safe charsets) before anything is rendered in the control plane.
- Capabilities are off by default, explicitly granted, and revocable; every gate decision is
  audited and shown in the live Gate Monitor.
- Outbound POST and MCP tool calls pass a shared SSRF / private-range / allowlist screen.
- App code seal uses scrypt (OWASP-2025 cost) + ChaCha20-Poly1305; signing key is Ed25519.

## Secrets hygiene for contributors

- Never commit private keys or runtime state. `.gitignore` excludes the signing key,
  grants, audits, and sealed stores; `pre-commit` (gitleaks + detect-private-key) and the
  `secret-scan` workflow are the safety net. Run `pre-commit install` after cloning.
- If a secret is ever committed: **rotate it first**, then scrub history
  (`git filter-repo`) and force-push.

#!/usr/bin/env python3
r"""gate_feed.py - RAVEN C10: the ONE live, human-readable feed of every gate decision.

Each gate (MCP tools, network POST, install/verify, voucher redeem, containment) appends ONE
plain-words event here at decision time, BESIDE its existing audit -- this does not replace or
restructure those audits. The Gate Monitor window polls it. 127.0.0.1 only; capped + gitignored.

It is EVIDENCE OF BEHAVIOUR, not a guarantee of safety: it shows the gates RAVEN enforces
(API/origin-layer, Phase-1), not OS-level isolation, and a signed Red app is still Red.
"""
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
FEED_PATH = Path(__file__).resolve().parent / "gate_feed.json"
FEED_MAX = 500

_PLAIN = {
    "host_not_in_allowlist": "host is not in the app's allowlist",
    "ssrf_blocked_internal_address": "blocked: target is a private/localhost/metadata address",
    "ssrf_blocked": "blocked: target is a private/localhost/metadata address",
    "body_too_large": "body exceeds the size cap",
    "post_not_declared": "this app did not declare POST",
    "capability_not_granted": "capability not granted by the user",
    "tool_disabled": "MCP tool is disabled (air-gapped by default)",
    "tool_not_registered": "unknown MCP tool (not in the verified set)",
    "app_context_forbidden": "a sandboxed app may only use /api/app/call",
    "egress_not_allowed": "host is not on the egress allowlist",
}

def _plain(reason):
    r = str(reason or "")
    for k, v in _PLAIN.items():
        if k in r:
            return v
    return r

def emit(source, app, action, verdict, reason):
    try:
        log = json.loads(FEED_PATH.read_text(encoding="utf-8")) if FEED_PATH.exists() else []
        if not isinstance(log, list):
            log = []
        vd = "REFUSED" if str(verdict).upper() in ("REFUSED", "DENY", "DENIED", "REJECT", "REJECTED", "BLOCKED") else "ALLOWED"
        log.append({"ts": int(time.time() * 1000), "source": str(source), "app": str(app or ""),
                    "action": str(action or ""), "verdict": vd, "reason": _plain(reason)})
        FEED_PATH.write_text(json.dumps(log[-FEED_MAX:]), encoding="utf-8")
    except Exception:
        pass

def tail(n=150):
    try:
        log = json.loads(FEED_PATH.read_text(encoding="utf-8"))
        return log[-int(n):] if isinstance(log, list) else []
    except Exception:
        return []

def stats():
    log = tail(FEED_MAX)
    return {"total": len(log), "refused": sum(1 for e in log if e.get("verdict") == "REFUSED"),
            "allowed": sum(1 for e in log if e.get("verdict") == "ALLOWED")}

def clear():
    try:
        FEED_PATH.write_text("[]", encoding="utf-8")
    except Exception:
        pass

def _selftest() -> int:
    clear()
    emit("net", "app.x", "POST api.example.com", "deny", "host_not_in_allowlist")
    emit("verify", "app.y", "install", "ALLOWED", "signature valid + bundle not tampered")
    t = tail(); s = stats()
    ok = (len(t) == 2 and t[0]["verdict"] == "REFUSED" and t[0]["reason"] == "host is not in the app's allowlist"
          and t[1]["verdict"] == "ALLOWED" and s["total"] == 2 and s["refused"] == 1 and s["allowed"] == 1)
    print(("  [pass] " if ok else "  [FAIL] ") + "feed emit/tail/stats + plain-words mapping"); assert ok
    print("\n1 checks passed, 0 failed"); return 0

if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

#!/usr/bin/env python3
r"""mcp_runtime.py - ties RAVEN's policy gate (mcp_gate) to the MCP host (mcp_host) + the
C1 capability grants. The single surface the server routes call. Read-only ops + policy
state work even where the MCP SDK isn't importable (the offline sandbox); a REAL tool call
needs the bundled python (mcp in libs/). Fail-soft throughout."""
from __future__ import annotations
import os, sys
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mcp_gate
import capabilities

ROOT = Path(__file__).resolve().parent
MCP_APP = "raven.mcp"
WORKDIR = str(ROOT / "_mcp_work")
GRANTS_PATH = str(ROOT / "grants.json")

_policy = mcp_gate.Policy()
os.makedirs(WORKDIR, exist_ok=True)


def _grants():
    return capabilities.GrantStore(GRANTS_PATH).get_grants(MCP_APP)


def grant(cap, on):
    g = capabilities.GrantStore(GRANTS_PATH)
    g.set_grant(MCP_APP, cap, bool(on))
    return g.get_grants(MCP_APP)


def mcp_available():
    try:
        import mcp_host
        return mcp_host.available()
    except Exception:
        return False


def _catalog(rugpull=False):
    import mcp_host
    return mcp_host.list_tools(WORKDIR, rugpull=rugpull)


def status():
    return {"available": mcp_available(), "enforce": _policy.enforce, "workdir": WORKDIR,
            "egress": _policy.egress, "tools": _policy.enabled_tools(), "grants": _grants(),
            "baseline_set": _policy.baseline is not None, "audit_recent": _policy.audit_tail(20)}


def tools():
    enabled = _policy.enabled_tools()
    if not mcp_available():
        return {"available": False, "tools": [], "policy": enabled}
    try:
        cat = _catalog()
    except Exception as e:
        return {"available": True, "tools": [], "policy": enabled, "error": type(e).__name__}
    out = []
    for t in cat:
        sp = enabled.get(t["name"], {})
        out.append({"name": t["name"], "description": t.get("description", ""), "schema": t.get("inputSchema"),
                    "enabled": sp.get("enabled", False), "capability": sp.get("capability"),
                    "state_changing": sp.get("state_changing"), "network": sp.get("network")})
    return {"available": True, "tools": out, "policy": enabled}


def set_enabled(tool, on):
    return {"tools": _policy.set_enabled(tool, on)}


def set_enforce(on):
    _policy.set_enforce(on); return {"enforce": _policy.enforce}


def add_egress(host):
    _policy.add_egress(host); return {"egress": _policy.egress}


def audit(n=50):
    return _policy.audit_tail(n)


def call(tool, args, approved=False, rugpull=False):
    if not mcp_available():
        return {"available": False, "decision": "deny", "reason": "mcp_unavailable (bundled python only)"}
    import mcp_host
    try:
        cat = _catalog(rugpull=rugpull)
    except Exception as e:
        return {"available": True, "decision": "deny", "reason": "host_error: " + type(e).__name__}
    if _policy.baseline is None:
        _policy.set_baseline(cat)
    d = _policy.check(tool, args or {}, granted=_grants(), workdir=WORKDIR, catalog=cat, approved=approved)
    if d["decision"] != "allow":
        return {"available": True, "decision": "deny", "reason": d["reason"], "trace": d["trace"]}
    try:
        r = mcp_host.call_tool(WORKDIR, tool, args or {}, rugpull=rugpull)
        return {"available": True, "decision": "allow", "trace": d["trace"], "result": r}
    except Exception as e:
        return {"available": True, "decision": "allow", "trace": d["trace"], "error": "exec_error: " + type(e).__name__}


def _selftest() -> int:
    n = 0
    s = status(); assert "tools" in s and "grants" in s; n += 1; print("  [pass] status() returns policy + grants")
    set_enabled("echo", True); assert _policy.enabled_tools()["echo"]["enabled"]; n += 1; print("  [pass] set_enabled persists")
    grant("fs_read", True); assert _grants().get("fs_read"); grant("fs_read", False); n += 1; print("  [pass] grant() ties to the capability store")
    assert isinstance(audit(5), list); n += 1; print("  [pass] audit() returns a list")
    if mcp_available():
        r = call("echo", {"text": "rt"}); assert r["decision"] == "allow" and r.get("result"); n += 1; print("  [pass] gated echo executes via the real MCP host")
    else:
        print("  [skip] real MCP call (SDK bundled for the embedded python only)")
    print("\n%d checks passed, 0 failed" % n)
    return 0


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

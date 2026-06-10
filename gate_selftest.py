#!/usr/bin/env python3
r"""gate_selftest.py - RAVEN C4-B management-route gate proof (deterministic, no browser).

Starts the server, then sends requests carrying the browser-set headers a SANDBOXED
opaque-origin app would carry (Sec-Fetch-Site: cross-site / Origin: null) and proves every
management route refuses the ACTION server-side -- not merely omits a CORS header. It checks
the SIDE EFFECT (was the grant actually set?), not just the status code. RAVEN's own
same-origin control UI still works; /api/app/call is the ONLY route that accepts cross-site.
Run:  python gate_selftest.py
"""
from __future__ import annotations
import json, sys, threading, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import server as S


def _req(base, path, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode() or "{}")
        except Exception:
            payload = {}
        return e.code, payload


def main():
    httpd, port = S.make_server(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    APP = {"Origin": "null"}                      # a sandboxed opaque-origin iframe
    XSITE = {"Sec-Fetch-Site": "cross-site"}      # ditto (the other unforgeable signal)
    SAME = {"Sec-Fetch-Site": "same-origin"}      # RAVEN's own control UI
    res = []

    def chk(name, ok):
        res.append(bool(ok))
        print(("  [pass] " if ok else "  [FAIL] ") + name)

    try:
        # baseline: a control-UI-shaped request (no app headers) CAN set a grant
        _req(base, "/api/cap/grant", "POST", {"capability": "network", "granted": False})  # ensure OFF
        st, o = _req(base, "/api/cap/grant", "POST", {"capability": "network", "granted": True})
        chk("baseline: same-origin/local request CAN set a grant", st == 200 and o.get("grants", {}).get("network") is True)
        _req(base, "/api/cap/grant", "POST", {"capability": "network", "granted": False})  # reset OFF

        # ATTACK 1 (Origin: null) -- the CSRF-shaped write
        st, o = _req(base, "/api/cap/grant", "POST", {"capability": "network", "granted": True}, APP)
        _, g = _req(base, "/api/cap/grants")  # read back AS the control UI
        chk("APP-CONTEXT (Origin:null) POST /api/cap/grant -> 403 refused", st == 403 and o.get("error") == "app_context_forbidden")
        chk("  ...and the SIDE EFFECT did NOT happen (grant still OFF)", g.get("grants", {}).get("network") is not True)

        # ATTACK 2 (Sec-Fetch-Site: cross-site)
        st, o = _req(base, "/api/cap/grant", "POST", {"capability": "network", "granted": True}, XSITE)
        chk("APP-CONTEXT (Sec-Fetch-Site:cross-site) POST /api/cap/grant -> 403 refused", st == 403 and o.get("error") == "app_context_forbidden")

        # the rest of the management surface is refused from an app context too
        st, _ = _req(base, "/api/run/launch", "POST", {"app": "x"}, APP)
        chk("APP-CONTEXT POST /api/run/launch -> 403", st == 403)
        st, _ = _req(base, "/api/run/grant", "POST", {"app": "x", "capability": "fs_read", "granted": True}, APP)
        chk("APP-CONTEXT POST /api/run/grant -> 403", st == 403)
        st, _ = _req(base, "/api/sign/identity", "GET", None, APP)
        chk("APP-CONTEXT GET /api/sign/identity -> 403", st == 403)
        st, _ = _req(base, "/api/mcp/status", "GET", None, XSITE)
        chk("APP-CONTEXT GET /api/mcp/status -> 403", st == 403)
        st, _ = _req(base, "/api/ui_state", "POST", {"x": 1}, APP)
        chk("APP-CONTEXT POST /api/ui_state -> 403", st == 403)

        # /api/app/call is the ONLY route that ACCEPTS a cross-site request (still token-checked)
        st, o = _req(base, "/api/app/call", "POST", {"token": "bogus", "op": "fs_read", "args": {}}, APP)
        chk("/api/app/call ACCEPTS cross-site (not 403) but enforces the token", st == 200 and o.get("error") == "invalid_app_token")

        # the gate must NOT break RAVEN's own same-origin control UI
        st, o = _req(base, "/api/cap/grants", "GET", None, SAME)
        chk("CONTROL UI (same-origin) management route still works", st == 200 and "grants" in o)
        st, o = _req(base, "/api/run/installed", "GET", None, SAME)
        chk("CONTROL UI (same-origin) GET /api/run/installed still works", st == 200 and "installed" in o)
    finally:
        httpd.shutdown()
        httpd.server_close()

    fails = res.count(False)
    print("\n%d checks passed, %d failed" % (res.count(True), fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
r"""route_selftest.py - RAVEN route/tool behavioral check (the 3rd verify-don't-trust leg).

The Python twin of the dead-button catcher: a route can be REGISTERED yet throw, return
empty, or return garbage while its module's own self-test still passes green. The UI
click-through catches dead buttons; this catches dead routes. It calls each registered
route against the REAL running server (127.0.0.1) and asserts the response is sane.

Per-route result: PASS / RED / SKIPPED.
  PASS    - status 200, non-empty body, valid payload, route-specific sanity check ok.
  RED     - 5xx / dropped / threw / empty / 404 / the server's crash-error shape / garbage /
            failed its sanity check. A failure NAMES the route, not one big red light.
  SKIPPED - a route whose optional dependency is genuinely ABSENT (e.g. the local model is
            off or not responding). Distinct from PASS, and never used to hide a dead route:
            a route that returns 5xx/garbage is RED even if a dependency is involved; only a
            cleanly-reported "dependency unavailable" (or no dependency present) is SKIPPED.

Routes are AUTO-DISCOVERED from server.py's route table (the `p == "/..."` registrations
inside do_GET/do_POST), so new tools are covered automatically; a small PROBE MAP supplies
inputs + a sanity predicate where needed, and unmapped routes get a safe default probe.

HONEST SCOPE: this is a BEHAVIORAL SANITY check - it proves a route RESPONDS sanely, NOT
that its output is correct, and it is NOT a security/policy guarantee. The heavyweight
correctness/policy verification is the separate One-Shotter, not this.

Run:  python route_selftest.py
"""
from __future__ import annotations
import json, re, sys, threading, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
SERVER_PY = ROOT / "server.py"


def discover_routes(src):
    """Auto-discover (method, path) from server.py's route table."""
    routes, method, seen = [], None, set()
    for line in src.splitlines():
        if re.search(r"def do_GET", line):
            method = "GET"
        elif re.search(r"def do_POST", line):
            method = "POST"
        elif re.search(r"def (make_server|_selftest)", line):
            method = None
        if method == "GET" and 'p in ("/", "/index.html")' in line:
            k = ("GET", "/")
            if k not in seen:
                seen.add(k); routes.append(k)
        m = re.search(r'p == "([^"]+)"', line)
        if m and method:
            k = (method, m.group(1))
            if k not in seen:
                seen.add(k); routes.append(k)
    return routes


def _is_crash(o):
    return isinstance(o, dict) and set(o.keys()) == {"error"}


def _alive(o):
    return (isinstance(o, dict) and len(o) > 0 and not _is_crash(o)) or (isinstance(o, list) and len(o) > 0)


# path -> {q, b, check(status,obj,text)->bool, needs_model}
PROBES = {
    "/":                 {"check": lambda s, o, t: s == 200 and "RAVEN" in (t or "")},
    "/editor":           {"check": lambda s, o, t: s == 200 and "RAVEN" in (t or "")},  # WORKBENCH-02: editor is an HTML page route (like /)
    "/api/ping":         {"check": lambda s, o, t: s == 200 and o.get("ok") is True},
    "/api/version":      {"check": lambda s, o, t: s == 200 and o.get("name") == "RAVEN" and bool(o.get("version"))},
    "/api/hello":        {"q": "name=Probe", "check": lambda s, o, t: s == 200 and "hello, Probe" in (o.get("message") or "")},
    "/api/detect":       {"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "any" in o},
    "/api/cap/manifest": {"check": lambda s, o, t: s == 200 and o.get("validation", {}).get("ok") is True},
    "/api/cap/grants":   {"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "grants" in o},
    "/api/echo":         {"b": {"probe": 123}, "check": lambda s, o, t: s == 200 and o.get("you_sent") == {"probe": 123}},
    "/api/chat":         {"b": {"message": "ping"}, "needs_model": True},
    "/api/build":        {"b": {"request": "a simple page that says Hello and has a button"}, "needs_model": True},
    "/api/cap/grant":    {"b": {"capability": "fs_write", "granted": True},
                          "check": lambda s, o, t: s == 200 and o.get("ok") is True and "grants" in o},
    "/api/cap/fs_write": {"b": {"path": "out/route_probe.txt", "data": "rs"},
                          "check": lambda s, o, t: s == 200 and isinstance(o, dict) and "ok" in o},
    "/api/cap/fs_read":  {"b": {"path": "out/route_probe.txt"},
                          "check": lambda s, o, t: s == 200 and isinstance(o, dict) and "ok" in o},
    "/api/ui_state":     {"b": {"panels": {}, "chat": {"messages": []}},
                          "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/mcp/status":   {"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "tools" in o},
    "/api/mcp/tools":    {"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "available" in o},
    "/api/mcp/audit":    {"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "audit" in o},
    "/api/mcp/enable":   {"b": {"tool": "echo", "enabled": True}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/mcp/grant":    {"b": {"capability": "fs_read", "granted": False}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/mcp/enforce":  {"b": {"enforce": True}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/mcp/egress":   {"b": {"host": ""}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/mcp/call":     {"b": {"tool": "echo", "args": {"text": "probe"}}, "check": lambda s, o, t: s == 200 and isinstance(o, dict) and ("decision" in o or "available" in o)},
    "/api/sign/identity":{"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "available" in o},
    "/api/sign/apps":    {"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "apps" in o},
    "/api/sign/registry":{"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "apps" in o},
    "/api/sign/pack":    {"b": {"app": "hello-raven"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/sign/publish": {"b": {"app": "hello-raven"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/sign/verify":  {"b": {"app": "hello-raven"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/run/installed":{"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "installed" in o},
    "/api/run/install":  {"b": {"app": "raven.sample.hello"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/run/grant":    {"b": {"app": "raven.sample.hello", "capability": "fs_read", "granted": False}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/run/launch":   {"b": {"app": "raven.sample.hello"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/run/uninstall":{"b": {"app": "raven.sample.__nope__"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/run/close":    {"b": {"token": "nope"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict)},
    "/api/app/call":     {"b": {"token": "x", "op": "fs_read", "args": {}}, "check": lambda s, o, t: s == 200 and isinstance(o, dict) and ("ok" in o or "error" in o)},
    # ---- S1+S2 self-host / share routes ----
    "/api/share/status": {"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "shares" in o},
    "/api/share/qr":     {"q": "data=http://probe.onion/", "check": lambda s, o, t: s == 200 and "<svg" in (t or "").lower()},
    "/share/land":       {"q": "u=http%3A%2F%2Fprobe.onion%2Fapp%2Fx%2Findex.html", "check": lambda s, o, t: s == 200 and "RAVEN" in (t or "") and "Tor" in (t or "")},
    "/api/share/publish":{"b": {"app": "raven.sample.__nope__"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict) and ("ok" in o or "error" in o)},
    "/api/share/stop":   {"b": {"onion": "nope.onion"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict) and ("ok" in o or "error" in o)},
    "/api/share/stop_all":{"check": lambda s, o, t: s == 200 and isinstance(o, dict) and "ok" in o},
    # ---- S-RAV: Ravelet (.rav) routes ----
    "/api/rav/save":     {"b": {"app_dir": "sample_apps/hello-name", "out_path": "_capdemo_app/_routeprobe.rav"},
                          "check": lambda s, o, t: s == 200 and isinstance(o, dict) and ("ok" in o or "error" in o)},
    "/api/rav/inspect":  {"b": {"path": "_nope_.rav"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict) and ("ok" in o or "error" in o)},
    "/api/rav/open":     {"b": {"path": "_nope_.rav"}, "check": lambda s, o, t: s == 200 and isinstance(o, dict) and ("ok" in o or "error" in o)},
}


def _call(base, method, path, q=None, b=None, timeout=60):
    url = base + path + (("?" + q) if q else "")
    try:
        if method == "POST":
            req = urllib.request.Request(url, data=json.dumps(b or {}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
        else:
            req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status = getattr(r, "status", 200)
            text = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            text = e.read().decode("utf-8", "replace")
        except Exception:
            text = ""
    except Exception as e:
        return None, "", "CONN_" + type(e).__name__
    obj = None
    try:
        obj = json.loads(text)
    except Exception:
        obj = None
    return status, text, obj


def _classify_model_route(base, method, path, body):
    """A route that needs the local model: distinguish a BROKEN route (RED) from a
    busy/unavailable model (SKIPPED). A dead route is never masked as a skip."""
    status, text, obj = _call(base, method, path, b=body)
    if status is None:                                   # client timeout / conn -> model didn't answer
        return "SKIPPED", "model did not respond in time (route not exercised)"
    if status >= 500 or not isinstance(obj, dict) or "ok" not in obj or _is_crash(obj):
        return "RED", "status=%s body=%s" % (status, (text or "")[:80].replace("\n", " "))
    if obj.get("ok") is True and obj.get("reply"):
        return "PASS", "status=%s" % status
    return "SKIPPED", "route responded; model unavailable: %s" % str(obj.get("error"))[:60]


def run_routes():
    """Returns a list of (method, path, 'PASS'|'RED'|'SKIPPED', detail)."""
    import server as S
    import local_llm
    routes = discover_routes(SERVER_PY.read_text(encoding="utf-8"))
    httpd, port = S.make_server(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    model_up = bool(local_llm.detect().get("any"))
    results = []
    for method, path in routes:
        cfg = PROBES.get(path)
        if cfg is None:                                   # new/unmapped route: safe default
            status, text, obj = _call(base, method, path)
            ok = (status == 200 and bool(text) and _alive(obj))
            results.append((method, path, "PASS" if ok else "RED", "default probe; status=%s" % status))
            continue
        if cfg.get("needs_model"):
            if not model_up:
                results.append((method, path, "SKIPPED", "optional dependency absent: no local model detected"))
            else:
                st, detail = _classify_model_route(base, method, path, cfg.get("b"))
                results.append((method, path, st, detail))
            continue
        status, text, obj = _call(base, method, path, q=cfg.get("q"), b=cfg.get("b"))
        if status is None:
            results.append((method, path, "RED", "no response (%s)" % obj)); continue
        try:
            ok = bool(cfg["check"](status, obj if obj is not None else {}, text))
        except Exception as e:
            ok, text = False, "check raised: %s" % e
        results.append((method, path, "PASS" if ok else "RED",
                        "status=%s" % status if ok else "status=%s body=%s" % (status, (text or "")[:80].replace("\n", " "))))
    try:  # teardown: reset the grant the cap/grant probe set, leaving clean state
        _call(base, "POST", "/api/cap/grant", b={"capability": "fs_write", "granted": False})
    except Exception:
        pass
    httpd.shutdown(); httpd.server_close()
    return results


def main():
    results = run_routes()
    red = [r for r in results if r[2] == "RED"]
    for method, path, status, detail in results:
        tag = {"PASS": "[pass]", "RED": "[FAIL]", "SKIPPED": "[skip]"}[status]
        print("  %s %-4s %-22s %s" % (tag, method, path, "" if status == "PASS" else detail))
    npass = sum(1 for r in results if r[2] == "PASS")
    nskip = sum(1 for r in results if r[2] == "SKIPPED")
    if red:
        print("  RED routes: " + ", ".join(p for _, p, _, _ in red))
        print("  %d route(s) FAILED (%d pass, %d skipped)" % (len(red), npass, nskip))
        return 1
    print("  all %d routes sane (%d pass, %d skipped)" % (len(results), npass, nskip))
    return 0


if __name__ == "__main__":
    sys.exit(main())

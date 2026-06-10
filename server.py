#!/usr/bin/env python3
r"""server.py - RAVEN: the local backend + JSON API for your app.

RAVEN is a portable, offline, capability-gated runtime for local apps. This is
where YOUR LOGIC AND TOOLS LIVE. The launcher serves this; the page.html
front-end calls the routes below via fetch('/api/...'). To add a capability:

  1. Write a plain Python function (or call out to any library/API you like).
  2. Register a route for it in `do_GET` or `do_POST` below — see
     "ADD YOUR TOOLS HERE". Return a dict/list; it's JSON-encoded automatically.

No framework needed (stdlib http.server). Localhost-only by design. Core modules
are imported at top (main thread) so no first-time import runs inside a request
handler thread, and any route exception is logged + returned as a clean 500.
Run the self-test:  python server.py --selftest
"""
from __future__ import annotations

import json
import sys
import traceback
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

# Make sibling modules importable no matter how this file is launched. The bundled
# embeddable python uses a ._pth that does NOT add the script's own directory to
# sys.path, so a bare `python server.py` there can't see local_llm/llm_chat/etc.
# unless we add it ourselves. (The launcher already does this; this makes server.py
# self-sufficient when run directly, e.g. by the self-test.)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import local_llm
import llm_chat
import capabilities
import ui_state
import mcp_runtime
import raven_sign
import raven_run
import gate_feed
import gauntlet

ROOT = Path(__file__).resolve().parent
import sealed_store
# C6: one-time, transparent DPAPI at-rest migration of the high-value stores (signing key,
# grants, trust record, MCP policy). Idempotent; a no-op where DPAPI is unavailable (sandbox).
try:
    sealed_store.migrate_all(ROOT)
except Exception:
    pass
PAGE_PATH = ROOT / "page.html"
VERSION_PATH = ROOT / "VERSION"


def _page() -> str:
    try:
        return PAGE_PATH.read_text(encoding="utf-8")
    except Exception as e:
        return "<!doctype html><meta charset=utf-8><h1>RAVEN</h1><pre>page.html missing: %s</pre>" % e


def _version() -> dict:
    """Read the VERSION stamp (semver + build date) for /api/version."""
    name, version, build_date = "RAVEN", "0.0.0", "unknown"
    try:
        lines = [ln.strip() for ln in VERSION_PATH.read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.strip().startswith("#")]
        if lines:
            version = lines[0]
        if len(lines) > 1:
            build_date = lines[1]
    except Exception:
        pass
    return {"name": name, "version": version, "build_date": build_date}


def _read_body(handler) -> dict:
    try:
        n = int(handler.headers.get("Content-Length", 0))
        if n <= 0:
            return {}
        raw = handler.rfile.read(n)
        return json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        return {}


# ============================================================================
#  ADD YOUR TOOLS HERE — plain functions. Each returns a JSON-able dict/list.
#  (These two are examples; replace/extend them.)
# ============================================================================
def tool_hello(name: str = "world") -> dict:
    return {"message": "hello, %s" % (name or "world"), "ok": True}


def tool_echo(payload: dict) -> dict:
    return {"you_sent": payload, "ok": True}
# ============================================================================


# ---- RAVEN capability runtime (inbound): a tiny built-in demo app so the gate
#      can be exercised end-to-end. This is NOT the Contract-4 grant UI; the
#      /api/cap/* routes below read/SET grants (a simple test setter) and call
#      the gated APIs in capabilities.py. grants.json IS the capability state store.
CAP_STORE_PATH = ROOT / "grants.json"
CAP_DEMO_ROOT = ROOT / "_capdemo_app"
CAP_DEMO_APP = "raven.demo.capdemo"
CAP_DEMO_MANIFEST = {
    "app": CAP_DEMO_APP,
    "name": "RAVEN Capability Demo",
    "capabilities": {
        "fs_write": {"justification": "Save a note you type.", "paths": ["out"]},
        "fs_read":  {"justification": "Read back the saved note.", "paths": ["out"]},
        "network":  {"justification": "Fetch a URL you enter.", "allowed_hosts": []},
    },
}


def _cap_ctx():
    """Return (capabilities module, AppCapabilities for the demo app, GrantStore)."""
    CAP_DEMO_ROOT.mkdir(parents=True, exist_ok=True)
    store = capabilities.GrantStore(str(CAP_STORE_PATH))
    ctx = capabilities.AppCapabilities(CAP_DEMO_APP, CAP_DEMO_MANIFEST, str(CAP_DEMO_ROOT), store)
    return capabilities, ctx, store


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass  # quiet; remove this line to see request logs

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, obj, "application/json")

    def _fail(self, e):
        # a route error is logged server-side AND returned as a clean 500 (never a dropped conn)
        traceback.print_exc()
        return self._json({"error": type(e).__name__ + ": " + str(e)[:300]}, 500)

    def _appjson(self, obj, code=200):
        # responses for a sandboxed-iframe app's per-app channel (opaque origin -> needs CORS)
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _serve_app(self, p):
        rest = p[len("/app/"):]
        parts = rest.split("/", 1)
        tok = parts[0]
        rel = parts[1] if len(parts) > 1 else "index.html"
        f = raven_run.serve_app(tok, rel)
        if not f:
            return self._send(404, {"error": "app file not found"})
        data = f.read_bytes()
        if f.suffix == ".html":
            inj = ("<script>window.RAVEN_APP_TOKEN=%s;</script>" % json.dumps(tok)).encode("utf-8")
            data = data.replace(b"</head>", inj + b"</head>", 1) if b"</head>" in data else inj + data
            return self._send(200, data, "text/html; charset=utf-8")
        ctype = {"css": "text/css", "js": "application/javascript", "json": "application/json"}.get(f.suffix.lstrip("."), "application/octet-stream")
        return self._send(200, data, ctype)

    def _is_app_context(self):
        # Headers the BUNDLED Chromium sets on every request and a framed (opaque-origin)
        # web app CANNOT forge or override -> our unforgeable "this came from a running app" signal.
        if (self.headers.get("Sec-Fetch-Site") or "") == "cross-site":
            return True
        if (self.headers.get("Origin") or "").strip().lower() == "null":
            return True
        return False

    def _guard_management(self, p):
        # A running app reaches RAVEN ONLY through /api/app/call. EVERY other /api/* route is a
        # management/control route, refused server-side BEFORE any side effect for an app-context
        # request. (CORS only hides the *response*; this denies the *action* -> stops a CSRF-shaped
        # write like a no-cors POST to /api/cap/grant.) Non-app callers (RAVEN's same-origin control
        # UI, local self-tests) carry no cross-site/null signal and pass through unchanged.
        if p.startswith("/api/") and p != "/api/app/call" and self._is_app_context():
            gate_feed.emit("containment", "(sandboxed app)", "reach %s" % p, "REFUSED", "a sandboxed app may only use /api/app/call")
            self._json({"ok": False, "error": "app_context_forbidden",
                        "detail": "a running app may reach only /api/app/call; management routes require RAVEN's same-origin control UI (Phase-1 browser/origin-layer enforcement, not OS isolation)."}, 403)
            return True
        return False

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---- GET routes ----
    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        try:
            if self._guard_management(p):
                return
            if p in ("/", "/index.html"):
                return self._send(200, _page(), "text/html; charset=utf-8")
            if p == "/api/gate/feed":
                return self._json({"feed": gate_feed.tail(150), "stats": gate_feed.stats()})
            if p.startswith("/app/"):
                return self._serve_app(p)
            if p == "/api/ping":
                return self._json({"ok": True, "app": "raven"})
            if p == "/api/version":
                return self._json(_version())

            # ---- ADD YOUR GET ROUTES HERE ----
            if p == "/api/hello":
                name = parse_qs(u.query).get("name", ["world"])[0]
                return self._json(tool_hello(name))
            if p == "/api/detect":
                return self._json(local_llm.detect())
            # -----------------------------------

            # ---- RAVEN capability runtime (inbound) — demo/exercise routes ----
            if p == "/api/cap/manifest":
                return self._json({"manifest": CAP_DEMO_MANIFEST,
                                   "validation": capabilities.validate_manifest(CAP_DEMO_MANIFEST)})
            if p == "/api/cap/grants":
                _, _, store = _cap_ctx()
                return self._json({"app": CAP_DEMO_APP, "grants": store.get_grants(CAP_DEMO_APP)})
            if p == "/api/ui_state":
                return self._json(ui_state.load())
            if p == "/api/mcp/status":
                return self._json(mcp_runtime.status())
            if p == "/api/mcp/tools":
                return self._json(mcp_runtime.tools())
            if p == "/api/mcp/audit":
                return self._json({"audit": mcp_runtime.audit(80)})
            if p == "/api/sign/identity":
                return self._json(raven_sign.identity_info())
            if p == "/api/sign/apps":
                return self._json(raven_sign.list_apps())
            if p == "/api/sign/registry":
                return self._json(raven_sign.registry_index())
            if p == "/api/run/installed":
                return self._json(raven_run.installed())
            # -------------------------------------------------------------------

            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._fail(e)

    # ---- POST routes ----
    def do_POST(self):
        u = urlparse(self.path)
        p = u.path
        body = _read_body(self)
        try:
            if self._guard_management(p):
                return
            # ---- ADD YOUR POST ROUTES HERE ----
            if p == "/api/echo":
                return self._json(tool_echo(body))
            if p == "/api/chat":
                return self._json(llm_chat.chat_turn(
                    body.get("message", ""), body.get("history", []),
                    system=body.get("system"), base_url=body.get("base_url"),
                    model=body.get("model"), api_key=body.get("api_key")))
            # ------------------------------------

            # ---- RAVEN capability runtime (inbound) — demo/exercise routes ----
            if p == "/api/cap/grant":
                _, _, store = _cap_ctx()
                cap = body.get("capability")
                if cap not in CAP_DEMO_MANIFEST["capabilities"]:
                    return self._json({"ok": False, "error": "unknown capability for demo app",
                                       "capability": cap}, 400)
                store.set_grant(CAP_DEMO_APP, cap, bool(body.get("granted")))
                return self._json({"ok": True, "app": CAP_DEMO_APP,
                                   "grants": store.get_grants(CAP_DEMO_APP)})
            if p == "/api/cap/fs_write":
                _, ctx, _ = _cap_ctx()
                return self._json(ctx.fs_write(body.get("path", "out/note.txt"), body.get("data", "")))
            if p == "/api/cap/fs_read":
                _, ctx, _ = _cap_ctx()
                return self._json(ctx.fs_read(body.get("path", "out/note.txt")))
            if p == "/api/ui_state":
                return self._json(ui_state.save(body))
            if p == "/api/mcp/enable":
                return self._json(mcp_runtime.set_enabled(body.get("tool"), bool(body.get("enabled"))))
            if p == "/api/mcp/grant":
                return self._json({"grants": mcp_runtime.grant(body.get("capability"), bool(body.get("granted")))})
            if p == "/api/mcp/enforce":
                return self._json(mcp_runtime.set_enforce(bool(body.get("enforce", True))))
            if p == "/api/mcp/egress":
                return self._json(mcp_runtime.add_egress(body.get("host", "")))
            if p == "/api/mcp/call":
                return self._json(mcp_runtime.call(body.get("tool"), body.get("args") or {}, approved=bool(body.get("approved")), rugpull=bool(body.get("rugpull"))))
            if p == "/api/sign/pack":
                return self._json(raven_sign.pack_app(body.get("app")))
            if p == "/api/sign/publish":
                return self._json(raven_sign.publish_app(body.get("app")))
            if p == "/api/sign/verify":
                return self._json(raven_sign.verify_app(body.get("app")))
            if p == "/api/sign/tally":
                return self._json(raven_sign.tally_for(body.get("app")))
            if p == "/api/sign/voucher":
                return self._json({"voucher": raven_sign.mint_voucher(body.get("app"), body.get("password") or "")})
            if p == "/api/run/install":
                return self._json(raven_run.install(body.get("app"), confirm_unknown=bool(body.get("confirm_unknown"))))
            if p == "/api/run/unseal":
                return self._json(raven_run.unseal(body.get("app"), body.get("password") or ""))
            if p == "/api/run/redeem":
                return self._json(raven_run.redeem(body.get("app"), body.get("voucher") or ""))
            if p == "/api/run/confirm":
                return self._json(raven_run.fetch_confirm(body.get("app")))
            if p == "/api/gate/gauntlet":
                return self._json(gauntlet.run(port=self.server.server_address[1]))
            if p == "/api/run/grant":
                return self._json(raven_run.grant(body.get("app"), body.get("capability"), bool(body.get("granted"))))
            if p == "/api/run/launch":
                return self._json(raven_run.launch(body.get("app")))
            if p == "/api/run/uninstall":
                return self._json(raven_run.uninstall(body.get("app")))
            if p == "/api/run/close":
                return self._json(raven_run.close_token(body.get("token")))
            if p == "/api/app/call":
                return self._appjson(raven_run.app_call(body.get("token"), body.get("op"), body.get("args") or {}))
            # -------------------------------------------------------------------

            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._fail(e)


def make_server(port=0):
    """For tests / the launcher: bind (not yet serving) and return (httpd, port)."""
    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return httpd, httpd.server_address[1]


def _selftest() -> int:
    """Offline smoke test of the API — no browser. /api/detect probes localhost,
    so the client timeout is generous (a loaded local model is slow to answer)."""
    import threading, urllib.request
    httpd, port = make_server(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    n = 0

    def get(path):
        return json.loads(urllib.request.urlopen(base + path, timeout=20).read().decode())

    def post(path, obj):
        req = urllib.request.Request(base + path, data=json.dumps(obj).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        return json.loads(urllib.request.urlopen(req, timeout=20).read().decode())

    assert "RAVEN" in _page(); n += 1; print("  [pass] page.html serves (RAVEN brand present)")
    assert get("/api/ping")["ok"] is True; n += 1; print("  [pass] /api/ping")
    assert get("/api/version")["name"] == "RAVEN"; n += 1; print("  [pass] /api/version")
    assert get("/api/hello?name=Tim")["message"] == "hello, Tim"; n += 1; print("  [pass] /api/hello GET")
    assert post("/api/echo", {"x": 1})["you_sent"] == {"x": 1}; n += 1; print("  [pass] /api/echo POST")
    assert "any" in get("/api/detect"); n += 1; print("  [pass] /api/detect responds")
    assert get("/api/cap/manifest")["validation"]["ok"] is True; n += 1; print("  [pass] /api/cap/manifest (capability runtime wired)")
    httpd.shutdown(); httpd.server_close()
    print("\n%d checks passed, 0 failed" % n)
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", 8770), Handler)
    print("serving at http://127.0.0.1:8770/  (Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass

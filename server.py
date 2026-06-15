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
import threading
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
import raven_model
import raven_build
import capabilities
import ui_state
import mcp_runtime
import raven_sign
import ravelet_tabs
import raven_onion
import raven_workbench
import raven_scaffold
import raven_restore
import raven_plugins
import raven_run
import gate_feed
import gauntlet
import raven_share
import raven_rav
import raven_library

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


EDITOR_PATH = ROOT / "editor.html"


def _editor() -> str:
    try:
        return EDITOR_PATH.read_text(encoding="utf-8")
    except Exception as e:
        return "<!doctype html><meta charset=utf-8><h1>RAVEN editor</h1><pre>editor.html missing: %s</pre>" % e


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


MAX_BODY_BYTES = 2_000_000        # HARDEN V1: hard cap on a request body -> never read an oversized body into memory (DoS guard)
_INFLIGHT = threading.Semaphore(64)  # HARDEN V-DoS: cap concurrent in-flight connections (thread/flood guard)


def _read_body(handler) -> dict:
    try:
        n = int(handler.headers.get("Content-Length", 0))
        if n <= 0:
            return {}
        if n > MAX_BODY_BYTES:        # HARDEN V1: refuse oversized -> do NOT read it (memory-DoS guard)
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
    timeout = 30  # HARDEN V-DoS: per-connection socket timeout -> idle / slow-loris connections die

    def handle(self):
        # HARDEN V-DoS: cap concurrent connections; shed load when saturated (protects the host).
        if not _INFLIGHT.acquire(timeout=2):
            try: self.close_connection = True
            except Exception: pass
            return
        try:
            BaseHTTPRequestHandler.handle(self)
        finally:
            try: _INFLIGHT.release()
            except Exception: pass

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
        # HARDEN V2: full detail logged server-side ONLY; client gets a GENERIC error (no host paths,
        # username, or exception text that could disclose internals).
        traceback.print_exc()
        return self._json({"ok": False, "error": "internal_error"}, 500)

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

    def _host_ok(self):
        # DNS-rebinding defense: a browser tricked into resolving an attacker domain to
        # 127.0.0.1 still sends that domain in the Host header. RAVEN's control plane grants
        # capabilities, so we accept ONLY loopback Host values (any port). A rebound request
        # carries Host: evil.com -> refused here, BEFORE _guard_management/Origin checks (which
        # a same-origin-after-rebind request would otherwise slip past). Loopback binding alone
        # does not stop this; Host validation does. (2025 best practice for localhost servers.)
        raw = (self.headers.get("Host") or "").strip()
        if not raw:
            return False
        if raw.startswith("["):                      # bracketed IPv6, e.g. [::1]:8770
            host = raw[1:raw.index("]")] if "]" in raw else raw[1:]
        elif raw.count(":") == 1:                    # host:port
            host = raw.rsplit(":", 1)[0]
        else:                                        # bare host or bare IPv6 (::1)
            host = raw
        return host.strip().lower() in ("127.0.0.1", "localhost", "::1")

    def _guard_host(self):
        if not self._host_ok():
            self._send(403, {"ok": False, "error": "bad_host",
                             "detail": "RAVEN serves loopback only; unexpected Host header refused (DNS-rebinding guard)."})
            return True
        return False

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
        if self._guard_host():
            return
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
            if self._guard_host():
                return
            if self._guard_management(p):
                return
            if p in ("/", "/index.html"):
                return self._send(200, _page(), "text/html; charset=utf-8")
            if p == "/editor":
                return self._send(200, _editor(), "text/html; charset=utf-8")
            if p == "/api/gate/feed":
                return self._json({"feed": gate_feed.tail(150), "stats": gate_feed.stats()})
            if p == "/api/share/status":
                return self._json(raven_share.SHARES.status())
            if p == "/api/restore/status":
                # RAVEN-RESTORE-01: last boot restore + self-check report (real reachability)
                return self._json(raven_restore.last_report())
            if p == "/api/restore/check":
                # RAVEN-RESTORE-01: re-run the self-check against CURRENT live state (no false-green)
                return self._json(raven_restore.check_now())
            if p == "/api/app/plugins":
                # PLUGIN-SYSTEM-01: the installable plugin catalog
                return self._json(raven_plugins.list_plugins())
            if p == "/api/lib/list":
                return self._json(raven_library.list_library())
            if p == "/api/share/qr":
                data = parse_qs(u.query).get("data", [""])[0]
                return self._send(200, raven_share.qr_svg(data), "image/svg+xml")
            if p == "/share/land":
                try:
                    html = (ROOT / "share_landing.html").read_text(encoding="utf-8")
                except Exception as _e:
                    html = "<h1>RAVEN share</h1><p>landing page missing</p>"
                return self._send(200, html, "text/html; charset=utf-8")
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
            if p == "/api/model/status":
                return self._json(raven_model.status())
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
            if self._guard_host():
                return
            if self._guard_management(p):
                return
            # ---- ADD YOUR POST ROUTES HERE ----
            if p == "/api/echo":
                return self._json(tool_echo(body))
            if p == "/api/chat":
                # U1: route through raven_model -> active provider (remote key if configured,
                # else auto-connected LM Studio) with the model-agnostic system prompt prepended.
                return self._json(raven_model.chat_active(
                    body.get("message", ""), body.get("history", [])))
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
            if p == "/api/tab/open":
                # RAVEN-TABS-01: open an installed ravelet on its OWN port (own origin -> own tab).
                return self._json(ravelet_tabs.open_backend(body.get("app")))
            if p == "/api/tab/close":
                return self._json(ravelet_tabs.close_backend(body.get("app")))
            if p == "/api/tab/status":
                return self._json(ravelet_tabs.status())
            if p == "/api/onion/fetch":
                # RAVEN-TORVIEW-01: open/read a .onion over the EXISTING Tor SOCKS proxy. No grant; onion-only.
                return self._json(raven_onion.fetch(body.get("url"), body.get("method", "GET"), body.get("body"),
                                                    timeout=int(body.get("timeout", 30) or 30)))
            if p == "/api/onion/render":
                # dedicated Tor-routed Chromium context renders the real visitor page (onion-only).
                return self._json(raven_onion.render(body.get("url")))
            if p == "/api/onion/view":
                # preview pane "Tor View": start a localhost reverse-proxy (own port) -> the app's live
                # .onion over the EXISTING Tor. Accepts {onion} or {app}. Onion-only; isolated origin.
                _ov = body.get("onion") or raven_onion.onion_for_app(body.get("app"))
                if not _ov:
                    return self._json({"ok": False, "error": "no_onion", "reason": "share this ravelet over Tor first"})
                return self._json(raven_onion.start_view(_ov))
            if p == "/api/onion/view_stop":
                return self._json(raven_onion.stop_view(port=body.get("port"), onion=body.get("onion")))
            if p == "/api/app/source/list":
                return self._json(raven_workbench.list_files(body.get("app")))
            if p == "/api/app/source/get":
                return self._json(raven_workbench.get_file(body.get("app"), body.get("path")))
            if p == "/api/app/source/save":
                return self._json(raven_workbench.save_file(body.get("app"), body.get("path"), body.get("content")))
            if p == "/api/app/gate":
                return self._json(raven_workbench.gate(body.get("app")))
            if p == "/api/app/ai_edit":
                return self._json(raven_workbench.ai_edit(body.get("app"), body.get("path"), body.get("request")))
            if p == "/api/app/new":
                # NEW-RAVELET-STD: create a new ravelet from the canonical gate-green server template
                return self._json(raven_scaffold.new_ravelet(body.get("name")))
            if p == "/api/app/plugin/add":
                # PLUGIN-SYSTEM-01: drop a plugin into a ravelet (folder-confined, caps merge, then re-gate)
                return self._json(raven_plugins.add_plugin(body.get("app"), body.get("plugin")))
            if p == "/api/app/call":
                return self._appjson(raven_run.app_call(body.get("token"), body.get("op"), body.get("args") or {}))
            if p == "/api/share/publish":
                return self._json(raven_share.SHARES.publish(body.get("app")))
            if p == "/api/share/stop":
                return self._json(raven_share.SHARES.stop(body.get("onion")))
            if p == "/api/share/stop_all":
                return self._json(raven_share.SHARES.stop_all())
            if p == "/api/rav/save":
                # Save the active/installed app as a .rav Ravelet (C3 sign + optional C7 password seal).
                return self._json(raven_rav.pack_rav(body.get("app_dir"), body.get("out_path"), seal_password=(body.get("password") or None)))
            if p == "/api/rav/inspect":
                return self._json(raven_rav.inspect_rav(body.get("path")))
            if p == "/api/rav/open":
                # Verify (sig+hash) BEFORE anything runs; unseal iff sealed+password; install.
                return self._json(raven_rav.open_rav(body.get("path"), password=(body.get("password") or None), confirm_unknown=bool(body.get("confirm_unknown"))))
            if p == "/api/lib/set_hosting":
                return self._json(raven_library.set_hosting(body.get("app"), body.get("hosting")))
            if p == "/api/lib/set_mode":
                return self._json(raven_library.set_mode(body.get("app"), body.get("mode")))
            if p == "/api/lib/host":
                return self._json(raven_library.host_app(body.get("app")))
            if p == "/api/lib/unhost":
                return self._json(raven_library.unhost_app(body.get("app")))
            if p == "/api/model/set":
                # Save a remote provider (base_url + key); the key is sealed at rest (C6).
                return self._json(raven_model.save_remote_provider(
                    body.get("name"), body.get("base_url"), body.get("api_key")))
            if p == "/api/model/clear":
                return self._json(raven_model.clear_remote_provider())
            if p == "/api/model/connect":
                # Manual reconnect: probe + verify LM Studio on demand.
                return self._json(raven_model.connect_lmstudio())
            if p == "/api/model/list":
                # U1-A: the connection-manager snapshot (LM Studio + saved remotes + active).
                return self._json(raven_model.status())
            if p == "/api/model/add":
                # Add/update a named remote provider (sealed). id: gemini|openrouter|custom|...
                return self._json(raven_model.add_provider(
                    body.get("id"), body.get("name"), body.get("base_url"),
                    body.get("api_key"), body.get("model")))
            if p == "/api/model/remove":
                return self._json(raven_model.remove_provider(body.get("id")))
            if p == "/api/model/use":
                # Make a provider the explicit active one (id, or "lmstudio").
                return self._json(raven_model.set_active(body.get("id")))
            if p == "/api/model/disconnect":
                return self._json(raven_model.disconnect())
            if p == "/api/model/models":
                # U1-B: live model list for a provider (OpenAI-compatible GET /models).
                return self._json(raven_model.list_models(body))
            if p == "/api/build":
                # U2: talk-to-build. model -> scrub (Layer 1) -> contained preview (the cage).
                return self._json(raven_build.build_and_preview(
                    body.get("request", ""), body.get("history", [])))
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

    # DNS-rebinding guard: a forged non-loopback Host header is refused (403) before any route runs.
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.putrequest("GET", "/api/ping", skip_host=True); c.putheader("Host", "evil.example.com"); c.endheaders()
    assert c.getresponse().status == 403; c.close(); n += 1; print("  [pass] DNS-rebinding guard: non-loopback Host -> 403")
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.putrequest("GET", "/api/ping", skip_host=True); c.putheader("Host", "localhost:%d" % port); c.endheaders()
    assert c.getresponse().status == 200; c.close(); n += 1; print("  [pass] DNS-rebinding guard: loopback Host allowed")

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

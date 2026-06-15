#!/usr/bin/env python3
r"""raven_share.py - RAVEN S1+S2: self-host a gate-passed app over a Tor .onion.

THE SPLIT (load-bearing). RAVEN has two HTTP listeners in ONE process:

  * CONTROL listener (server.py / launcher.py) - 127.0.0.1, loopback-Host-only,
    _guard_management, every management route + the GUI. NEVER faces outward. Unchanged.
  * APP listener (this file) - 127.0.0.1 on its own port, serving ONLY /app/<token>/* and
    /api/app/call, reusing raven_run.serve_app / app_call (the SAME containment + gating;
    a narrower door to the same room, never a new room). The .onion points here. Management
    paths are NOT EVEN ROUTED on this listener -> they 404. Its Host policy admits ONLY the
    active .onion host (+ loopback for local probes); anything else is refused.

Both listeners import the SAME raven_run module in the SAME process, so they share _TOKENS,
the trust store and the GrantStore: a token minted by control-plane launch() is valid here,
and a control-plane grant/revoke is seen here IMMEDIATELY (that is how revoke-over-onion works).

TRANSPORT. A bundled tor.exe (Tor Expert Bundle) runs locally; we talk to its control port via
`stem` and create an EPHEMERAL v3 hidden service ({80: app_port}, await_publication=True). The
ephemeral service is bound to the control-port connection lifecycle -> dropping it (or stopping
tor) makes the .onion vanish. OnionShare pattern; studied, not rebuilt.

HONEST BOUNDARY (also stated in-product): a served app runs its GRANTED capabilities on this
machine, now reachable by anyone with the link. The gate limits blast radius; it does NOT make a
networked app safe to expose. Host trusted / low-capability (Green) apps. Enforcement is
API/origin-layer (Phase-1), not OS isolation (Phase-2 AppContainer). A signed Red app is still Red.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
_LIBS = ROOT / "libs"
if _LIBS.exists():
    sys.path.insert(0, str(_LIBS))

import raven_run
import gate_feed
import raven_keys

# Tor Expert Bundle layout under the repo: tor\tor\tor.exe  +  tor\data\geoip{,6}
TOR_DIR = ROOT / "tor"
TOR_EXE = TOR_DIR / "tor" / "tor.exe"
GEOIP = TOR_DIR / "data" / "geoip"
GEOIP6 = TOR_DIR / "data" / "geoip6"
TOR_DATA = ROOT / ".tor_data"  # runtime DataDirectory (gitignored)

# Bootstrap budgets (seconds). Tor circuit bootstrap is real and unavoidable.
CTRL_CONNECT_TIMEOUT = 60
BOOTSTRAP_TIMEOUT = 150
PUBLISH_TIMEOUT = 90


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _reap_orphaned_tor():
    """Before starting tor, kill any leftover tor.exe and remove the stale data-dir lock.
    A tor orphaned by a force-closed/crashed prior RAVEN session keeps the lock and makes a fresh
    tor exit rc=1 ("another Tor process is running with the same data directory"). This box has no
    other tor, and .tor_data is RAVEN's private dir, so a force-kill + lock-delete here is safe.
    Uses taskkill (wmic is not present on all Windows installs)."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/IM", "tor.exe"],
                           capture_output=True, text=True, timeout=10, **_no_window_kwargs())
        except Exception:
            pass
        time.sleep(0.6)
    try:
        _lk = TOR_DATA / "lock"
        if _lk.exists():
            _lk.unlink()
    except Exception:
        pass


def _no_window_kwargs():
    """Windows: launch a console child (tor.exe) with NO visible console window and detached from
    any parent console, so the GUI never flashes a black box. No-op on non-Windows."""
    kw = {}
    if os.name == "nt":
        CREATE_NO_WINDOW = 0x08000000
        DETACHED_PROCESS = 0x00000008
        kw["creationflags"] = CREATE_NO_WINDOW | DETACHED_PROCESS
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
            kw["startupinfo"] = si
        except Exception:
            pass
    return kw


# ============================================================================
#  APP LISTENER - serves ONLY the contained app surface. No management routes.
# ============================================================================
class _AppOnlyHandler(BaseHTTPRequestHandler):
    """Off-machine-reachable surface. ONLY /app/<token>/* (GET) and /api/app/call (POST/OPTIONS).
    Everything else -> 404 (not routed). Host policy: only the active .onion host or loopback."""

    server_version = "RAVEN-app/1.0"
    timeout = 30  # HARDEN V-DoS: slow-loris / idle-connection timeout on the public onion surface

    def log_message(self, *a):
        pass

    # ---- the Host gate for the PUBLIC surface (admits the onion; refuses all else) ----
    def _host_allowed(self) -> bool:
        raw = (self.headers.get("Host") or "").strip().lower()
        if not raw:
            return False
        if raw.startswith("["):
            host = raw[1:raw.index("]")] if "]" in raw else raw[1:]
        elif raw.count(":") == 1:
            host = raw.rsplit(":", 1)[0]
        else:
            host = raw
        host = host.strip()
        allowed = SHARES.allowed_hosts()  # {set of active .onion hosts} + loopback
        return host in allowed

    def _deny_host(self):
        self._send(403, {"ok": False, "error": "bad_host",
                         "detail": "this RAVEN app surface answers only its published .onion address"})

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

    def _appjson(self, obj, code=200):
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

    def _read_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n <= 0:
                return {}
            if n > 2_000_000:          # HARDEN V1: refuse oversized over the onion -> never read it (memory-DoS guard)
                return {}
            raw = self.rfile.read(n)
            return json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            return {}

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
        ctype = {"css": "text/css", "js": "application/javascript",
                 "json": "application/json"}.get(f.suffix.lstrip("."), "application/octet-stream")
        return self._send(200, data, ctype)

    def do_OPTIONS(self):
        if not self._host_allowed():
            return self._deny_host()
        if urlparse(self.path).path == "/api/app/call":
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return self._send(404, {"error": "not found"})

    def do_GET(self):
        if not self._host_allowed():
            return self._deny_host()
        p = urlparse(self.path).path
        if p.startswith("/app/"):
            return self._serve_app(p)
        # health for the local readiness probe only (loopback Host already gated above)
        if p == "/healthz":
            return self._send(200, {"ok": True, "surface": "app"})
        # EVERYTHING else (incl. every /api/* management route) is NOT routed here.
        return self._send(404, {"error": "not found", "surface": "app-only"})

    def do_POST(self):
        if not self._host_allowed():
            return self._deny_host()
        p = urlparse(self.path).path
        if p == "/api/app/call":
            body = self._read_body()
            return self._appjson(raven_run.app_call(body.get("token"), body.get("op"), body.get("args") or {}))
        # NO other POST route exists on the app surface.
        return self._send(404, {"error": "not found", "surface": "app-only"})


# ============================================================================
#  TOR DAEMON - launch bundled tor.exe (self-managed; Windows-safe), control port.
# ============================================================================
class _TorDaemon:
    def __init__(self):
        self.proc = None
        self.ctrl_port = None
        self.socks_port = None
        self._controller = None

    def available(self) -> dict:
        return {
            "tor_exe": str(TOR_EXE),
            "tor_exe_present": TOR_EXE.is_file(),
            "geoip_present": GEOIP.is_file(),
        }

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, progress=None):
        """Launch tor as a plain subprocess (no stem timeout watchdog -> Windows-safe), connect the
        control port, and wait for bootstrap to 100%. Returns a stem Controller (authenticated)."""
        if not TOR_EXE.is_file():
            raise RuntimeError("bundled tor.exe not found at %s" % TOR_EXE)
        if self.is_running() and self._controller is not None:
            return self._controller

        from stem.control import Controller

        self.ctrl_port = _free_port()
        self.socks_port = _free_port()
        TOR_DATA.mkdir(parents=True, exist_ok=True)
        # Reap any orphaned tor + stale lock first. A tor left alive by a force-closed/crashed prior
        # session holds the data-dir lock, so a fresh tor exits rc=1. Killing the PROCESS (not just
        # deleting the lock file) is what actually fixes it -- the old lock-file-only clear failed
        # whenever the orphan was still running.
        _reap_orphaned_tor()
        torrc = TOR_DATA / "torrc"
        lines = [
            "ControlPort %d" % self.ctrl_port,
            "SocksPort %d" % self.socks_port,
            "CookieAuthentication 1",
            "DataDirectory %s" % TOR_DATA,
            "Log notice file %s" % (TOR_DATA / "tor.log"),
        ]
        if GEOIP.is_file():
            lines.append("GeoIPFile %s" % GEOIP)
        if GEOIP6.is_file():
            lines.append("GeoIPv6File %s" % GEOIP6)
        torrc.write_text("\n".join(lines) + "\n", encoding="utf-8")

        if progress:
            progress("starting Tor")
        self.proc = subprocess.Popen(
            [str(TOR_EXE), "-f", str(torrc)],
            cwd=str(TOR_EXE.parent),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            **_no_window_kwargs()
        )

        # connect control port
        t0 = time.time()
        ctl = None
        while time.time() - t0 < CTRL_CONNECT_TIMEOUT:
            if self.proc.poll() is not None:
                raise RuntimeError("tor exited early (rc=%s); see %s" % (self.proc.returncode, TOR_DATA / "tor.log"))
            try:
                ctl = Controller.from_port(port=self.ctrl_port)
                ctl.authenticate()
                break
            except Exception:
                time.sleep(1.0)
        if ctl is None:
            raise RuntimeError("could not connect to tor control port %d" % self.ctrl_port)

        # wait for bootstrap
        if progress:
            progress("connecting to the Tor network")
        t1 = time.time()
        last = ""
        while time.time() - t1 < BOOTSTRAP_TIMEOUT:
            try:
                ph = ctl.get_info("status/bootstrap-phase")
            except Exception:
                ph = ""
            last = ph
            if "PROGRESS=100" in ph or "TAG=done" in ph:
                break
            time.sleep(2)
        self._controller = ctl
        return ctl

    def controller(self):
        return self._controller

    def stop(self):
        try:
            if self._controller is not None:
                self._controller.close()
        except Exception:
            pass
        self._controller = None
        try:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=8)
                except Exception:
                    self.proc.kill()
        except Exception:
            pass
        self.proc = None
        self.ctrl_port = None
        self.socks_port = None


# ============================================================================
#  SHARE MANAGER - the app listener + tor + the live shares (the control-plane API).
# ============================================================================
class _ShareManager:
    def __init__(self):
        self._lock = threading.RLock()
        self.app_httpd = None
        self.app_port = None
        self.app_thread = None
        self.tor = _TorDaemon()
        # onion_host(lower, no scheme) -> {appid, token, onion, created}
        self.shares = {}

    # ---- the public-surface Host allowlist consulted by _AppOnlyHandler ----
    def allowed_hosts(self):
        with self._lock:
            hosts = set(self.shares.keys())
        hosts.update({"127.0.0.1", "localhost", "::1"})
        return hosts

    def _ensure_app_listener(self):
        if self.app_httpd is not None:
            return self.app_port
        self.app_port = _free_port()
        self.app_httpd = ThreadingHTTPServer(("127.0.0.1", self.app_port), _AppOnlyHandler)
        self.app_thread = threading.Thread(target=self.app_httpd.serve_forever, daemon=True)
        self.app_thread.start()
        return self.app_port

    def _stop_app_listener(self):
        if self.app_httpd is not None:
            try:
                self.app_httpd.shutdown()
                self.app_httpd.server_close()
            except Exception:
                pass
        self.app_httpd = None
        self.app_port = None
        self.app_thread = None

    def tor_info(self):
        return self.tor.available()

    def publish_shared(self, appid, shared_key_id="_shared", progress=None):
        """Host an app under ONE persistent SHARED onion (the casual default): many apps on the same
        .onion, each reachable at its own /app/<token>/. Ensures the shared onion is up exactly once
        (persistent _shared key), then registers THIS app's launch token under it -- WITHOUT minting a
        new onion. Reuses the same app listener + Host policy + token model as publish()."""
        inst = {e["app"]: e for e in raven_run.installed().get("installed", [])}
        if appid not in inst:
            return {"ok": False, "error": "not_installed", "reason": "only an installed app can be shared"}
        lc = raven_run.launch(appid)
        if not lc.get("ok"):
            return {"ok": False, "error": "launch_blocked", "reason": lc.get("reason"), "detail": lc}
        token = lc["token"]
        with self._lock:
            app_port = self._ensure_app_listener()
            try:
                ctl = self.tor.start(progress=progress)
            except Exception as e:
                return {"ok": False, "error": "tor_start_failed", "reason": str(e)}
            # is the shared onion already up? (find an existing share that owns the shared key)
            shared_host = None
            for h, s in self.shares.items():
                if s.get("shared_key") == shared_key_id:
                    shared_host = h; break
            if shared_host is None:
                # bring the shared onion up ONCE with the persistent _shared key
                try:
                    k = raven_keys.ensure_key_via_controller(shared_key_id, ctl)
                    resp = ctl.create_ephemeral_hidden_service({80: app_port},
                                                               key_type=k["type"], key_content=k["blob"],
                                                               await_publication=True)
                except Exception as e:
                    return {"ok": False, "error": "onion_publish_failed", "reason": str(e)}
                shared_host = (resp.service_id + ".onion").lower()
                self.shares[shared_host] = {"app": "(shared)", "token": None, "onion": resp.service_id + ".onion",
                                            "service_id": resp.service_id, "created": int(time.time()),
                                            "shared_key": shared_key_id, "apps": {}}
            # register this app's token under the shared onion
            entry = self.shares[shared_host]
            entry.setdefault("apps", {})[appid] = {"token": token, "created": int(time.time())}
        onion = shared_host
        app_path = lc["url"]  # /app/<token>/index.html
        gate_feed.emit("share", appid, "publish (shared)", "ALLOWED", "hosted on shared onion %s" % onion)
        return {"ok": True, "app": appid, "onion": onion, "url": app_path,
                "full_url": "http://" + onion + app_path, "app_port": app_port, "token": token,
                "shared": True, "note": "Hosted on the shared persistent onion at its own /app/<token>/."}

    def unpublish_shared_app(self, appid, shared_key_id="_shared"):
        """Drop ONE app from the shared onion (close its token). The shared onion itself stays up while
        any app remains on it; when the last app leaves, the shared onion is removed too."""
        with self._lock:
            for h, s in list(self.shares.items()):
                if s.get("shared_key") == shared_key_id and appid in s.get("apps", {}):
                    tok = s["apps"][appid].get("token")
                    try: raven_run.close_token(tok)
                    except Exception: pass
                    s["apps"].pop(appid, None)
                    if not s["apps"]:
                        # last app gone -> remove the shared onion service
                        ctl = self.tor.controller()
                        if ctl is not None:
                            try: ctl.remove_ephemeral_hidden_service(s["service_id"])
                            except Exception: pass
                        self.shares.pop(h, None)
                        if not self.shares:
                            self.tor.stop(); self._stop_app_listener()
                    return {"ok": True, "app": appid, "shared_onion_dropped": h not in self.shares}
        return {"ok": False, "error": "not_hosted_shared"}

    def publish(self, appid, progress=None, persistent=True, key_id=None):
        """Gate-check -> (server-backed: start its OWN server | static: app listener) -> tor up ->
        ephemeral onion -> {onion, url, ...}. Only an INSTALLED, gate-passed app may publish. A
        SERVER-BACKED ravelet (declares 'process' AND the user granted it) is served by its OWN server
        over the onion (its gate runs server-side); otherwise the static /app/<token>/ surface is used."""
        # 1) gate-check: installed.
        inst = {e["app"]: e for e in raven_run.installed().get("installed", [])}
        if appid not in inst:
            gate_feed.emit("share", appid, "publish", "REFUSED", "app is not installed / not gate-passed")
            return {"ok": False, "error": "not_installed", "reason": "only an installed, gate-passed app can be shared"}

        # 1b) IDEMPOTENT SINGLE-AUTHORITY (collision fix): one app -> at most ONE dedicated onion. If it
        # is ALREADY up, return the existing onion. We never call create_ephemeral_hidden_service twice
        # for the same persistent key -- that re-add is exactly the "Onion address collision" bug. This
        # makes the collision structurally impossible no matter who calls publish (Share UI, Library, or
        # auto-restore): there is one onion per app, and re-publish is a no-op that returns it.
        with self._lock:
            for _host, _sh in self.shares.items():
                if _sh.get("app") == appid and not _sh.get("apps"):   # its OWN dedicated onion (not the shared one)
                    if _sh.get("served"):
                        return {"ok": True, "app": appid, "onion": _sh["onion"], "url": "/",
                                "full_url": "http://" + _sh["onion"] + "/", "served": True,
                                "served_port": _sh.get("served_port"), "reused": True,
                                "note": "Already hosted on its own onion (reused; no re-publish)."}
                    _ap = "/app/%s/index.html" % _sh.get("token")
                    return {"ok": True, "app": appid, "onion": _sh["onion"], "url": _ap,
                            "full_url": "http://" + _sh["onion"] + _ap, "token": _sh.get("token"),
                            "reused": True, "note": "Already hosted (reused; no re-publish)."}

        # 2) SERVER-BACKED? (declares 'process' AND granted) -> serve its own grant-gated backend.
        served = self._served_backend_for(appid)
        if served is not None and not served.get("ok"):
            gate_feed.emit("share", appid, "publish", "REFUSED", served.get("reason") or "server-backed app not authorized")
            return served
        token = None
        lc = None
        if served is None:
            lc = raven_run.launch(appid)
            if not lc.get("ok"):
                gate_feed.emit("share", appid, "publish", "REFUSED", lc.get("reason") or "app could not be launched for sharing")
                return {"ok": False, "error": "launch_blocked", "reason": lc.get("reason"), "detail": lc}
            token = lc["token"]

        with self._lock:
            if progress:
                progress("preparing the app surface")
            # the onion forwards to the served ravelet's OWN port (server-backed) or the shared static listener
            target_port = served["served_port"] if served is not None else self._ensure_app_listener()

            # 3) tor up (idempotent) + bootstrap
            try:
                ctl = self.tor.start(progress=progress)
            except Exception as e:
                gate_feed.emit("share", appid, "publish", "REFUSED", "tor failed to start: %s" % e)
                return {"ok": False, "error": "tor_start_failed", "reason": str(e)}

            # 4) ephemeral onion -> target port
            if progress:
                progress("publishing your app to a .onion address")
            try:
                if persistent:
                    kid = key_id or appid
                    k = raven_keys.ensure_key_via_controller(kid, ctl)
                    resp = ctl.create_ephemeral_hidden_service({80: target_port},
                                                               key_type=k["type"], key_content=k["blob"],
                                                               await_publication=True)
                else:
                    resp = ctl.create_ephemeral_hidden_service({80: target_port}, await_publication=True)
            except Exception as e:
                gate_feed.emit("share", appid, "publish", "REFUSED", "onion publish failed: %s" % e)
                return {"ok": False, "error": "onion_publish_failed", "reason": str(e)}
            onion = resp.service_id + ".onion"
            host = onion.lower()
            if served is not None:
                self.shares[host] = {"app": appid, "token": None, "served": True, "served_port": target_port,
                                     "onion": onion, "service_id": resp.service_id, "created": int(time.time())}
            else:
                self.shares[host] = {"app": appid, "token": token, "onion": onion,
                                     "service_id": resp.service_id, "created": int(time.time())}

        if served is not None:
            full = "http://" + onion + "/"
            gate_feed.emit("share", appid, "publish", "ALLOWED",
                           "published live over Tor at %s (server-backed; its own gate runs server-side)" % onion)
            return {"ok": True, "app": appid, "onion": onion, "url": "/", "full_url": full,
                    "served": True, "served_port": target_port,
                    "note": "Server-backed ravelet served directly over the onion; its own gate runs "
                            "server-side. Up only while RAVEN runs."}
        app_path = lc["url"]  # /app/<token>/index.html
        full = "http://" + onion + app_path
        gate_feed.emit("share", appid, "publish", "ALLOWED",
                       "published live over Tor at %s (app surface only)" % onion)
        return {"ok": True, "app": appid, "onion": onion, "url": app_path, "full_url": full,
                "app_port": target_port, "token": token,
                "note": "Reachable by anyone with this .onion via a Tor browser. App surface only; "
                        "the control plane is not exposed. Up only while RAVEN runs."}

    def _served_backend_for(self, appid):
        """If `appid` is a SERVER-BACKED ravelet (declares the 'process' capability), return its
        grant-gated backend start: {ok:True, served_port} when the user GRANTED 'process';
        {ok:False, error:'process_not_granted'} when declared-but-not-granted (off until granted).
        Returns None for ordinary (static) ravelets -> the existing static share path is used."""
        try:
            import ravelet_tabs
            app_dir = raven_run.APPS_DIR / appid
            kind, declared, has_entry = ravelet_tabs.classify(appid, app_dir)
            if not declared:
                return None  # not server-backed -> static path (unchanged)
            if not ravelet_tabs._is_granted(appid, ravelet_tabs.SERVER_CAP):
                return {"ok": False, "error": "process_not_granted",
                        "reason": "This ravelet runs its own server (the 'process' capability). Grant 'process' before sharing."}
            ob = ravelet_tabs.open_backend(appid)
            if not ob.get("ok"):
                return {"ok": False, "error": "served_start_failed", "reason": ob.get("error"), "detail": ob}
            return {"ok": True, "served_port": ob["port"], "backend": ob}
        except Exception:
            return None  # any failure in the server-backed path -> fall back to the safe static share

    def stop(self, onion):
        host = (onion or "").lower().strip()
        if host.startswith("http://"):
            host = host[len("http://"):]
        if "/" in host:
            host = host.split("/", 1)[0]
        with self._lock:
            share = self.shares.get(host)
            if not share:
                return {"ok": False, "error": "not_sharing", "reason": "no active share for %r" % onion}
            sid = share["service_id"]
            ctl = self.tor.controller()
            removed = False
            if ctl is not None:
                try:
                    removed = ctl.remove_ephemeral_hidden_service(sid)
                except Exception:
                    removed = False
            # close the per-app token (static) OR the served backend (server-backed) after stop
            if share.get("served"):
                try:
                    import ravelet_tabs; ravelet_tabs.close_backend(share["app"])
                except Exception:
                    pass
            else:
                try:
                    raven_run.close_token(share["token"])
                except Exception:
                    pass
            self.shares.pop(host, None)
            gate_feed.emit("share", share["app"], "stop sharing", "ALLOWED", "onion %s dropped; no longer reachable" % share["onion"])
            # if nothing left, tear down tor + the app listener (idle = no daemon running)
            if not self.shares:
                self.tor.stop()
                self._stop_app_listener()
        return {"ok": True, "stopped": onion, "removed": removed, "idle": not self.shares}

    def stop_all(self):
        with self._lock:
            onions = [s["onion"] for s in self.shares.values()]
        for o in onions:
            self.stop(o)
        return {"ok": True, "stopped": onions}

    def status(self):
        with self._lock:
            live = []
            for s in self.shares.values():
                if s.get("apps"):  # shared onion hosting multiple apps
                    for aid, ae in s["apps"].items():
                        live.append({"app": aid, "onion": s["onion"], "shared": True,
                                     "url": "http://%s/app/%s/index.html" % (s["onion"], ae["token"]),
                                     "created": ae["created"]})
                elif s.get("served"):  # server-backed: onion fronts the ravelet's own server
                    live.append({"app": s["app"], "onion": s["onion"], "shared": False, "served": True,
                                 "url": "http://%s/" % s["onion"], "created": s["created"]})
                elif s.get("token"):  # dedicated single-app onion (static)
                    live.append({"app": s["app"], "onion": s["onion"], "shared": False,
                                 "url": "http://%s/app/%s/index.html" % (s["onion"], s["token"]),
                                 "created": s["created"]})
            tor_up = self.tor.is_running()
            app_up = self.app_httpd is not None
        return {"ok": True, "shares": live, "count": len(live), "tor_running": tor_up,
                "app_listener": app_up, "tor": self.tor_info()}


# the single process-wide manager (imported by server.py's control-plane routes)
SHARES = _ShareManager()


# ---- QR rendering (vendored pure-python qrcode -> inline SVG, no image libs) ----
def qr_svg(data: str) -> str:
    try:
        import qrcode
        import qrcode.image.svg as svg
        img = qrcode.make(data, image_factory=svg.SvgPathImage, box_size=10, border=2)
        import io
        buf = io.BytesIO()
        img.save(buf)
        return buf.getvalue().decode("utf-8")
    except Exception as e:
        return "<svg xmlns='http://www.w3.org/2000/svg' width='200' height='40'><text x='4' y='24'>QR error: %s</text></svg>" % e


def _selftest() -> int:
    """Offline-safe checks that do NOT require tor or the network: the app listener serves the app
    surface, refuses management routes (404, not routed) and bad Host (403), and QR renders. The
    live-onion legs are proven by share_selftest.py / host runs (they need the Tor network)."""
    import urllib.request
    res = []

    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    # tor binary present + geoip (bundle integrity)
    av = SHARES.tor_info()
    chk("bundled tor.exe present", av["tor_exe_present"])
    chk("bundled geoip present", av["geoip_present"])

    # bring up ONLY the app listener (no tor) and probe it over loopback
    port = SHARES._ensure_app_listener()
    base = "http://127.0.0.1:%d" % port

    def req(path, host=None, method="GET", body=None):
        h = {"Host": host} if host else {}
        r = urllib.request.Request(base + path, headers=h, method=method,
                                   data=(json.dumps(body).encode() if body is not None else None))
        if body is not None:
            r.add_header("Content-Type", "application/json")
        try:
            resp = urllib.request.urlopen(r, timeout=10)
            return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    # loopback Host is allowed; health responds
    st, b = req("/healthz", host="127.0.0.1:%d" % port)
    chk("app listener responds on loopback /healthz", st == 200 and '"app"' in b)

    # MANAGEMENT ROUTES ARE NOT ROUTED ON THE APP SURFACE -> 404 (the security split)
    for mpath in ["/api/cap/grant", "/api/run/install", "/api/sign/identity", "/api/mcp/call",
                  "/api/ui_state", "/api/version", "/api/gate/feed", "/"]:
        st, b = req(mpath, host="127.0.0.1:%d" % port)
        chk("MGMT route %s is NOT routed on app surface (404)" % mpath, st == 404)

    # a management POST that would mutate is likewise dead here (side-effect can't happen)
    st, b = req("/api/cap/grant", host="127.0.0.1:%d" % port, method="POST",
                body={"capability": "fs_write", "granted": True})
    chk("MGMT POST /api/cap/grant dead on app surface (404, no side effect)", st == 404)

    # bad/foreign Host is refused even for the app path
    st, b = req("/app/sometoken/index.html", host="evil.example.com")
    chk("foreign Host refused on app surface (403)", st == 403)

    # an unknown but well-formed onion host is refused until it is an ACTIVE share
    st, b = req("/app/sometoken/index.html", host="abcd1234.onion")
    chk("inactive .onion Host refused (403) until published", st == 403)

    # QR renders to SVG
    svg = qr_svg("http://example.onion/app/x/index.html")
    chk("QR renders to inline SVG", svg.startswith("<") and "svg" in svg.lower())

    SHARES._stop_app_listener()
    print("\n%d checks passed, 0 failed" % len(res))
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("raven_share.py - import this module; run with --selftest for the offline checks.")

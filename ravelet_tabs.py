#!/usr/bin/env python3
r"""ravelet_tabs.py - RAVEN-TABS-01: per-ravelet PORT + BACKEND lifecycle (the bookkeeping under
one-ravelet-per-tab). Chromium already gives us tabs, per-origin isolation (origin INCLUDES the
port), shared network/GPU/storage/cookies, crash isolation, and hidden-tab throttling for free.
The ONLY thing we own:
  on open  -> allocate a FREE PORT, start that ravelet's BACKEND there, map appid -> {port, backend}
  on close -> stop the backend, release the port (NO orphans)

Backend kinds:
  - static        : a file server rooted at the installed app dir (apps/<appid>/). The default.
  - server-backed : the ravelet runs its OWN server (e.g. Ava Chat's gate loop), started as a
                    subprocess on the assigned port. Allowed ONLY when the ravelet DECLARES the
                    local-server capability -> running a local server is itself a CAPABILITY.

Origin rule does the security: different ravelets -> different ports -> isolated; same ravelet ->
same port -> shared state. The port boundary IS the containment boundary. Verify/seal/install are
unchanged (reused from raven_run); this module only changes WHERE a ravelet is served (own port).
Stdlib only. No change to rendering, sandboxing, or the browser-process model.
"""
from __future__ import annotations
import functools, http.server, socket, subprocess, sys, threading, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APPS_DIR = ROOT / "apps"

SERVER_CAP = "process"          # recognized manifest capability that authorizes a ravelet to run its own server (running a server = a spawned process)
SERVER_ENTRY = "served_app.py"  # the ravelet's own server entry (if server-backed)


def free_port() -> int:
    """A free loopback TCP port (ephemeral). Same idea as launcher._free_port; each call is distinct."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class _QuietStatic(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class _Backend:
    def __init__(self, appid, port, kind):
        self.appid = appid
        self.port = port
        self.kind = kind
        self.httpd = None
        self.proc = None

    def stop(self):
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
            except Exception:
                pass
            try:
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
        if self.proc is not None:
            try:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except Exception:
                    self.proc.kill()
            except Exception:
                pass
            self.proc = None


_REG = {}                 # appid -> _Backend  (the ravelet-id -> port -> backend map)
_LOCK = threading.Lock()


def _capabilities(appid):
    """Declared capabilities of the INSTALLED app (from raven_run trust). {} if unknown.
    Kept as a function so a test can monkeypatch it without touching the registry."""
    try:
        import raven_run
        e = raven_run._trust().get(appid) or {}
        return e.get("capabilities", {}) or {}
    except Exception:
        return {}


def _is_granted(appid, cap):
    """Is `cap` GRANTED (the user's allow) for this installed app? Reads the SAME grant store the
    management UI writes via /api/run/grant. A DECLARED capability is only a *request*; the GRANT is
    the *authorization*. Kept as a function so a test can monkeypatch it. Fail-closed (False on error)."""
    try:
        import raven_run, capabilities
        return bool(capabilities.GrantStore(raven_run.GRANTS_PATH).is_granted(appid, cap))
    except Exception:
        return False


def classify(appid, app_dir):
    """Decide how to serve this ravelet. Returns (kind, declared, has_entry).
    server-backed REQUIRES the declared local-server capability AND a server entry; otherwise the
    ravelet is served static (its own server is NOT run -> capability gate)."""
    caps = _capabilities(appid)
    declared = bool(caps.get(SERVER_CAP))
    has_entry = (Path(app_dir) / SERVER_ENTRY).is_file()
    kind = "server-backed" if (declared and has_entry) else "static"
    return kind, declared, has_entry


def _wait_reachable(port, timeout=8.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=1) as r:
                r.read(1)
                return True
        except Exception:
            time.sleep(0.15)
    return False


def open_backend(appid, app_dir=None):
    """Allocate a free port + start the ravelet's backend there. The tab is then pointed at the
    returned url (Chromium opens the tab; that's the launcher's job). Same ravelet already open ->
    SAME port (same origin -> shared state). Returns an install-shaped dict."""
    appid = str(appid or "").strip()
    if not appid:
        return {"ok": False, "error": "no_app", "appid": ""}
    app_dir = Path(app_dir) if app_dir else (APPS_DIR / appid)
    if not app_dir.is_dir():
        return {"ok": False, "error": "not_installed", "appid": appid}
    with _LOCK:
        if appid in _REG:                      # same ravelet -> reuse its port (same origin)
            b = _REG[appid]
            return {"ok": True, "appid": appid, "port": b.port, "url": "http://127.0.0.1:%d/" % b.port,
                    "kind": b.kind, "reused": True}
        kind, declared, has_entry = classify(appid, app_dir)
        granted = _is_granted(appid, SERVER_CAP)
        # GRANT GATE: running the ravelet's OWN server requires the process capability to be DECLARED
        # *and* GRANTED (the user's allow). Declared-but-not-granted -> served STATIC (its own server
        # is NOT run), so revoking 'process' actually stops the server from starting -> off until granted.
        run_server = (kind == "server-backed") and granted
        actual_kind = "server-backed" if run_server else "static"
        port = free_port()
        try:
            b = _Backend(appid, port, actual_kind)
            if run_server:
                b.proc = subprocess.Popen([sys.executable, SERVER_ENTRY, "--port", str(port)],
                                          cwd=str(app_dir),
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                b.httpd = http.server.ThreadingHTTPServer(
                    ("127.0.0.1", port), functools.partial(_QuietStatic, directory=str(app_dir)))
                threading.Thread(target=b.httpd.serve_forever, daemon=True).start()
            _REG[appid] = b
        except Exception as e:
            return {"ok": False, "error": "backend_start_failed: %s" % (str(e)[:120]), "appid": appid}
    return {"ok": True, "appid": appid, "port": port, "url": "http://127.0.0.1:%d/" % port,
            "kind": actual_kind, "server_authorized": (declared and granted),
            "declared": declared, "granted": granted, "has_server_entry": has_entry, "reused": False}


def close_backend(appid):
    """Stop a ravelet's backend + release its port (called on tab close). No orphan servers/procs."""
    appid = str(appid or "").strip()
    if not appid:
        return {"ok": True, "appid": "", "was_open": False}
    with _LOCK:
        b = _REG.pop(appid, None)
    if not b:
        return {"ok": True, "appid": appid, "was_open": False}
    port = b.port
    b.stop()
    return {"ok": True, "appid": appid, "was_open": True, "released_port": port}


def status():
    with _LOCK:
        return {"ok": True, "open": [{"appid": a, "port": b.port, "kind": b.kind} for a, b in _REG.items()]}


def shutdown_all():
    with _LOCK:
        items = list(_REG.items())
        _REG.clear()
    for _a, b in items:
        b.stop()
    return {"ok": True, "closed": len(items)}


# =============================== SELF-TEST (Section 6: ports/lifecycle/server-backed/capability) ===
def _selftest() -> int:
    import tempfile, shutil, json, os
    passed = 0

    def chk(c, l):
        nonlocal passed
        if not c:
            raise AssertionError("TABS CHECK FAILED: " + l)
        passed += 1
        print("  [pass] " + l)

    tmp = Path(tempfile.mkdtemp(prefix="rav_tabs_"))
    global APPS_DIR, _capabilities, _is_granted
    saved_apps = APPS_DIR
    saved_caps = _capabilities
    saved_grant = _is_granted
    APPS_DIR = tmp

    # two STATIC example ravelets
    for aid, body in (("demo.static.a", "AAA-static-app"), ("demo.static.b", "BBB-static-app")):
        (tmp / aid).mkdir(parents=True)
        (tmp / aid / "index.html").write_text("<!doctype html><h1>%s</h1>" % body, encoding="utf-8")
    # a SERVER-BACKED ravelet: ships served_app.py that serves a marker on its --port
    sb = tmp / "demo.server.c"
    sb.mkdir()
    (sb / "served_app.py").write_text(
        "import sys,argparse\n"
        "from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n"
        "ap=argparse.ArgumentParser(); ap.add_argument('--port',type=int,default=0); a=ap.parse_args()\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def log_message(self,*x): pass\n"
        "    def do_GET(self):\n"
        "        b=b'CCC-server-backed-OK'; self.send_response(200); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)\n"
        "ThreadingHTTPServer(('127.0.0.1',a.port),H).serve_forever()\n", encoding="utf-8")

    caps_map = {"demo.static.a": {}, "demo.static.b": {},
                "demo.server.c": {"process": True}}
    grant_map = {"demo.server.c": True}   # process DECLARED *and* GRANTED for c
    _capabilities = lambda appid: caps_map.get(appid, {})
    _is_granted = lambda appid, cap: bool(grant_map.get(appid))

    try:
        # T1+T3 different ravelets -> distinct ports, isolated origins
        ra = open_backend("demo.static.a"); rb = open_backend("demo.static.b")
        chk(ra["ok"] and rb["ok"] and ra["port"] != rb["port"],
            "two different ravelets -> two DISTINCT ports (different origins, isolated)")
        chk(_wait_reachable(ra["port"]) and "AAA-static-app" in urllib.request.urlopen(ra["url"], timeout=2).read().decode(),
            "static ravelet A serves its OWN content on its OWN port")
        chk("BBB-static-app" in urllib.request.urlopen(rb["url"], timeout=2).read().decode(),
            "static ravelet B serves its OWN content (walled off from A by port/origin)")

        # T4 same ravelet opened again -> SAME port (same origin -> shared state)
        ra2 = open_backend("demo.static.a")
        chk(ra2["reused"] and ra2["port"] == ra["port"],
            "same ravelet opened twice -> SAME port/origin (tabs share state)")

        # T5 server-backed: declared capability -> runs its OWN server on its port
        rc = open_backend("demo.server.c")
        chk(rc["ok"] and rc["kind"] == "server-backed" and rc["server_authorized"],
            "server-backed ravelet (capability declared) -> runs its OWN server")
        chk(_wait_reachable(rc["port"]) and "CCC-server-backed-OK" in urllib.request.urlopen(rc["url"], timeout=3).read().decode(),
            "server-backed ravelet responds from its own server on its own port")

        # capability GATE: same server entry but NO declared cap -> NOT run as a server (downgraded static)
        caps_map["demo.server.c.nocap"] = {}
        (tmp / "demo.server.c.nocap").mkdir()
        (tmp / "demo.server.c.nocap" / "served_app.py").write_text("print('should not run')\n", encoding="utf-8")
        (tmp / "demo.server.c.nocap" / "index.html").write_text("<h1>nocap</h1>", encoding="utf-8")
        rn = open_backend("demo.server.c.nocap")
        chk(rn["ok"] and rn["kind"] == "static" and rn["server_authorized"] is False and rn["has_server_entry"] is True,
            "capability GATE: ships a server but did NOT declare process -> server NOT run (served static)")

        # GRANT GATE: process DECLARED but NOT granted -> server NOT run (served static). This is the
        # fix that makes the user's grant actually gate the server (revoke -> next start is static).
        caps_map["demo.server.e"] = {"process": True}
        grant_map["demo.server.e"] = False   # declared, but the user has NOT granted it
        (tmp / "demo.server.e").mkdir()
        (tmp / "demo.server.e" / "served_app.py").write_text("print('must not run -- not granted')\n", encoding="utf-8")
        (tmp / "demo.server.e" / "index.html").write_text("<h1>e-static</h1>", encoding="utf-8")
        re_ = open_backend("demo.server.e")
        chk(re_["ok"] and re_["kind"] == "static" and re_["server_authorized"] is False
            and re_["declared"] is True and re_["granted"] is False,
            "GRANT GATE: process DECLARED but NOT granted -> own server NOT run (served static)")
        chk("e-static" in urllib.request.urlopen(re_["url"], timeout=2).read().decode(),
            "declared-but-not-granted ravelet falls back to its static index (no own server runs)")

        # T6 close releases the port (rebindable) + kills the subprocess (no orphan)
        proc = _REG["demo.server.c"].proc
        cc = close_backend("demo.server.c")
        chk(cc["was_open"] and cc["released_port"] == rc["port"], "close_backend reports the released port")
        time.sleep(0.5)
        chk(proc.poll() is not None, "server-backed subprocess TERMINATED on close (no orphan process)")
        rebound = False
        for _ in range(40):
            s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", rc["port"])); rebound = True; s.close(); break
            except OSError:
                s.close(); time.sleep(0.1)
        chk(rebound, "released port free again (rebindable, SO_REUSEADDR) -> no port leak")

        # reopen after close -> gets a (fresh) port again
        rc2 = open_backend("demo.server.c")
        chk(rc2["ok"] and not rc2.get("reused"), "reopen after close -> backend starts again")

        # not-installed id -> clean error, no crash
        chk(open_backend("nope.not.here")["ok"] is False, "unknown ravelet -> clean not_installed error")

        # teardown
        sd = shutdown_all()
        chk(sd["closed"] >= 1, "shutdown_all stops all remaining backends")
        return passed
    finally:
        APPS_DIR = saved_apps
        _capabilities = saved_caps
        _is_granted = saved_grant
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    print("ravelet_tabs.py self-test (RAVEN-TABS-01: ports / backends / lifecycle / capability)")
    n = _selftest()
    print("\n%d checks passed, 0 failed" % n)

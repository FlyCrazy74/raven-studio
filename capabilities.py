#!/usr/bin/env python3
r"""capabilities.py - RAVEN inbound capability runtime.

RAVEN's promise: nothing gets authority automatically. An app ships a machine-
readable CAPABILITY MANIFEST declaring each resource it wants to touch plus a
plain-language JUSTIFICATION. At runtime the app may only touch those resources
through RAVEN's sanctioned, capability-gated APIs below. Every call re-checks the
grant; if the capability was not declared-and-granted, the API returns a clean,
documented {"ok": false, "error": "capability_not_granted", ...} result the app
can handle -- never a crash, never a silent bypass.

HONEST SCOPE: enforced at RAVEN's API layer. Real containment for a cooperative
app that uses these APIs; NOT an OS sandbox -- it does not stop code that bypasses
RAVEN's APIs to call the OS directly. OS-enforced isolation is a later phase.

Capability types (anything not listed in the manifest is denied):
  network     (optional allowed_hosts: [host,...])  -- outbound HTTP(S) GET
  fs_read     (paths: [relpath,...])                -- read files under the app dir
  fs_write    (paths: [relpath,...])                -- write files under the app dir
  camera                                            -- STUBBED in phase 1 (gated)
  microphone                                        -- STUBBED in phase 1 (gated)
  process     (spawn/shell)                         -- STUBBED in phase 1 (gated)

Stdlib only. Run:  python capabilities.py --selftest
"""
from __future__ import annotations
import json, os, sys, urllib.request, urllib.error
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sealed_store
import egress_policy
import gate_feed
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
NET_AUDIT_PATH = ROOT / "net_audit.json"
DEFAULT_MAX_BODY = 1048576        # 1 MB default POST body cap (manifest may lower, never raise)
RESPONSE_CAP = 1048576
NET_AUDIT_MAX = 500

KNOWN_CAPS = ("network", "fs_read", "fs_write", "camera", "microphone", "process")
CORE_IMPLEMENTED = ("network", "fs_read", "fs_write")
STUBBED_CAPS = ("camera", "microphone", "process")
PATH_CAPS = ("fs_read", "fs_write")


def _ok(cap, **kw):
    d = {"ok": True, "capability": cap}; d.update(kw); return d

def _denied(cap, reason, detail=""):
    # reason: capability_not_granted | capability_scope_denied
    #       | capability_not_implemented | capability_error | body_too_large
    return {"ok": False, "error": reason, "capability": cap, "detail": detail}


def _net_audit(app_id, host, path, nbytes, decision, reason):
    """C8: append an outbound-POST audit line -- NO body content (timestamp/app/host/path/bytes/
    decision/reason only). Capped JSON list, same pattern as the MCP audit."""
    try:
        import json as _j, time as _t
        log = []
        if NET_AUDIT_PATH.exists():
            try:
                log = _j.loads(NET_AUDIT_PATH.read_text(encoding="utf-8"))
                if not isinstance(log, list):
                    log = []
            except Exception:
                log = []
        log.append({"ts": int(_t.time()), "app": app_id, "host": host or "", "path": path or "",
                    "bytes": int(nbytes), "decision": decision, "reason": reason})
        NET_AUDIT_PATH.write_text(_j.dumps(log[-NET_AUDIT_MAX:]), encoding="utf-8")
        gate_feed.emit("net", app_id, "POST %s%s (%d bytes)" % (host or "?", path or "/", int(nbytes)),
                       "ALLOWED" if decision == "allow" else "REFUSED", reason)
    except Exception:
        pass


def net_audit_count(app_id, decision="allow"):
    try:
        import json as _j
        log = _j.loads(NET_AUDIT_PATH.read_text(encoding="utf-8"))
        return sum(1 for e in log if e.get("app") == app_id and (decision is None or e.get("decision") == decision))
    except Exception:
        return 0


# ===================== MANIFEST SCHEMA + VALIDATION =====================
def validate_manifest(manifest) -> dict:
    """{"ok":bool,"errors":[...],"capabilities":[declared types]}.
    Manifest = {"app":<id>, "name":<str?>, "capabilities":{<type>:{justification,...}}}.
    Each declared capability MUST carry a non-empty justification string."""
    errors = []
    if not isinstance(manifest, dict):
        return {"ok": False, "errors": ["manifest must be a JSON object"], "capabilities": []}
    if not isinstance(manifest.get("app"), str) or not manifest.get("app", "").strip():
        errors.append("missing/empty 'app' id (string)")
    caps = manifest.get("capabilities", {})
    if not isinstance(caps, dict):
        errors.append("'capabilities' must be an object"); caps = {}
    declared = []
    for ctype, spec in caps.items():
        if ctype not in KNOWN_CAPS:
            errors.append("unknown capability type: %r" % ctype); continue
        if not isinstance(spec, dict):
            errors.append("capability %r must be an object" % ctype); continue
        just = spec.get("justification")
        if not isinstance(just, str) or not just.strip():
            errors.append("capability %r requires a non-empty 'justification'" % ctype); continue
        if ctype == "network" and spec.get("allowed_hosts") is not None \
                and not isinstance(spec.get("allowed_hosts"), list):
            errors.append("network 'allowed_hosts' must be a list"); continue
        if ctype == "network":
            methods = spec.get("methods")
            if methods is not None:
                if not isinstance(methods, list) or any(m not in ("GET", "POST") for m in methods):
                    errors.append("network 'methods' must be a list of GET/POST"); continue
                if "POST" in methods:
                    hosts = spec.get("allowed_hosts")
                    if not hosts or not isinstance(hosts, list) or any((str(h).strip() in ("", "*") or "*" in str(h)) for h in hosts):
                        errors.append("network POST requires explicit allowed_hosts (no empty/wildcard)"); continue
            mbb = spec.get("max_body_bytes")
            if mbb is not None and (not isinstance(mbb, int) or mbb <= 0):
                errors.append("network 'max_body_bytes' must be a positive integer"); continue
        if ctype in PATH_CAPS and not isinstance(spec.get("paths", []), list):
            errors.append("capability %r 'paths' must be a list" % ctype); continue
        declared.append(ctype)
    paid = manifest.get("paid")
    if paid is not None:
        if not isinstance(paid, dict):
            errors.append("'paid' must be an object")
        else:
            if not isinstance(paid.get("amount_minor"), int) or paid.get("amount_minor") < 0:
                errors.append("paid.amount_minor must be a non-negative integer (minor units)")
            if not isinstance(paid.get("currency"), str) or len(paid.get("currency", "")) != 3:
                errors.append("paid.currency must be a 3-letter ISO code")
            if paid.get("pay_links") is not None and not isinstance(paid.get("pay_links"), list):
                errors.append("paid.pay_links must be a list")
    return {"ok": not errors, "errors": errors, "capabilities": declared}


# ============================ GRANT STORE ============================
class GrantStore:
    """Per-app record of granted capabilities (JSON file). Read by the gated APIs;
    written by RAVEN's grant UI (Contract 4). Here we expose a simple setter so the
    runtime is testable. Empty/missing => everything denied."""
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self._data = {}
        self._locked = False  # set if a sealed store won't open -> deny ALL, don't clobber it
        if self.path and self.path.exists():
            try:
                raw = sealed_store.read_store_text(self.path)
                self._data = (json.loads(raw) if raw else {}) or {}
            except sealed_store.SealError as e:
                print("[GrantStore] %s will not open (%s) -- FAILING CLOSED (all denied)" % (self.path.name, e), file=sys.stderr)
                self._data = {}; self._locked = True
            except Exception:
                self._data = {}

    def _save(self):
        if self.path and not self._locked:
            try:
                sealed_store.write_store_text(self.path, json.dumps(self._data, indent=2))
            except Exception:
                pass

    def get_grants(self, app):
        return {k: bool(v) for k, v in (self._data.get(app) or {}).items()}

    def is_granted(self, app, cap):
        return bool((self._data.get(app) or {}).get(cap))

    def set_grant(self, app, cap, granted):
        self._data.setdefault(app, {})[cap] = bool(granted); self._save()
        return self.is_granted(app, cap)

    def set_grants(self, app, mapping):
        self._data.setdefault(app, {})
        for k, v in (mapping or {}).items():
            self._data[app][k] = bool(v)
        self._save(); return self.get_grants(app)

    def clear_app(self, app):
        """Remove ALL grants for an app (used on uninstall -- the grants must be GONE,
        not merely set False)."""
        if app in self._data:
            del self._data[app]; self._save()
        return True


# ===================== CAPABILITY-GATED APIs =====================
class AppCapabilities:
    """The ONLY sanctioned surface an app uses to touch gated resources. Binds an
    app id + its manifest + an app sandbox root + the grant store. Every method
    re-checks 'declared in manifest AND granted in store' on each call and returns
    the documented result contract -- never raising into the app."""
    def __init__(self, app_id, manifest, app_root, store):
        self.app_id = app_id
        self.manifest = manifest or {}
        self.caps = (self.manifest.get("capabilities") or {})
        self.app_root = Path(app_root).resolve()
        self.store = store
        self.allow_loopback = (os.environ.get("RAVEN_NET_ALLOW_LOOPBACK") == "1")  # C8 test-mode loopback exemption (off by default)

    def _active(self, cap):
        if cap not in self.caps:
            return False, _denied(cap, "capability_not_granted", "not declared in manifest")
        if not self.store.is_granted(self.app_id, cap):
            return False, _denied(cap, "capability_not_granted", "not granted by user")
        return True, None

    def _resolve_in_root(self, relpath):
        p = (self.app_root / relpath).resolve()
        try:
            p.relative_to(self.app_root)
        except ValueError:
            return None
        return p

    def _path_allowed(self, cap, p):
        for a in (self.caps.get(cap, {}).get("paths", []) or []):
            base = self._resolve_in_root(a)
            if base is None:
                continue
            if p == base:
                return True
            try:
                p.relative_to(base); return True
            except ValueError:
                continue
        return False

    # ---- network (GET) ----
    def net_fetch(self, url, timeout=10):
        active, err = self._active("network")
        if not active:
            return err
        allowed = self.caps.get("network", {}).get("allowed_hosts", None)
        host = urlparse(url).hostname or ""
        if allowed and host not in allowed:
            return _denied("network", "capability_scope_denied", "host %r not in allowed_hosts" % host)
        try:
            req = urllib.request.Request(url, headers={"Accept": "*/*"}, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(65536)
                status = getattr(r, "status", 200)
            return _ok("network", status=status, bytes=len(body),
                       body_head=body[:512].decode("utf-8", "replace"))
        except Exception as e:
            return _denied("network", "capability_error", "%s: %s" % (type(e).__name__, str(e)[:120]))

    # ---- net_post (C8: gated outbound POST -- a distinct, tighter surface than GET) ----
    def net_post(self, url, data, content_type="application/json", timeout=10):
        active, err = self._active("network")
        host = urlparse(url).hostname or ""; path = urlparse(url).path or "/"
        if not active:
            _net_audit(self.app_id, host, path, 0, "deny", err["error"]); return err
        spec = self.caps.get("network", {}) or {}
        methods = [str(m).upper() for m in (spec.get("methods") or ["GET"])]
        if "POST" not in methods:
            _net_audit(self.app_id, host, path, 0, "deny", "post_not_declared")
            return _denied("network", "capability_scope_denied", "POST is not declared in this app's network capability")
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data or b"")
        body_cap = min(int(spec.get("max_body_bytes") or DEFAULT_MAX_BODY), DEFAULT_MAX_BODY)
        if len(raw) > body_cap:
            _net_audit(self.app_id, host, path, len(raw), "deny", "body_too_large")
            return _denied("network", "body_too_large", "body %d bytes exceeds cap %d" % (len(raw), body_cap))
        scr = egress_policy.screen(url, spec.get("allowed_hosts") or [], allow_loopback=self.allow_loopback)
        if not scr["ok"]:
            _net_audit(self.app_id, host, path, len(raw), "deny", scr["reason"])
            return _denied("network", "capability_scope_denied", scr["reason"])
        try:
            req = urllib.request.Request(url, data=raw, method="POST",
                                         headers={"Content-Type": content_type, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = r.read(RESPONSE_CAP); status = getattr(r, "status", 200)
            _net_audit(self.app_id, host, path, len(raw), "allow", "loopback_exempt" if scr.get("exempt") else "ok")
            return _ok("network", method="POST", status=status, sent_bytes=len(raw),
                       response_bytes=len(resp), response_head=resp[:512].decode("utf-8", "replace"))
        except Exception as e:
            _net_audit(self.app_id, host, path, len(raw), "error", type(e).__name__)
            return _denied("network", "capability_error", "%s: %s" % (type(e).__name__, str(e)[:120]))

    # ---- fs_read ----
    def fs_read(self, relpath, max_bytes=1000000):
        active, err = self._active("fs_read")
        if not active:
            return err
        p = self._resolve_in_root(relpath)
        if p is None or not self._path_allowed("fs_read", p):
            return _denied("fs_read", "capability_scope_denied", "path not within granted fs_read paths")
        try:
            data = p.read_bytes()[:max_bytes]
            return _ok("fs_read", path=str(p), bytes=len(data), text=data.decode("utf-8", "replace"))
        except Exception as e:
            return _denied("fs_read", "capability_error", "%s: %s" % (type(e).__name__, str(e)[:120]))

    # ---- fs_write ----
    def fs_write(self, relpath, data):
        active, err = self._active("fs_write")
        if not active:
            return err
        p = self._resolve_in_root(relpath)
        if p is None or not self._path_allowed("fs_write", p):
            return _denied("fs_write", "capability_scope_denied", "path not within granted fs_write paths")
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
            p.write_bytes(raw)
            return _ok("fs_write", path=str(p), bytes=len(raw))
        except Exception as e:
            return _denied("fs_write", "capability_error", "%s: %s" % (type(e).__name__, str(e)[:120]))

    # ---- stubbed-but-gated (phase 1): camera / microphone / process ----
    def _stub(self, cap):
        active, err = self._active(cap)
        if not active:
            return err
        return _denied(cap, "capability_not_implemented",
                       "%s is gated but not implemented in phase 1" % cap)

    def camera_snapshot(self):
        return self._stub("camera")

    def mic_record(self):
        return self._stub("microphone")

    def process_run(self, *a, **k):
        return self._stub("process")


# ============================== SELFTEST ==============================
def _selftest() -> int:
    import tempfile, threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    n = 0

    good = {"app": "com.test.app", "capabilities": {
        "fs_write": {"justification": "save results", "paths": ["out"]},
        "network": {"justification": "fetch", "allowed_hosts": ["127.0.0.1"]}}}
    assert validate_manifest(good)["ok"]; n += 1; print("  [pass] valid manifest accepted")
    bad = {"app": "x", "capabilities": {"fs_write": {"paths": ["out"]}}}
    r = validate_manifest(bad); assert not r["ok"] and any("justification" in e for e in r["errors"]); n += 1; print("  [pass] missing justification rejected")
    assert not validate_manifest({"app": "x", "capabilities": {"telepathy": {"justification": "y"}}})["ok"]; n += 1; print("  [pass] unknown capability type rejected")

    tmp = tempfile.mkdtemp()
    root = Path(tmp) / "app"; (root / "out").mkdir(parents=True)
    (root / "data.txt").write_text("hello", encoding="utf-8")
    store = GrantStore(str(Path(tmp) / "grants.json"))
    manifest = {"app": "com.test.app", "capabilities": {
        "fs_read": {"justification": "read data", "paths": ["data.txt"]},
        "fs_write": {"justification": "save", "paths": ["out"]},
        "network": {"justification": "fetch", "allowed_hosts": ["127.0.0.1"]},
        "camera": {"justification": "scan"}}}
    cap = AppCapabilities("com.test.app", manifest, str(root), store)

    r = cap.fs_write("out/x.txt", "data"); assert r["ok"] is False and r["error"] == "capability_not_granted"; n += 1; print("  [pass] fs_write not granted -> clean not_granted (no crash)")
    store.set_grant("com.test.app", "fs_write", True)
    r = cap.fs_write("out/x.txt", "data"); assert r["ok"] is True and r["bytes"] == 4; n += 1; print("  [pass] fs_write granted -> works")
    assert (root / "out" / "x.txt").read_text() == "data"; n += 1; print("  [pass] file actually written")
    r = cap.fs_write("../escape.txt", "x"); assert r["error"] == "capability_scope_denied"; n += 1; print("  [pass] fs_write traversal -> scope_denied")
    r = cap.fs_write("data.txt", "x"); assert r["error"] == "capability_scope_denied"; n += 1; print("  [pass] fs_write outside granted paths -> scope_denied")

    r = cap.fs_read("data.txt"); assert r["error"] == "capability_not_granted"; n += 1; print("  [pass] fs_read not granted -> not_granted")
    store.set_grant("com.test.app", "fs_read", True)
    r = cap.fs_read("data.txt"); assert r["ok"] is True and r["text"] == "hello"; n += 1; print("  [pass] fs_read granted -> reads")

    store.set_grant("com.test.app", "process", True)
    r = cap.process_run("whoami"); assert r["error"] == "capability_not_granted"; n += 1; print("  [pass] undeclared capability denied even if store-granted")

    r = cap.camera_snapshot(); assert r["error"] == "capability_not_granted"; n += 1; print("  [pass] camera not granted -> not_granted")
    store.set_grant("com.test.app", "camera", True)
    r = cap.camera_snapshot(); assert r["error"] == "capability_not_implemented"; n += 1; print("  [pass] camera granted -> clean not_implemented (stub)")

    class Stub(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            b = b'{"ok": true}'; self.send_response(200)
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Stub); port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    r = cap.net_fetch("http://127.0.0.1:%d/" % port); assert r["error"] == "capability_not_granted"; n += 1; print("  [pass] network not granted -> not_granted")
    store.set_grant("com.test.app", "network", True)
    r = cap.net_fetch("http://127.0.0.1:%d/" % port); assert r["ok"] is True and r["bytes"] > 0; n += 1; print("  [pass] network granted + allowed host -> fetches")
    r = cap.net_fetch("http://evil.example.com/"); assert r["error"] == "capability_scope_denied"; n += 1; print("  [pass] network disallowed host -> scope_denied (no fetch)")
    httpd.shutdown(); httpd.server_close()

    store2 = GrantStore(str(Path(tmp) / "grants.json"))
    assert store2.is_granted("com.test.app", "fs_write"); n += 1; print("  [pass] grant store persists across instances")

    print("\n%d checks passed, 0 failed" % n)
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print(__doc__)

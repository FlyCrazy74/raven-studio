#!/usr/bin/env python3
r"""raven_restore.py - RAVEN-RESTORE-01: one-time boot restore-on-startup + startup self-check.

Runs ONCE at launcher startup (not a perpetual healer). Reuses the existing machinery only:
  - raven_library : which apps were being hosted (always/currently) + their mode.
  - raven_share.SHARES.publish / publish_shared : the ONE idempotent publish (tor up + onion).
  - ravelet_tabs.open_backend (via raven_share._served_backend_for inside publish) : relaunch a
    server-backed ravelet's OWN backend on its port.
  - capabilities grants : a server-backed backend re-launches ONLY if 'process' was already GRANTED.

THE FIX: previously, restore went app -> host_app -> (shared -> publish_shared, which has NO
server-backed path; or dedicated -> publish, whose backend start could silently fall back to static).
Either way a server-backed ravelet could come back as a STATIC surface -> page loads but /api/chat
404s. Here, server-backed + GRANTED apps are restored through the DEDICATED idempotent publish so the
onion fronts the app's OWN re-launched backend; a non-granted server-backed app is NOT given a backend
(no new grant, no bypass) and is flagged. Static apps keep their existing host_app behavior.

SECURITY: restore only brings back apps already marked hosting, and only re-launches a backend whose
'process' capability was already granted. It never grants capabilities, never bypasses the gate, and
adds no second publish/onion path.
"""
from __future__ import annotations
import json, os, sys, time, urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import raven_library, raven_run, raven_share, ravelet_tabs, capabilities

ROOT = Path(__file__).resolve().parent
REPORT_PATH = raven_run.APPS_DIR / ".restore_report.json"


def _is_server_backed(appid) -> bool:
    try:
        kind, declared, has_entry = ravelet_tabs.classify(appid, raven_run.APPS_DIR / appid)
        return bool(declared and has_entry)
    except Exception:
        return False


def _granted(appid, cap) -> bool:
    try:
        return bool(capabilities.GrantStore(raven_run.GRANTS_PATH).is_granted(appid, cap))
    except Exception:
        return False


def restore(progress=None) -> dict:
    """Restore full serve for every app marked always/currently hosting. Returns {appid: result}."""
    state = raven_library._load_state()
    results = {}
    for appid in list(state.keys()):
        ent = raven_library._entry(state, appid)
        if ent["hosting"] not in ("always", "currently"):
            continue
        sb = _is_server_backed(appid)
        granted = _granted(appid, ravelet_tabs.SERVER_CAP) if sb else False
        rec = {"kind": "server-backed" if sb else "static", "mode": ent["mode"],
               "hosting": ent["hosting"], "granted_process": granted if sb else None}
        try:
            if sb and granted:
                # DEDICATED idempotent publish -> onion fronts the app's OWN re-launched backend.
                r = raven_share.SHARES.publish(appid, progress=progress, persistent=True, key_id=appid)
                rec.update({"ok": bool(r.get("ok")), "onion": r.get("onion"),
                            "served": bool(r.get("served")), "served_port": r.get("served_port"),
                            "reused": bool(r.get("reused")),
                            "fell_back_to_static": bool(r.get("ok") and not r.get("served")),
                            "reason": r.get("reason") or r.get("error")})
            elif sb and not granted:
                # SECURITY: do not grant; do not run the backend. Surface only, clearly flagged.
                rec.update({"ok": False, "served": False,
                            "reason": "process_not_granted -> backend NOT relaunched (surface only); grant 'process' to host fully"})
            else:
                r = raven_library.host_app(appid, progress=progress)
                rec.update({"ok": bool(r.get("ok")), "onion": r.get("onion"),
                            "shared": bool(r.get("shared")), "reason": r.get("reason") or r.get("error")})
        except Exception as ex:
            rec.update({"ok": False, "reason": "%s: %s" % (type(ex).__name__, str(ex)[:160])})
        results[appid] = rec
    return results


def _probe_backend(port, total_wait=10.0) -> bool:
    """REAL reachability: HTTP GET the backend port until it responds (<500) or the window elapses.
    Retries so a slow-to-bind backend isn't a false-RED; returns False (never True) if never reachable."""
    if not port:
        return False
    end = time.time() + total_wait
    while time.time() < end:
        for path in ("/api/ping", "/"):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d%s" % (int(port), path), timeout=3) as r:
                    if r.status and r.status < 500:
                        return True
            except Exception:
                pass
        time.sleep(0.6)
    return False


def _backend_port(appid):
    try:
        for b in ravelet_tabs.status().get("open", []):
            if b.get("appid") == appid:
                return b.get("port")
    except Exception:
        pass
    return None


def self_check(results: dict) -> dict:
    """One-time verify the intended state was actually achieved. Real reachability, never assumed."""
    report = {"ts": int(time.time()), "tor_running": False, "ok": True, "apps": {}}
    try:
        report["tor_running"] = bool(raven_share.SHARES.tor.is_running())
    except Exception:
        report["tor_running"] = False
    live = {}
    try:
        for s in raven_share.SHARES.status().get("shares", []):
            live[s["app"]] = s
    except Exception:
        pass
    for appid, rr in results.items():
        a = {"kind": rr.get("kind"), "publish_ok": rr.get("ok"),
             "onion_published": appid in live,
             "onion": rr.get("onion") or live.get(appid, {}).get("onion")}
        if rr.get("kind") == "server-backed":
            port = _backend_port(appid)
            a["backend_port"] = port
            a["backend_reachable"] = _probe_backend(port) if (rr.get("ok") and rr.get("served")) else False
            if rr.get("granted_process") is False:
                a["note"] = "process not granted -> backend intentionally not running (secure)"
            a["up"] = bool(a["backend_reachable"] and a["onion_published"])
        else:
            a["up"] = bool(a["onion_published"])
        if not a["up"]:
            report["ok"] = False
        report["apps"][appid] = a
    return report


def restore_and_check(progress=None) -> dict:
    """The single boot entry point: restore, then self-check, then persist + log the report."""
    results = restore(progress=progress)
    report = self_check(results)
    try:
        REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    except Exception:
        pass
    try:
        up = sum(1 for x in report["apps"].values() if x.get("up"))
        print("[RAVEN restore] hosted=%d up=%d tor=%s -> %s" % (
            len(report["apps"]), up, report["tor_running"], "OK" if report["ok"] else "ISSUES"))
        for aid, x in report["apps"].items():
            print("   - %s kind=%s up=%s onion=%s backend=%s" % (
                aid, x.get("kind"), x.get("up"), x.get("onion_published"), x.get("backend_reachable")))
    except Exception:
        pass
    return report


def check_now(total_wait=2.5) -> dict:
    """Re-run the self-check against the CURRENT live state (not the stored boot snapshot). Real
    reachability probes -- used to verify on demand (e.g. after a backend is killed, this reports it
    DOWN; it never false-greens)."""
    state = raven_library._load_state()
    hosted = [a for a in state if raven_library._entry(state, a)["hosting"] in ("always", "currently")]
    live = {}
    try:
        for sh in raven_share.SHARES.status().get("shares", []):
            live[sh["app"]] = sh
    except Exception:
        pass
    report = {"ts": int(time.time()), "live": True, "ok": True, "apps": {}}
    try:
        report["tor_running"] = bool(raven_share.SHARES.tor.is_running())
    except Exception:
        report["tor_running"] = False
    for appid in hosted:
        sb = _is_server_backed(appid)
        a = {"kind": "server-backed" if sb else "static", "onion_published": appid in live,
             "onion": live.get(appid, {}).get("onion")}
        if sb:
            port = _backend_port(appid)
            a["backend_port"] = port
            a["backend_reachable"] = _probe_backend(port, total_wait=total_wait)
            a["up"] = bool(a["backend_reachable"] and a["onion_published"])
        else:
            a["up"] = bool(a["onion_published"])
        if not a["up"]:
            report["ok"] = False
        report["apps"][appid] = a
    return report


def last_report() -> dict:
    try:
        return json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": None, "apps": {}, "note": "no restore report yet (RAVEN not restarted since this was added)"}


def _selftest() -> int:
    n = 0
    def chk(c, l):
        nonlocal n
        assert c, "FAIL: " + l
        n += 1; print("  [pass] " + l)
    # pure helpers
    chk(_probe_backend(None) is False, "probe of a missing port is False (never false-green)")
    chk(_probe_backend(1, total_wait=1.0) is False, "probe of a dead port returns False within the window")
    r = last_report()
    chk(isinstance(r, dict) and "ok" in r, "last_report returns a dict with an 'ok' field")
    chk(_is_server_backed("definitely.not.installed") is False, "unknown app is not classified server-backed")
    print("\n%d checks passed, 0 failed" % n)
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print(json.dumps(restore_and_check(), indent=2))

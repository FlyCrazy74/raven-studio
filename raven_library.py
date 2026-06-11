#!/usr/bin/env python3
r"""raven_library.py - RAVEN S-LIB: the multi-app library + hosting state + auto-restore.

The Library is the user's list of all apps with a per-app HOSTING STATE:
  - "always"   : auto-restores on EVERY restart (stays persistent).
  - "currently": up now; persists + auto-restores while marked.
  - "not"      : dormant; does NOT host.
Anything marked hosting (always/currently) comes back up automatically on restart; "not" stays down.

Each app also has a MODE:
  - "shared"   : hosted under ONE shared persistent onion (casual default), routed by /app/<token>/.
  - "dedicated": its OWN persistent onion (professional opt-in).
Both reuse the Phase-A persistent keys (raven_keys) on the bundled tor (one daemon, many services).

STATE STORE: a single `library.json`, C6-sealed at rest via sealed_store (the existing pattern; the
hosting flags aren't secret but we seal for at-rest consistency). Missing/garbled fields default
soft (never crash) -- per the data_validation gotcha. Persisted to a FILE, never memory-only.

NO NEW CRYPTO, NO NEW TOR DEP -- orchestrates raven_share (publish/publish_shared/stop) + raven_keys.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
_LIBS = ROOT / "libs"
if _LIBS.is_dir() and str(_LIBS) not in sys.path:
    sys.path.insert(0, str(_LIBS))

import sealed_store
import raven_run
import raven_share
import raven_keys

LIB_PATH = ROOT / "library.json"   # gitignored runtime state, C6-sealed
VALID_HOSTING = ("always", "currently", "not")
VALID_MODE = ("shared", "dedicated")


# ----------------------------- the state store -----------------------------
def _load_state() -> dict:
    """Return {appid: {mode, hosting}}; missing file or garble -> {} (never crash)."""
    try:
        raw = sealed_store.read_store_bytes(LIB_PATH)
    except Exception:
        return {}
    if not raw:
        return {}
    try:
        d = json.loads(raw.decode("utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_state(state: dict):
    sealed_store.write_store_bytes(LIB_PATH, json.dumps(state, indent=2).encode("utf-8"))


def _entry(state, appid):
    e = state.get(appid) or {}
    mode = e.get("mode") if e.get("mode") in VALID_MODE else "shared"
    hosting = e.get("hosting") if e.get("hosting") in VALID_HOSTING else "not"
    return {"mode": mode, "hosting": hosting}


# ----------------------------- the library view -----------------------------
def list_library() -> dict:
    """All INSTALLED apps + their hosting state + live onion (if up). Soft-defaults everything."""
    state = _load_state()
    installed = raven_run.installed().get("installed", [])
    live = {}  # appid -> onion url
    try:
        for sh in raven_share.SHARES.status().get("shares", []):
            live[sh["app"]] = {"onion": sh["onion"], "url": sh["url"], "shared": sh.get("shared")}
    except Exception:
        pass
    apps = []
    for e in installed:
        aid = e["app"]
        ent = _entry(state, aid)
        L = live.get(aid)
        apps.append({
            "app": aid, "name": e.get("name") or aid, "risk": e.get("risk"),
            "mode": ent["mode"], "hosting": ent["hosting"],
            "up": bool(L), "onion": (L or {}).get("onion"), "url": (L or {}).get("url"),
        })
    return {"ok": True, "apps": apps}


def set_hosting(appid, hosting) -> dict:
    if hosting not in VALID_HOSTING:
        return {"ok": False, "error": "bad_hosting", "valid": VALID_HOSTING}
    state = _load_state()
    ent = _entry(state, appid)
    ent["hosting"] = hosting
    state[appid] = ent
    _save_state(state)
    # take effect immediately: host if always/currently, unhost if not.
    if hosting in ("always", "currently"):
        return {"ok": True, "hosting": hosting, "host": host_app(appid)}
    else:
        return {"ok": True, "hosting": hosting, "unhost": unhost_app(appid)}


def set_mode(appid, mode) -> dict:
    if mode not in VALID_MODE:
        return {"ok": False, "error": "bad_mode", "valid": VALID_MODE}
    state = _load_state()
    ent = _entry(state, appid)
    was_up = False
    try:
        was_up = any(s["app"] == appid for s in raven_share.SHARES.status().get("shares", []))
    except Exception:
        pass
    if was_up:
        unhost_app(appid)         # drop from the current mode
    ent["mode"] = mode
    state[appid] = ent
    _save_state(state)
    res = {"ok": True, "mode": mode}
    if was_up:
        res["rehost"] = host_app(appid)  # bring it back under the new mode
    return res


# ----------------------------- host / unhost -----------------------------
def host_app(appid, progress=None) -> dict:
    """Bring an app up per its mode (shared onion by token, or its own dedicated persistent onion)."""
    state = _load_state()
    ent = _entry(state, appid)
    if ent["mode"] == "dedicated":
        return raven_share.SHARES.publish(appid, progress=progress, persistent=True, key_id=appid)
    else:
        return raven_share.SHARES.publish_shared(appid, progress=progress)


def unhost_app(appid) -> dict:
    """Stop hosting an app (whichever mode). Shared -> drop its token from the shared onion;
    dedicated -> stop its own onion."""
    # try shared first
    r = raven_share.SHARES.unpublish_shared_app(appid)
    if r.get("ok"):
        return r
    # else find its dedicated onion and stop it
    try:
        for s in list(raven_share.SHARES.shares.values()):
            if s.get("app") == appid and s.get("token"):
                return raven_share.SHARES.stop(s["onion"])
    except Exception:
        pass
    return {"ok": True, "note": "was not hosting"}


# ----------------------------- auto-restore -----------------------------
def restore_hosted(progress=None) -> dict:
    """On RAVEN startup: re-publish every app marked always/currently hosting, on its persistent
    address. 'not' apps stay dormant. Idempotent + best-effort per app."""
    state = _load_state()
    results = {}
    for appid, e in state.items():
        ent = _entry(state, appid)
        if ent["hosting"] in ("always", "currently"):
            try:
                r = host_app(appid, progress=progress)
                results[appid] = {"ok": r.get("ok"), "onion": r.get("onion"), "mode": ent["mode"]}
            except Exception as ex:
                results[appid] = {"ok": False, "error": str(ex)}
    return {"ok": True, "restored": results, "count": len(results)}


def _selftest() -> int:
    """Offline-safe: state store CRUD + soft-defaults (no tor needed)."""
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    # back up + use a throwaway state by pointing at a temp file
    import tempfile
    global LIB_PATH
    real = LIB_PATH
    LIB_PATH = Path(tempfile.mkdtemp()) / "library.json"
    try:
        chk("empty/missing state -> {} (no crash)", _load_state() == {})
        chk("bad hosting rejected", set_hosting("x.app", "bogus").get("ok") is False)
        chk("bad mode rejected", set_mode("x.app", "bogus").get("ok") is False)
        # write a state directly + soft-default a garbled entry
        _save_state({"good.app": {"mode": "dedicated", "hosting": "always"},
                     "garble.app": {"mode": "???", "hosting": 5}})
        st = _load_state()
        chk("good entry preserved", _entry(st, "good.app") == {"mode": "dedicated", "hosting": "always"})
        chk("garbled entry soft-defaults to shared/not", _entry(st, "garble.app") == {"mode": "shared", "hosting": "not"})
        chk("unknown app soft-defaults", _entry(st, "never.seen") == {"mode": "shared", "hosting": "not"})
        chk("state persisted to a FILE (exists on disk)", LIB_PATH.exists())
    finally:
        import shutil
        shutil.rmtree(LIB_PATH.parent, ignore_errors=True)
        LIB_PATH = real
    print("\n%d checks passed, 0 failed" % len(res))
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("raven_library: run --selftest")

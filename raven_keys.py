#!/usr/bin/env python3
r"""raven_keys.py - RAVEN S-PERSIST: per-app persistent onion identity (Ed25519 / v3).

A persistent onion = the SAME .onion address every time, so a bookmark / phone home-screen
shortcut keeps working across restarts. The address IS the public key, so "same address" means
"same private key reused". This module owns those keys.

KEY STORAGE (LOCKED decision): the onion private key blob is C6-sealed at rest via sealed_store
(DPAPI), the same device-bound mechanism RAVEN already uses for the signing key / grants. NO NEW
CRYPTO -- sealed_store does the sealing; tor/stem owns the key format (ED25519-V3 keyblob).

HONEST TRADEOFF (stated, intended): a DPAPI-sealed key does NOT port to another machine -- the
onion identity is bound to THIS Windows user/box. That is the right model (an onion is mortal with
its device). A portable/backup export is a SEPARATE future feature with its own warning; NOT here.

A key is created ONCE (the first time an app is hosted persistently) by asking tor to mint a fresh
ED25519-V3 key (discard_key=False) and sealing the returned blob. Every later publish LOADS the
sealed blob and hands it back to tor -> same .onion.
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

# Onion keys live OUTSIDE any servable app dir (like the C7 .sealkeys dir), sealed at rest.
KEYS_DIR = ROOT / "apps" / ".onionkeys"
SHARED_KEY_ID = "_shared"   # the casual-default shared onion uses this pseudo-app id


def _key_path(key_id):
    KEYS_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c for c in str(key_id) if c.isalnum() or c in "._-") or "_x"
    return KEYS_DIR / (safe + ".onionkey")


def has_key(key_id) -> bool:
    return _key_path(key_id).exists()


def load_key(key_id):
    """Return {'type': 'ED25519-V3', 'blob': <str>} or None if no key stored yet.
    Reads through sealed_store (transparently unseals; fails closed on a sealed file that won't open)."""
    p = _key_path(key_id)
    try:
        raw = sealed_store.read_store_bytes(p)
    except sealed_store.SealError as e:
        # FAIL CLOSED: a sealed key that won't open (foreign machine / corrupt) -> do not host.
        print("[raven_keys] onion key for %r will not open (%s) -- FAILING CLOSED" % (key_id, e), file=sys.stderr)
        return None
    if not raw:
        return None
    try:
        d = json.loads(raw.decode("utf-8"))
        if d.get("type") and d.get("blob"):
            return {"type": d["type"], "blob": d["blob"]}
    except Exception:
        pass
    return None


def save_key(key_id, key_type, key_blob):
    """C6-seal {type, blob} to disk (DPAPI). Returns the path."""
    p = _key_path(key_id)
    payload = json.dumps({"type": key_type, "blob": key_blob}).encode("utf-8")
    sealed_store.write_store_bytes(p, payload)   # sealed if DPAPI available; else plaintext + warning
    return str(p)


def delete_key(key_id) -> bool:
    p = _key_path(key_id)
    if p.exists():
        try:
            p.unlink(); return True
        except Exception:
            return False
    return False


def ensure_key_via_controller(key_id, controller):
    """Return a {'type','blob'} persistent key for key_id, creating + sealing it ONCE if absent.
    Creation asks tor (via the given authenticated stem controller) to mint a fresh ED25519-V3 key
    with discard_key=False, then immediately removes that throwaway service (we only wanted the key).
    Idempotent: if a key already exists, just load + return it (no tor call)."""
    existing = load_key(key_id)
    if existing:
        return existing
    # mint a fresh key by creating a temporary onion (port mapping is irrelevant; we discard it).
    resp = controller.create_ephemeral_hidden_service(
        {80: 1}, key_type="NEW", key_content="ED25519-V3",
        discard_key=False, await_publication=False)
    key_type = resp.private_key_type
    key_blob = resp.private_key
    try:
        controller.remove_ephemeral_hidden_service(resp.service_id)  # we kept the key, drop the service
    except Exception:
        pass
    save_key(key_id, key_type, key_blob)
    return {"type": key_type, "blob": key_blob}


def is_sealed_on_disk(key_id) -> bool:
    """True iff the stored key file is DPAPI-sealed (not plaintext). For the at-rest keystone."""
    p = _key_path(key_id)
    if not p.exists():
        return False
    try:
        return sealed_store.is_sealed(p.read_bytes())
    except Exception:
        return False


def _selftest() -> int:
    """Offline-safe checks that need NO tor: save/load/seal round-trip + fail-soft on missing."""
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    test_id = "rav.keys.selftest._probe"
    delete_key(test_id)
    chk("missing key -> load_key returns None (no crash)", load_key(test_id) is None)
    chk("missing key -> has_key False", has_key(test_id) is False)

    # save a fake ED25519-V3-shaped blob (the format check is tor's; here we test storage)
    save_key(test_id, "ED25519-V3", "ABCDEF" * 14)  # 84-char fake blob
    chk("after save -> has_key True", has_key(test_id) is True)
    got = load_key(test_id)
    chk("load_key round-trips type+blob", got and got["type"] == "ED25519-V3" and got["blob"] == "ABCDEF" * 14)

    if sealed_store.available():
        chk("key file is C6-sealed at rest (DPAPI present)", is_sealed_on_disk(test_id) is True)
        raw = _key_path(test_id).read_bytes()
        chk("raw blob NOT in plaintext on disk", ("ABCDEF" * 14).encode() not in raw)
    else:
        print("  [skip] at-rest seal (DPAPI unavailable here)")

    chk("delete_key removes the file", delete_key(test_id) and not has_key(test_id))
    print("\n%d checks passed, 0 failed" % len(res))
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("raven_keys: DPAPI available=%s; run --selftest" % sealed_store.available())

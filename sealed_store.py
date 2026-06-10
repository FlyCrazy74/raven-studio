#!/usr/bin/env python3
r"""sealed_store.py - RAVEN Contract 6: DPAPI at-rest sealing of high-value state.

One primitive every consumer uses. seal(blob)/unseal(blob) via Windows DPAPI (per-USER
scope) with a fixed application entropy. A sealed file is MAGIC + version + DPAPI blob, so
sealed-vs-plaintext is recognizable PER FILE. Atomic write (temp -> fsync -> os.replace) so a
crash never leaves a half-sealed store. available() does the REAL round-trip probe (protect ->
unprotect a token), so the sandbox cleanly SKIPs and the host genuinely RUNs.

HONEST BOUNDARY (disclosed in-product): DPAPI per-user at-rest protects a COPIED FOLDER and
OTHER users -- NOT malware running as this same Windows user. Sealed data is user-bound and,
on local accounts or domain accounts without roaming profiles, device-bound: copy the folder
to another machine/user and sealed files will not open. An administrator password reset (not a
user-changed password) may make sealed data unrecoverable and require re-migration. C6 changes
AT-REST protection, NOT the API-layer enforcement boundary (that is still Phase-1; OS isolation
is Phase 2).

Stdlib + bundled pywin32 (win32crypt) only. Run:  python sealed_store.py --selftest
"""
from __future__ import annotations
import os, sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MAGIC = b"RVNSEAL\x00"             # 8 bytes, identifies a sealed file
VERSION = 1
HEADER = MAGIC + bytes([VERSION])   # 9-byte header
ENTROPY = b"RAVEN-DPAPI-v1-at-rest"  # fixed application entropy (NOT a secret; binds the blob to RAVEN)

DEVICE_BOUND_MSG = ("sealed to a different Windows user/machine, or corrupt -- DPAPI cannot open it "
                    "here. Sealed data is user-bound and (on local / non-roaming accounts) device-bound.")


class SealError(Exception):
    """A sealed store will not open here (corrupt, tampered, or foreign user/machine)."""


# ---------------- pywin32 / DPAPI plumbing (lazy; import-safe in the sandbox) ----------------
_DLL_READY = False

def _ensure_pywin32():
    global _DLL_READY
    if _DLL_READY:
        return
    libs = Path(__file__).resolve().parent / "libs"
    for c in (libs / "pywin32_system32", libs / "win32", libs / "win32" / "lib", libs / "Pythonwin", libs):
        if c.is_dir():
            if str(c) not in sys.path:
                sys.path.insert(0, str(c))
            try:
                os.add_dll_directory(str(c))
            except Exception:
                pass
    _DLL_READY = True

def _wc():
    _ensure_pywin32()
    import win32crypt
    return win32crypt

def _protect(blob: bytes) -> bytes:
    return _wc().CryptProtectData(blob, "RAVEN", ENTROPY, None, None, 0)

def _unprotect(blob: bytes) -> bytes:
    return _wc().CryptUnprotectData(blob, ENTROPY, None, None, 0)[1]


_AVAIL = None
def available() -> bool:
    """REAL round-trip probe (protect->unprotect a token), cached. NOT just import win32crypt."""
    global _AVAIL
    if _AVAIL is None:
        try:
            tok = b"raven-dpapi-probe"
            _AVAIL = (_unprotect(_protect(tok)) == tok)
        except Exception:
            _AVAIL = False
    return _AVAIL


# ---------------- the primitive ----------------
def is_sealed(raw: bytes) -> bool:
    return bool(raw) and raw[:8] == MAGIC

def seal(blob: bytes) -> bytes:
    """MAGIC+VERSION+DPAPI(blob). Raises if DPAPI unavailable."""
    return HEADER + _protect(blob)

def unseal(sealed: bytes) -> bytes:
    """Inverse of seal. Raises SealError on bad header / wrong user-machine / tamper."""
    if not is_sealed(sealed):
        raise SealError("not a sealed blob (bad magic header)")
    if sealed[8] != VERSION:
        raise SealError("unsupported sealed-format version: %d" % sealed[8])
    try:
        return _unprotect(sealed[9:])
    except Exception as e:
        raise SealError(DEVICE_BOUND_MSG + " (%s)" % type(e).__name__) from e


def _atomic_write(path, data: bytes):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(p) + ".sealtmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)  # atomic on NTFS: a crash leaves either the old file or the new, never garbage


# ---------------- store-level helpers (every consumer uses these) ----------------
def read_store_bytes(path):
    """Read a store, transparently unsealing if sealed. Returns bytes, or None if absent.
    Raises SealError on a sealed file that won't open so the caller can FAIL CLOSED -- never a
    silent fallback to plaintext/defaults that could widen authority."""
    p = Path(path)
    if not p.exists():
        return None
    raw = p.read_bytes()
    return unseal(raw) if is_sealed(raw) else raw  # plaintext = pre-migration / no-DPAPI mode

def write_store_bytes(path, blob: bytes):
    """Atomic write; sealed if DPAPI available, else plaintext with a one-line warning."""
    if available():
        _atomic_write(path, seal(blob))
    else:
        sys.stderr.write("[sealed_store] DPAPI unavailable -- %s written PLAINTEXT (no at-rest seal)\n"
                         % Path(path).name)
        _atomic_write(path, blob)

def read_store_text(path, encoding="utf-8"):
    b = read_store_bytes(path)
    return None if b is None else b.decode(encoding)

def write_store_text(path, text, encoding="utf-8"):
    write_store_bytes(path, text.encode(encoding))


# ---------------- one-time migration ----------------
def migrate(path) -> dict:
    """Plaintext -> sealed in place, VERIFIED, plaintext destroyed via atomic replace (no .bak).
    already-sealed -> noop. verify-fail / no-DPAPI -> keep plaintext, log loudly, continue."""
    p = Path(path)
    if not p.exists():
        return {"store": p.name, "status": "absent"}
    raw = p.read_bytes()
    if is_sealed(raw):
        return {"store": p.name, "status": "already_sealed"}
    if not available():
        return {"store": p.name, "status": "no_dpapi_left_plaintext"}
    sealed = seal(raw)
    try:
        if unseal(sealed) != raw:
            sys.stderr.write("[sealed_store] MIGRATION VERIFY FAILED for %s -- KEPT PLAINTEXT\n" % p.name)
            return {"store": p.name, "status": "verify_failed_kept_plaintext"}
    except Exception as e:
        sys.stderr.write("[sealed_store] MIGRATION VERIFY ERROR for %s (%s) -- KEPT PLAINTEXT\n"
                         % (p.name, type(e).__name__))
        return {"store": p.name, "status": "verify_error_kept_plaintext"}
    _atomic_write(p, sealed)  # replaces plaintext atomically
    return {"store": p.name, "status": "sealed", "plaintext_bytes": len(raw), "sealed_bytes": len(sealed)}


def default_stores(root):
    root = Path(root)
    return [root / "raven_signing_key.pem", root / "grants.json",
            root / "apps" / "installed.json", root / "mcp_policy.json"]

def migrate_all(root):
    """Seal the four high-value stores on first launch. Idempotent (already_sealed -> noop)."""
    return [migrate(p) for p in default_stores(root)]


# ---------------- selftest ----------------
def _selftest() -> int:
    import tempfile, json
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    # format/atomic/no-dpapi logic runs EVERYWHERE
    chk("HEADER is 9 bytes, magic recognizable", len(HEADER) == 9 and is_sealed(HEADER + b"x") and not is_sealed(b"{}"))
    tmp = Path(tempfile.mkdtemp())
    pt = tmp / "plain.json"
    _atomic_write(pt, b'{"a":1}')
    chk("atomic write lands the file", pt.read_bytes() == b'{"a":1}')
    chk("no .sealtmp left behind", not (tmp / "plain.json.sealtmp").exists())
    m = migrate(pt)
    if not available():
        chk("no-DPAPI: read passes through plaintext", read_store_bytes(pt) == b'{"a":1}')
        chk("no-DPAPI: migrate keeps plaintext (logged)", m["status"] == "no_dpapi_left_plaintext")
        chk("no-DPAPI: write stays plaintext, still readable", (write_store_bytes(tmp/"w.json", b'{"b":2}') or True)
            and read_store_bytes(tmp/"w.json") == b'{"b":2}')
        print("  [skip] DPAPI seal/unseal keystones (win32crypt host-only)")
        print("\n%d checks passed, 0 failed (DPAPI legs skipped)" % len(res)); return 0

    # ---- host: real DPAPI ----
    blob = b"the-private-key-material\x00\x01\x02"
    sealed = seal(blob)
    chk("sealed blob carries the magic header", is_sealed(sealed))
    chk("seal/unseal round-trips", unseal(sealed) == blob)
    chk("sealed bytes do NOT contain the plaintext (encrypted at rest)", blob not in sealed)
    # tamper inside the sealed body -> SealError (fail closed)
    bad = bytearray(sealed); bad[-5] ^= 0x01
    try:
        unseal(bytes(bad)); ok = False
    except SealError:
        ok = True
    chk("tampered sealed blob -> SealError (no silent garbage)", ok)
    # migrate a real plaintext store
    ks = tmp / "key.pem"; ks.write_bytes(b"-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n")
    mr = migrate(ks)
    chk("migrate seals the store (status sealed)", mr["status"] == "sealed")
    chk("migrated file is sealed (magic) + plaintext GONE", is_sealed(ks.read_bytes()) and b"BEGIN PRIVATE KEY" not in ks.read_bytes())
    chk("read_store_bytes transparently unseals back to the original", b"BEGIN PRIVATE KEY" in read_store_bytes(ks))
    chk("re-migrate is a noop (already_sealed)", migrate(ks)["status"] == "already_sealed")
    chk("no .sealtmp left after migrate", not (tmp / "key.pem.sealtmp").exists())

    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("sealed_store: available=%s; run --selftest" % available())

#!/usr/bin/env python3
r"""app_seal.py - RAVEN C7: developer-password seal of an app's CODE (IP protection).

Seals the deterministic app ARCHIVE (the app's files) under a password. The capability
MANIFEST is NEVER sealed (you can't gate what you can't read). The C3 signature rides over the
SEALED bytes, so anyone can verify authorship + integrity and read capabilities/risk WITHOUT
the password; only the password unseals the code.

KDF: scrypt (N=2^17, r=8, p=1, 32-byte key; OWASP-2025 cost) - memory-hard, bundled in
`cryptography`. Each bundle records its own params in the cleartext seal envelope, so older
bundles keep unsealing even after the default cost is raised.
AEAD: ChaCha20-Poly1305 - constant-time in software (no AES-NI assumption for a portable
runtime), 256-bit key, 96-bit random nonce, built-in auth tag => a wrong password OR a tampered
payload raises (never silent). Per-bundle random salt+nonce live in the CLEARTEXT manifest
envelope (not secret); a fresh key per bundle means no nonce-reuse risk.

HONEST BOUNDARY: a seal protects IP in transit + at rest from anyone WITHOUT the password. It
is NOT DRM - to run, the code is unsealed on the user's machine; a legitimate user (or anything
running as them) can recover it. It deters casual copying / un-purchased distribution; it cannot
stop a paying user extracting the code.

Run: python app_seal.py --selftest
"""
from __future__ import annotations
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_LIBS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "libs")
if os.path.isdir(_LIBS) and _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

# OWASP 2025 minimum for scrypt: N=2^17 (131072), r=8, p=1 (~128 MB/derive). Used for NEW seals.
# Existing bundles carry their OWN kdf params in the cleartext seal envelope and are honored on
# unseal (see _derive(params=...)), so raising this never breaks an already-sealed app.
KDF = {"alg": "scrypt", "n": 131072, "r": 8, "p": 1, "dklen": 32}
AEAD = "chacha20poly1305"


class SealPasswordError(Exception):
    """Wrong password or tampered sealed payload (AEAD auth failed)."""


def _derive(password: bytes, salt: bytes, params=None) -> bytes:
    """Derive the seal key. `params` (a bundle's seal['kdf']) overrides the module default so a
    bundle is ALWAYS unsealed with the exact params it was sealed under, even if KDF changes."""
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    pr = params or KDF
    return Scrypt(salt=salt, length=int(pr.get("dklen", 32)),
                  n=int(pr["n"]), r=int(pr["r"]), p=int(pr["p"])).derive(password)

def _encrypt(key: bytes, nonce: bytes, data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    return ChaCha20Poly1305(key).encrypt(nonce, data, None)

def _decrypt(key: bytes, nonce: bytes, ct: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    return ChaCha20Poly1305(key).decrypt(nonce, ct, None)


def available() -> bool:
    """REAL KDF+AEAD round-trip probe (not just import). Skips cleanly where crypto is absent.
    Uses CHEAP scrypt params for the probe -- the production KDF (128 MB) would make a mere
    availability check needlessly expensive."""
    try:
        probe = {"n": 256, "r": 1, "p": 1, "dklen": 32}  # 32B: ChaCha20Poly1305 requires a 32-byte key
        k = _derive(b"pw", b"s" * 16, probe)
        return _decrypt(k, b"n" * 12, _encrypt(k, b"n" * 12, b"probe")) == b"probe"
    except Exception:
        return False


def seal_archive(archive: bytes, password: str) -> dict:
    """Return {'payload': ciphertext, 'seal': {kdf, aead, salt, nonce}}. Random salt+nonce."""
    salt = os.urandom(16); nonce = os.urandom(12)
    key = _derive(password.encode("utf-8"), salt)
    payload = _encrypt(key, nonce, archive)
    return {"payload": payload, "seal": {"kdf": KDF, "aead": AEAD, "salt": salt.hex(), "nonce": nonce.hex()}}


def unseal_archive(payload: bytes, password: str, seal: dict) -> bytes:
    """Recover the archive. Raises SealPasswordError on wrong password OR tampered payload."""
    key = _derive(password.encode("utf-8"), bytes.fromhex(seal["salt"]), seal.get("kdf"))
    try:
        return _decrypt(key, bytes.fromhex(seal["nonce"]), payload)
    except Exception as e:
        raise SealPasswordError("incorrect seal password or tampered payload (%s)" % type(e).__name__)


def derive_key_hex(password: str, seal: dict) -> str:
    """The derived key (hex) to REMEMBER (sealed under DPAPI by the caller). No password kept."""
    return _derive(password.encode("utf-8"), bytes.fromhex(seal["salt"]), seal.get("kdf")).hex()


def unseal_with_key_hex(payload: bytes, key_hex: str, seal: dict) -> bytes:
    """Unseal using a remembered derived key (no password needed). Raises on tamper/wrong key."""
    try:
        return _decrypt(bytes.fromhex(key_hex), bytes.fromhex(seal["nonce"]), payload)
    except Exception as e:
        raise SealPasswordError("remembered key failed (%s)" % type(e).__name__)


def _selftest() -> int:
    res = []
    def chk(n, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + n); assert ok, n
    if not available():
        print("  [skip] seal/unseal keystones (cryptography not importable here)")
        print("\n0 checks passed, 0 failed (crypto absent -> skipped)"); return 0
    import os as _os
    archive = b"PK\x03\x04" + _os.urandom(4000)
    sealed = seal_archive(archive, "hunter2")
    chk("sealed payload != plaintext (encrypted)", sealed["payload"] != archive and archive[8:64] not in sealed["payload"])
    chk("seal envelope carries kdf+salt+nonce (cleartext)", set(sealed["seal"]) >= {"kdf", "aead", "salt", "nonce"})
    chk("correct password unseals to the original archive", unseal_archive(sealed["payload"], "hunter2", sealed["seal"]) == archive)
    try:
        unseal_archive(sealed["payload"], "wrong-pw", sealed["seal"]); bad = False
    except SealPasswordError:
        bad = True
    chk("WRONG password -> SealPasswordError (no silent garbage)", bad)
    t = bytearray(sealed["payload"]); t[len(t) // 2] ^= 0x01
    try:
        unseal_archive(bytes(t), "hunter2", sealed["seal"]); bad2 = False
    except SealPasswordError:
        bad2 = True
    chk("TAMPERED payload -> SealPasswordError (AEAD auth)", bad2)
    kh = derive_key_hex("hunter2", sealed["seal"])
    chk("remembered derived key unseals without the password", unseal_with_key_hex(sealed["payload"], kh, sealed["seal"]) == archive)
    chk("new seals use the OWASP-2025 scrypt cost (N=2^17)", sealed["seal"]["kdf"]["n"] == 131072)
    # back-compat: a bundle sealed under DIFFERENT (older/cheaper) kdf params must STILL unseal,
    # because unseal reads the params from the bundle's own envelope (not the module default).
    oldseal = {"kdf": {"alg": "scrypt", "n": 16384, "r": 8, "p": 1, "dklen": 32}, "aead": AEAD,
               "salt": _os.urandom(16).hex(), "nonce": _os.urandom(12).hex()}
    okey = _derive(b"pw-old", bytes.fromhex(oldseal["salt"]), oldseal["kdf"])
    opayload = _encrypt(okey, bytes.fromhex(oldseal["nonce"]), archive)
    chk("bundle sealed under OLD kdf params still unseals (per-bundle params honored)",
        unseal_archive(opayload, "pw-old", oldseal) == archive)
    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("app_seal: available=%s; run --selftest" % available())

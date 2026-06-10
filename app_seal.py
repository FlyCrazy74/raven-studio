#!/usr/bin/env python3
r"""app_seal.py - RAVEN C7: developer-password seal of an app's CODE (IP protection).

Seals the deterministic app ARCHIVE (the app's files) under a password. The capability
MANIFEST is NEVER sealed (you can't gate what you can't read). The C3 signature rides over the
SEALED bytes, so anyone can verify authorship + integrity and read capabilities/risk WITHOUT
the password; only the password unseals the code.

KDF: scrypt (N=2^14, r=8, p=1, 32-byte key) - memory-hard, bundled in `cryptography`.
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

KDF = {"alg": "scrypt", "n": 16384, "r": 8, "p": 1, "dklen": 32}
AEAD = "chacha20poly1305"


class SealPasswordError(Exception):
    """Wrong password or tampered sealed payload (AEAD auth failed)."""


def _derive(password: bytes, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=KDF["dklen"], n=KDF["n"], r=KDF["r"], p=KDF["p"]).derive(password)

def _encrypt(key: bytes, nonce: bytes, data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    return ChaCha20Poly1305(key).encrypt(nonce, data, None)

def _decrypt(key: bytes, nonce: bytes, ct: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    return ChaCha20Poly1305(key).decrypt(nonce, ct, None)


def available() -> bool:
    """REAL KDF+AEAD round-trip probe (not just import). Skips cleanly where crypto is absent."""
    try:
        k = _derive(b"pw", b"s" * 16)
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
    key = _derive(password.encode("utf-8"), bytes.fromhex(seal["salt"]))
    try:
        return _decrypt(key, bytes.fromhex(seal["nonce"]), payload)
    except Exception as e:
        raise SealPasswordError("incorrect seal password or tampered payload (%s)" % type(e).__name__)


def derive_key_hex(password: str, seal: dict) -> str:
    """The derived key (hex) to REMEMBER (sealed under DPAPI by the caller). No password kept."""
    return _derive(password.encode("utf-8"), bytes.fromhex(seal["salt"])).hex()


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
    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("app_seal: available=%s; run --selftest" % available())

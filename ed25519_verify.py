#!/usr/bin/env python3
r"""ed25519_verify.py - RAVEN C7: pure-stdlib Ed25519 signature VERIFY (RFC 8032).

VERIFY ONLY - no key generation, no signing. This exists to solve the fetcher-ordering trap:
raven_fetch.py is pure stdlib and runs BEFORE libs/ (with `cryptography`) is fetched, so it
cannot use the bundled crypto to authenticate components.json. This well-bounded primitive lets
the fetcher verify the publisher's did:key signature over the slim trust root at fetch time,
using only hashlib (stdlib). Cross-validated against `cryptography` + an RFC 8032 test vector.

The classic reference reduction (slow but correct). Not constant-time - irrelevant for verify
of public data. Authorship verification only; integrity is still the SHA-256 pin.
"""
import hashlib

_p = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
def _inv(x): return pow(x, _p - 2, _p)
_d = (-121665 * _inv(121666)) % _p
_I = pow(2, (_p - 1) // 4, _p)

def _xrecover(y):
    xx = (y * y - 1) * _inv(_d * y * y + 1)
    x = pow(xx, (_p + 3) // 8, _p)
    if (x * x - xx) % _p != 0:
        x = (x * _I) % _p
    if x % 2 != 0:
        x = _p - x
    return x

_By = (4 * _inv(5)) % _p
_Bx = _xrecover(_By)
_B = [_Bx % _p, _By % _p]

def _edwards(P, Q):
    x1, y1 = P; x2, y2 = Q
    x3 = (x1 * y2 + x2 * y1) * _inv(1 + _d * x1 * x2 * y1 * y2)
    y3 = (y1 * y2 + x1 * x2) * _inv(1 - _d * x1 * x2 * y1 * y2)
    return [x3 % _p, y3 % _p]

def _scalarmult(P, e):
    if e == 0:
        return [0, 1]
    Q = _scalarmult(P, e // 2)
    Q = _edwards(Q, Q)
    if e & 1:
        Q = _edwards(Q, P)
    return Q

def _isoncurve(P):
    x, y = P
    return (-x * x + y * y - 1 - _d * x * x * y * y) % _p == 0

def _decodepoint(s):
    unclamped = int.from_bytes(s, "little")
    y = unclamped & ((1 << 255) - 1)
    x = _xrecover(y)
    if (x & 1) != ((unclamped >> 255) & 1):
        x = _p - x
    P = [x, y]
    if not _isoncurve(P):
        raise ValueError("point not on curve")
    return P

def verify(signature: bytes, message: bytes, public_key: bytes) -> bool:
    """True iff `signature` (64 bytes) is a valid Ed25519 signature of `message` by `public_key`
    (32 bytes). Any malformed input or bad signature returns False (never raises)."""
    try:
        if len(signature) != 64 or len(public_key) != 32:
            return False
        R = _decodepoint(signature[:32])
        A = _decodepoint(public_key)
        S = int.from_bytes(signature[32:], "little")
        if S >= _L:
            return False
        h = int.from_bytes(hashlib.sha512(signature[:32] + public_key + message).digest(), "little")
        return _scalarmult(_B, S) == _edwards(R, _scalarmult(A, h))
    except Exception:
        return False


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

def _b58decode(s):
    n = 0
    for c in s:
        n = n * 58 + _B58.index(c)
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(s) - len(s.lstrip("1"))) + body

def pubkey_from_did(did):
    """did:key:z<base58btc(0xED01 || pubkey)> -> 32-byte Ed25519 public key. Pure stdlib."""
    if not did.startswith("did:key:z"):
        raise ValueError("not a did:key")
    dec = _b58decode(did[len("did:key:z"):])
    if dec[:2] != b"\xed\x01":
        raise ValueError("not an ed25519 did:key")
    return dec[2:]


def _selftest() -> int:
    res = []
    def chk(n, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + n); assert ok, n
    # RFC 8032 Test 1 (empty message) - pure, needs no crypto lib
    pub = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig = bytes.fromhex("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
                        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
    chk("RFC 8032 vector 1 verifies", verify(sig, b"", pub) is True)
    bad = bytearray(sig); bad[10] ^= 0x01
    chk("flipped signature byte -> rejected", verify(bytes(bad), b"", pub) is False)
    chk("wrong message -> rejected", verify(sig, b"x", pub) is False)
    chk("malformed lengths -> False (no raise)", verify(b"short", b"m", pub) is False)
    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

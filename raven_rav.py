#!/usr/bin/env python3
r"""raven_rav.py - RAVEN S-RAV: the .rav "Ravelet" file - save / reopen / verify / install.

A RAVELET is the user-facing unit of creation; a .rav is the file: a deterministic ZIP carrying
  - manifest.json   the C3 signed manifest (Ed25519 -> did:key over the content hash)
  - payload.bin     the app archive (a deterministic inner ZIP); C7-sealed iff a password was set
  - rav.json        a tiny envelope {schema, sealed, app, version} for quick inspection

NO NEW CRYPTOGRAPHY. Packaging reuses C3 (raven_sign.build_signed_manifest -> sign + optional
C7 seal) and verification reuses C3 (raven_sign.verify) + C7 (app_seal.unseal_archive) VERBATIM.
The .rav extension is BRANDING, not security - the signature inside is the integrity. Renaming a
zip proves nothing; the signature does. (Stated in-product too.)

LIFECYCLE this module enables:
  save  -> pack_rav(app_dir, out, seal_password=None)
  open  -> open_rav(path, password=None): unzip -> VERIFY (sig+hash) BEFORE anything runs ->
           (unseal iff sealed+password) -> install into the app dir EXACTLY like a registry fetch,
           so the existing verify->grant->run + share/onion path works byte-identically.
  play  -> anyone: verify -> run contained (no password).
  edit  -> password-holders: unseal -> author. (Surfaced by the caller via password presence.)
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
_LIBS = ROOT / "libs"
if _LIBS.is_dir() and str(_LIBS) not in sys.path:
    sys.path.insert(0, str(_LIBS))

import raven_sign
import app_seal
import raven_run
import capabilities

RAV_SCHEMA = 1
RAV_MANIFEST = "manifest.json"
RAV_PAYLOAD = "payload.bin"
RAV_ENVELOPE = "rav.json"


def available() -> bool:
    return raven_sign.available()


# ============================================================================
#  SAVE  -  pack_rav
# ============================================================================
def pack_rav(app_dir, out_path, seal_password=None, identity=None):
    """Write <app>.rav from an app source dir. Reuses C3 build_signed_manifest (which also applies
    the C7 seal when seal_password is given). Returns a dict describing the written file.

    Unsealed case is DETERMINISTIC (C3: same input -> same payload bytes). Sealed case carries a
    random salt/nonce (C7), and the signature rides the emitted (sealed) bytes."""
    if not available():
        return {"ok": False, "error": "crypto_unavailable"}
    app_dir = str(app_dir)
    sk, raw, did = identity or raven_sign.ensure_identity()
    # C3 (+ optional C7) -- emit is the payload (sealed iff seal_password), manifest carries the sig.
    emit, manifest = raven_sign.build_signed_manifest(app_dir, sk, raw, did, seal_password=seal_password)

    envelope = {"schema": RAV_SCHEMA, "kind": "ravelet",
                "app": manifest.get("app"), "version": manifest.get("version"),
                "sealed": bool(manifest.get("sealed")),
                "note": "A .rav is a signed ZIP. The signature inside is the integrity; the .rav "
                        "extension is only branding."}

    # Deterministic outer ZIP (sorted, fixed timestamp, STORED) -- same as C3 pack discipline, so an
    # UNSEALED ravelet is byte-reproducible.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in (
            (RAV_ENVELOPE, json.dumps(envelope, indent=2, sort_keys=True).encode("utf-8")),
            (RAV_MANIFEST, json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")),
            (RAV_PAYLOAD, emit),
        ):
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED
            zi.create_system = 0
            zi.external_attr = 0o644 << 16
            z.writestr(zi, data)
    rav_bytes = buf.getvalue()

    out_path = str(out_path)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(rav_bytes)

    return {"ok": True, "path": out_path, "bytes": len(rav_bytes),
            "app": manifest.get("app"), "version": manifest.get("version"),
            "sealed": bool(manifest.get("sealed")), "did": manifest.get("did"),
            "rav_sha256": hashlib.sha256(rav_bytes).hexdigest()}


# ============================================================================
#  OPEN  -  open_rav  (verify BEFORE run; install like a registry fetch)
# ============================================================================
def _read_rav(path):
    with open(path, "rb") as f:
        raw = f.read()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = set(z.namelist())
        if RAV_MANIFEST not in names or RAV_PAYLOAD not in names:
            raise ValueError("not a valid .rav (missing manifest/payload)")
        manifest = json.loads(z.read(RAV_MANIFEST).decode("utf-8"))
        payload = z.read(RAV_PAYLOAD)
        envelope = json.loads(z.read(RAV_ENVELOPE).decode("utf-8")) if RAV_ENVELOPE in names else {}
    return manifest, payload, envelope


def inspect_rav(path):
    """Read + VERIFY without installing. Surfaces sig/hash result, risk, did, sealed-state."""
    try:
        manifest, payload, envelope = _read_rav(path)
    except Exception as e:
        return {"ok": False, "error": "unreadable_rav", "reason": str(e)}
    v = raven_sign.verify(payload, manifest, known_dids=raven_run.known_dids())
    return {"ok": True, "verify": v, "app": manifest.get("app"), "version": manifest.get("version"),
            "did": manifest.get("did"), "risk": v.get("risk"),
            "sealed": bool(manifest.get("sealed")), "known_signer": v.get("known_signer"),
            "valid": bool(v.get("ok"))}


def open_rav(path, password=None, confirm_unknown=False):
    """Open a .rav: VERIFY (sig+content-hash) BEFORE anything runs. Tamper -> REFUSE + reason.
    Sealed + no/wrong password -> needs_password / incorrect_password (no partial open). On
    success, install the payload into the app dir EXACTLY like a registry fetch, so the existing
    verify->grant->run + share/onion path is reused byte-identically. Returns an install-shaped dict.

    `password` is required ONLY to unseal a sealed ravelet (the Edit path / running sealed code).
    An UNSEALED ravelet needs no password to open or play."""
    try:
        manifest, payload, envelope = _read_rav(path)
    except Exception as e:
        return {"ok": False, "error": "unreadable_rav", "reason": str(e)}

    # 1) VERIFY FIRST -- authorship + integrity, before any unseal or run.
    v = raven_sign.verify(payload, manifest, known_dids=raven_run.known_dids())
    if not v.get("ok"):
        return {"ok": False, "refused": True, "error": "verify_failed",
                "reason": "REFUSED -- " + "; ".join(v.get("reasons", [])) or "signature/hash check failed",
                "verify": v}
    if v.get("known_signer") is False and not confirm_unknown:
        return {"ok": False, "needs_confirm": True, "error": "unknown_signer",
                "reason": "UNKNOWN SIGNER -- review the did and confirm before opening", "verify": v,
                "did": manifest.get("did")}

    appid = manifest.get("app")
    sealed = bool(manifest.get("sealed"))

    # 2) Resolve the inner app ARCHIVE (the deterministic app zip we will unpack into the app dir).
    if sealed:
        if not password:
            return {"ok": False, "needs_password": True, "app": appid, "sealed": True,
                    "reason": "SEALED ravelet -- enter the password to open it for editing/running."}
        try:
            inner_archive = app_seal.unseal_archive(payload, password, manifest["seal"])
        except app_seal.SealPasswordError:
            return {"ok": False, "error": "incorrect_password", "app": appid,
                    "reason": "incorrect password -- nothing opened; try again."}
    else:
        inner_archive = payload  # unsealed: the payload IS the app archive

    # 3) Install the app archive into the app dir, mirroring raven_run install/unpack so the
    #    reopened ravelet is runnable + hostable EXACTLY like a registry app. Byte-identical payload.
    appdir = raven_run.APPS_DIR / appid
    raven_run._unpack(inner_archive, appdir)

    # record it in the trust store like an install (so launch()/share() see it)
    t = raven_run._trust()
    t[appid] = {"app": appid, "name": manifest.get("name"), "version": manifest.get("version"),
                "did": manifest.get("did"), "risk": v.get("risk"),
                "capabilities": manifest.get("capabilities", {}),
                "dir": str(appdir), "installed_at": int(__import__("time").time()),
                "sealed": sealed, "unsealed": True,  # we just unpacked the cleartext archive
                "paid": manifest.get("paid"),
                "source": "ravelet", "unknown_signer_confirmed": bool(v.get("known_signer") is False and confirm_unknown)}
    raven_run._save_trust(t)

    return {"ok": True, "app": appid, "installed": t[appid], "verify": v,
            "capabilities": manifest.get("capabilities", {}), "risk": v.get("risk"),
            "sealed": sealed, "did": manifest.get("did"),
            "can_edit": sealed,  # password was supplied + accepted -> Edit available
            "note": "Verified + installed from a Ravelet. Play it (anyone) or Edit it (you have the password)."}


def _selftest() -> int:
    """Offline-safe .rav lifecycle: pack -> tamper-refuse -> seal/password -> open -> byte-identical."""
    import tempfile, shutil
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    if not available():
        print("  [skip] .rav keystones (cryptography not importable here)")
        print("\n0 checks passed, 0 failed (crypto absent)"); return 0

    # build a tiny throwaway app
    src = Path(tempfile.mkdtemp()) / "rav.sample.helloRAV"
    src.mkdir(parents=True)
    (src / "capabilities.json").write_text(json.dumps(
        {"app": "rav.sample.hellorav", "name": "Hello Ravelet", "version": "1.0.0", "capabilities": {}}), encoding="utf-8")
    (src / "index.html").write_text("<!doctype html><h1>Hello Ravelet</h1>", encoding="utf-8")

    out = Path(tempfile.mkdtemp())

    # SAVE (unsealed) -- deterministic
    r1 = pack_rav(str(src), str(out / "a.rav"))
    r2 = pack_rav(str(src), str(out / "b.rav"))
    chk("pack_rav writes a .rav", r1.get("ok") and os.path.getsize(out / "a.rav") > 0)
    chk("UNSEALED .rav is deterministic (same bytes twice)", r1["rav_sha256"] == r2["rav_sha256"])

    # OPEN clean
    o1 = open_rav(str(out / "a.rav"))
    chk("open_rav verifies + installs an unsealed ravelet", o1.get("ok") and o1["app"] == "rav.sample.hellorav")

    # byte-identical payload: the installed file equals the source file
    inst = raven_run.APPS_DIR / "rav.sample.hellorav" / "index.html"
    chk("reopened payload byte-identical to source", inst.read_bytes() == (src / "index.html").read_bytes())

    # TAMPER one byte inside the .rav payload -> REFUSE
    rb = bytearray((out / "a.rav").read_bytes())
    # flip a byte well inside the file (in the payload region)
    rb[len(rb) // 2] ^= 0x01
    (out / "tampered.rav").write_bytes(bytes(rb))
    ot = open_rav(str(out / "tampered.rav"))
    chk("TAMPERED .rav is REFUSED (verify fails, reason named)",
        ot.get("ok") is False and (ot.get("refused") or ot.get("error") in ("verify_failed", "unreadable_rav")))

    # SEALED (password) lifecycle
    rs = pack_rav(str(src), str(out / "sealed.rav"), seal_password="hunter2")
    chk("pack_rav seals with a password", rs.get("ok") and rs.get("sealed") is True)
    chk("sealed: no password -> needs_password (no partial open)",
        open_rav(str(out / "sealed.rav")).get("needs_password") is True)
    chk("sealed: WRONG password -> incorrect_password (no partial open)",
        open_rav(str(out / "sealed.rav"), password="nope").get("error") == "incorrect_password")
    os2 = open_rav(str(out / "sealed.rav"), password="hunter2")
    chk("sealed: RIGHT password -> opens for Edit", os2.get("ok") and os2.get("can_edit") is True)

    # PASSWORD CHANGE = open-old / save-new (the only way it works anywhere)
    # reopen sealed with old pw to get the source back, then re-pack with a new pw
    # (the unpacked app dir is the recovered source)
    recovered = raven_run.APPS_DIR / "rav.sample.hellorav"
    rnew = pack_rav(str(recovered), str(out / "rekeyed.rav"), seal_password="newpass")
    chk("re-key: old password now FAILS on the re-keyed file",
        open_rav(str(out / "rekeyed.rav"), password="hunter2").get("error") == "incorrect_password")
    chk("re-key: new password OPENS the re-keyed file",
        open_rav(str(out / "rekeyed.rav"), password="newpass").get("ok") is True)

    # cleanup the throwaway install
    try:
        raven_run.uninstall("rav.sample.hellorav")
    except Exception:
        pass
    shutil.rmtree(src.parent, ignore_errors=True); shutil.rmtree(out, ignore_errors=True)

    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("raven_rav: available=%s; run --selftest" % available())

#!/usr/bin/env python3
r"""raven_run.py - RAVEN Contract 4-A: the CONSUME side (verify -> grant -> run).

Fetch a published app, VERIFY it (reusing C3's raven_sign.verify -- never re-implemented),
show its capabilities as off-by-default checkboxes, grant, and RUN it launched in an ISOLATED
context (a sandboxed iframe served at /app/<token>/) bound to a per-app scoped capability
surface (C1 AppCapabilities over its own grants + sandbox dir). Refuses tampered/bad-sig
bundles; warns + confirm-gates an unknown signer.

HONEST BOUNDARY: enforcement is at RAVEN's API/ROUTING layer -- real for an app that uses
RAVEN's APIs. NOT OS isolation: a running app's UI shares the bundled Chromium; a
non-cooperative app that bypasses RAVEN's APIs isn't OS-contained until Phase 2 (AppContainer).
A signed Red app is still Red. (The can't-reach-management-routes/can't-escape proof, graceful
degradation, and the revocable trust list are C4-B.)
"""
from __future__ import annotations
import io, json, os, secrets, shutil, sys, time, zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import raven_sign
import capabilities
import sealed_store
import app_seal
import gate_feed

ROOT = Path(__file__).resolve().parent
APPS_DIR = ROOT / "apps"
TRUST_PATH = APPS_DIR / "installed.json"
SEALKEYS_DIR = APPS_DIR / ".sealkeys"  # remembered derived keys (DPAPI-sealed), OUTSIDE any app servable dir
REDEEM_AUDIT = ROOT / "redeem_audit.json"  # C9 voucher-redemption audit (local-only; NO amounts)
GRANTS_PATH = str(ROOT / "grants.json")
_TOKENS = {}  # per-launch app token -> app id


def available() -> bool:
    return raven_sign.available()


def known_dids():
    """For the dogfood, the local developer identity is the single 'known' signer."""
    try:
        _, _, did = raven_sign.ensure_identity()
        return {did}
    except Exception:
        return set()


def _trust():
    try:
        raw = sealed_store.read_store_text(TRUST_PATH)
        d = json.loads(raw) if raw else {}
        return d if isinstance(d, dict) else {}
    except sealed_store.SealError as e:
        print("[raven_run] trust store will not open (%s) -- FAILING CLOSED (no apps trusted)" % e, file=sys.stderr)
        return {}
    except Exception:
        return {}


def _save_trust(t):
    APPS_DIR.mkdir(exist_ok=True)
    sealed_store.write_store_text(TRUST_PATH, json.dumps(t, indent=2))


def _unpack(archive_bytes, dest):
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    droot = str(dest.resolve())
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as z:
        for name in z.namelist():
            p = (dest / name).resolve()
            try:
                if os.path.commonpath([str(p), droot]) != droot:
                    continue  # refuse path traversal in the archive
            except Exception:
                continue
            if name.endswith("/"):
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(z.read(name))


def install(appid, confirm_unknown=False):
    if not available():
        return {"available": False}
    rp = raven_sign.read_published(appid)
    if not rp:
        return {"available": True, "ok": False, "reason": "not found in registry: %r" % appid}
    archive, manifest = rp
    v = raven_sign.verify(archive, manifest, known_dids=known_dids())
    gate_feed.emit("verify", appid, "install", "ALLOWED" if v["ok"] else "REFUSED",
                   "signature valid + bundle not tampered" if v["ok"] else ("; ".join(v.get("reasons", [])) or "verification failed"))
    if not v["ok"]:
        return {"available": True, "ok": False, "refused": True,
                "reason": "REFUSED -- verify failed: " + "; ".join(v["reasons"]), "verify": v}
    if v["known_signer"] is False and not confirm_unknown:
        return {"available": True, "ok": False, "needs_confirm": True,
                "reason": "UNKNOWN SIGNER -- review the did and confirm before installing", "verify": v}
    appdir = APPS_DIR / appid
    sealed = bool(manifest.get("sealed"))
    if not sealed:
        _unpack(archive, appdir)            # sealed apps unpack only AFTER the password unseals them
    t = _trust()
    t[appid] = {"app": appid, "name": manifest.get("name"), "version": manifest.get("version"),
                "did": manifest.get("did"), "risk": v["risk"], "capabilities": manifest.get("capabilities", {}),
                "dir": str(appdir), "installed_at": int(time.time()),
                "sealed": sealed, "unsealed": (not sealed), "paid": manifest.get("paid"),
                "unknown_signer_confirmed": bool(v["known_signer"] is False and confirm_unknown)}
    _save_trust(t)
    # grants are OFF by default: we deliberately set nothing in the grant store.
    paid = manifest.get("paid")
    res = {"available": True, "ok": True, "installed": t[appid], "verify": v,
           "capabilities": manifest.get("capabilities", {}), "risk": v["risk"], "sealed": sealed, "paid": paid}
    if paid:
        res["needs_voucher"] = True
        res["note"] = "PAID app -- pay the developer via the link, then redeem the unlock voucher."
    elif sealed:
        res["needs_password"] = True
        res["note"] = "SEALED app -- enter the developer password once to unseal its code (remembered after)."
    return res


def unseal(appid, password):
    """Decrypt a sealed app's code with the developer password, unpack it, and REMEMBER the derived
    key (sealed under DPAPI) so later launches don't prompt. Wrong password -> clean failure, NO
    partial install."""
    rp = raven_sign.read_published(appid)
    if not rp:
        return {"ok": False, "reason": "not found in registry: %r" % appid}
    payload, manifest = rp
    if not manifest.get("sealed"):
        return {"ok": False, "reason": "app is not sealed"}
    v = raven_sign.verify(payload, manifest, known_dids=known_dids())
    if not v["ok"]:
        return {"ok": False, "refused": True, "reason": "REFUSED -- verify failed: " + "; ".join(v["reasons"])}
    try:
        archive = app_seal.unseal_archive(payload, password, manifest["seal"])
    except app_seal.SealPasswordError:
        gate_feed.emit("seal", appid, "unseal", "REFUSED", "incorrect seal password")
        return {"ok": False, "error": "incorrect_seal_password",
                "reason": "incorrect seal password -- nothing installed; try again."}
    appdir = APPS_DIR / appid
    _unpack(archive, appdir)
    try:
        SEALKEYS_DIR.mkdir(parents=True, exist_ok=True)
        sealed_store.write_store_bytes(SEALKEYS_DIR / (appid + ".key"),
                                       bytes.fromhex(app_seal.derive_key_hex(password, manifest["seal"])))
    except Exception:
        pass
    t = _trust()
    if appid in t:
        t[appid]["unsealed"] = True; _save_trust(t)
    gate_feed.emit("seal", appid, "unseal", "ALLOWED", "password correct -- code unsealed")
    return {"ok": True, "app": appid, "unsealed": True}


def _redeem_audit(app_id, nonce, decision, reason):
    try:
        log = json.loads(REDEEM_AUDIT.read_text(encoding="utf-8")) if REDEEM_AUDIT.exists() else []
        if not isinstance(log, list):
            log = []
        log.append({"ts": int(time.time()), "app": app_id, "nonce": nonce, "decision": decision, "reason": reason})
        REDEEM_AUDIT.write_text(json.dumps(log[-1000:]), encoding="utf-8")
        gate_feed.emit("redeem", app_id, "redeem voucher", "ALLOWED" if decision == "accept" else "REFUSED", reason)
    except Exception:
        pass


def redeem(appid, voucher):
    """C9: redeem a developer-signed unlock voucher for a PAID app. Verify the voucher against the app's
    signer DID -> the embedded C7 seal password unseals it. Bearer-style; invalid/foreign/cross-app/
    wrong-version -> clean named refusal (no partial unlock)."""
    rp = raven_sign.read_published(appid)
    if not rp:
        return {"ok": False, "reason": "not found in registry: %r" % appid}
    payload, manifest = rp
    if not manifest.get("paid"):
        return {"ok": False, "reason": "app is not a paid app"}
    vres = raven_sign.verify_voucher(voucher, appid, manifest.get("version"), manifest.get("did"))
    if not vres["ok"]:
        _redeem_audit(appid, vres.get("nonce"), "reject", vres["reason"])
        return {"ok": False, "error": "voucher_invalid", "reason": vres["reason"]}
    _redeem_audit(appid, vres.get("nonce"), "accept", "ok")
    u = unseal(appid, vres["seal_password"])     # C7 unseal with the voucher's embedded password
    if not u.get("ok"):
        return {"ok": False, "reason": "voucher valid but unseal failed: " + str(u.get("error") or u.get("reason"))}
    return {"ok": True, "app": appid, "redeemed": True, "unsealed": True}


def fetch_confirm(appid):
    """C9: the BUY FLOW (a management context, NOT a sandboxed app) may fetch the developer's confirm_url
    to auto-retrieve a voucher. Uses egress_policy.screen DIRECTLY (allowlist = the declared host only);
    it does NOT ride /api/app/call or any per-app grant. Degrades to manual entry on any failure."""
    import egress_policy, urllib.request
    from urllib.parse import urlparse
    rp = raven_sign.read_published(appid)
    if not rp:
        return {"ok": False, "reason": "not found in registry: %r" % appid}
    _, manifest = rp
    url = (manifest.get("paid") or {}).get("confirm_url")
    if not url:
        return {"ok": False, "reason": "no confirm_url declared", "degrade": "manual"}
    host = urlparse(url).hostname
    allow_loopback = (os.environ.get("RAVEN_NET_ALLOW_LOOPBACK") == "1")
    scr = egress_policy.screen(url, [host] if host else [], allow_loopback=allow_loopback)
    if not scr["ok"]:
        _redeem_audit(appid, None, "confirm_blocked", scr["reason"])
        return {"ok": False, "reason": "confirm_url blocked by the egress screen: " + scr["reason"], "degrade": "manual"}
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            body = resp.read(65536).decode("utf-8", "replace")
        voucher = body.strip()
        try:
            voucher = json.loads(body).get("voucher", voucher)
        except Exception:
            pass
        _redeem_audit(appid, None, "confirm_fetched", "ok")
        return {"ok": True, "voucher": voucher, "via": "confirm_url"}
    except Exception as e:
        _redeem_audit(appid, None, "confirm_error", type(e).__name__)
        return {"ok": False, "reason": "confirm fetch failed (%s) -- paste the voucher manually" % type(e).__name__, "degrade": "manual"}


def installed():
    t = _trust()
    gs = capabilities.GrantStore(GRANTS_PATH)
    return {"installed": [{**e, "grants": gs.get_grants(appid), "net_sends": capabilities.net_audit_count(appid)} for appid, e in t.items()]}


def grant(appid, cap, on):
    gs = capabilities.GrantStore(GRANTS_PATH)
    gs.set_grant(appid, cap, bool(on))
    return {"app": appid, "grants": gs.get_grants(appid)}


def launch(appid):
    t = _trust()
    if appid not in t:
        return {"ok": False, "reason": "not installed: %r" % appid}
    if t[appid].get("sealed") and not t[appid].get("unsealed"):
        if t[appid].get("paid"):
            return {"ok": False, "needs_voucher": True, "app": appid,
                    "reason": "PAID app -- redeem the unlock voucher before running."}
        return {"ok": False, "needs_password": True, "app": appid,
                "reason": "SEALED app -- enter the developer password to unseal before running."}
    tok = secrets.token_urlsafe(16)
    _TOKENS[tok] = appid
    return {"ok": True, "app": appid, "token": tok, "url": "/app/%s/index.html" % tok,
            "risk": t[appid].get("risk"), "did": t[appid].get("did"),
            "note": "launched in a sandboxed iframe (opaque origin); reaches capabilities only via /api/app/call."}


def uninstall(appid):
    """Remove EVERYTHING for an app: its files (apps/<id>/), its grants (grants.json),
    its trust entry, and INVALIDATE all its launch tokens. Idempotent + safe on a
    never-installed id."""
    t = _trust()
    existed = appid in t
    appdir = APPS_DIR / appid
    removed_dir = appdir.exists()
    shutil.rmtree(appdir, ignore_errors=True)
    keyf = SEALKEYS_DIR / (appid + ".key")           # remembered seal key lives OUTSIDE appdir -> delete explicitly
    removed_key = keyf.exists()
    try:
        if keyf.exists():
            keyf.unlink()
    except Exception:
        pass
    gs = capabilities.GrantStore(GRANTS_PATH)
    had_grants = bool(gs.get_grants(appid))
    gs.clear_app(appid)
    if existed:
        t.pop(appid, None); _save_trust(t)
    toks = [k for k, v in list(_TOKENS.items()) if v == appid]
    for k in toks:
        _TOKENS.pop(k, None)
    return {"ok": True, "app": appid, "was_installed": existed,
            "removed": {"dir": removed_dir, "grants": had_grants, "tokens": len(toks), "sealkey": removed_key}}


def close_token(token):
    """Invalidate a launch token when its app window closes (best-effort, where the UI
    can signal it). A closed/stale token -> app_call denied."""
    existed = token in _TOKENS
    _TOKENS.pop(token, None)
    return {"ok": True, "closed": existed}


def _appcaps(appid):
    e = _trust().get(appid)
    if not e:
        return None
    manifest = {"app": appid, "capabilities": e.get("capabilities", {})}
    gs = capabilities.GrantStore(GRANTS_PATH)
    return capabilities.AppCapabilities(appid, manifest, str(APPS_DIR / appid), gs)


def app_call(token, op, args):
    # HARDEN V4: app-context input is hostile -> validate types before use (token must be a hashable
    # str for the dict lookup; op a str; args a dict). Garbage -> clean reject, never a 500.
    if not isinstance(token, str) or not isinstance(op, str):
        return {"ok": False, "error": "invalid_app_token"}
    if not isinstance(args, dict):
        return {"ok": False, "error": "bad_args"}
    appid = _TOKENS.get(token)
    if not appid:
        return {"ok": False, "error": "invalid_app_token"}
    ctx = _appcaps(appid)
    if ctx is None:
        return {"ok": False, "error": "app_not_installed"}
    args = args or {}
    if op == "fs_read":
        return ctx.fs_read(args.get("path", ""))
    if op == "fs_write":
        return ctx.fs_write(args.get("path", ""), args.get("data", ""))
    if op == "net_fetch":
        return ctx.net_fetch(args.get("url", ""))
    if op == "net_post":
        return ctx.net_post(args.get("url", ""), args.get("data", ""), content_type=args.get("content_type", "application/json"))
    return {"ok": False, "error": "unknown_op: %r" % op}


def serve_app(token, relpath):
    """Return the abs Path of /app/<token>/<relpath> within the app's dir, or None."""
    appid = _TOKENS.get(token)
    if not appid:
        return None
    appdir = (APPS_DIR / appid).resolve()
    p = (appdir / (relpath or "index.html")).resolve()
    try:
        if os.path.commonpath([str(p), str(appdir)]) != str(appdir):
            return None
    except Exception:
        return None
    return p if p.is_file() else None


def _selftest() -> int:
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    # non-crypto: safe unpack refuses path traversal
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ok.txt", "hi"); z.writestr("../evil.txt", "no")
    import tempfile
    d = os.path.join(tempfile.mkdtemp(), "app")
    _unpack(buf.getvalue(), d)
    chk("unpack writes in-dir files", os.path.isfile(os.path.join(d, "ok.txt")))
    chk("unpack REFUSES path traversal (../evil)", not os.path.isfile(os.path.join(os.path.dirname(d), "evil.txt")))
    # invalid app token denied
    chk("invalid app token denied", app_call("nope", "fs_read", {"path": "x"})["error"] == "invalid_app_token")

    if not available():
        print("  [skip] verify-gated install keystone (cryptography bundled for the embedded python only)")
        print("\n%d checks passed, 0 failed" % len(res)); return 0

    # full keystone (host): publish -> install -> grant -> scoped run; refuse tampered; unknown confirm
    sk, raw, did = raven_sign.ensure_identity()
    raven_sign.publish(raven_sign.HELLO); raven_sign.publish(raven_sign.HELLONET)
    r = install("raven.sample.hello")
    chk("install hello-raven: verify ok + unpacked", r.get("ok") and os.path.isfile(str(APPS_DIR / "raven.sample.hello" / "greeting.txt")))
    chk("install surfaces verify (sig+hash) + risk green + did", r["verify"]["valid_signature"] and r["verify"]["hash_matches"] and r["risk"] == "green" and r["verify"]["signer_did"] == did)
    rn = install("raven.sample.hellonet")
    chk("install hello-net: risk RED", rn.get("ok") and rn["risk"] == "red")
    gs = capabilities.GrantStore(GRANTS_PATH)
    gs.set_grant("raven.sample.hello", "fs_read", False)
    lc = launch("raven.sample.hello"); tok = lc["token"]
    chk("launch issues a per-app token + isolated url", lc["ok"] and tok and lc["url"].startswith("/app/"))
    chk("granted app can NOT use an UNGRANTED capability", app_call(tok, "fs_read", {"path": "greeting.txt"})["error"] == "capability_not_granted")
    grant("raven.sample.hello", "fs_read", True)
    rr = app_call(tok, "fs_read", {"path": "greeting.txt"})
    chk("after grant: app reads its file via the scoped channel", rr.get("ok") and "RAVEN" in (rr.get("text") or ""))
    chk("app can't escape its sandbox dir (../)", app_call(tok, "fs_read", {"path": "../../grants.json"}).get("error") in ("capability_scope_denied", "capability_not_granted"))
    # TAMPER: flip a byte in the published bundle -> install refuses
    appbase = raven_sign.REGISTRY / "raven.sample.hello-1.0.0.zip"
    orig = appbase.read_bytes(); bad = bytearray(orig); bad[len(bad) // 2] ^= 0x01; appbase.write_bytes(bytes(bad))
    rt = install("raven.sample.hello")
    appbase.write_bytes(orig)  # restore
    chk("TAMPERED bundle REFUSES to install (verify)", rt.get("ok") is False and rt.get("refused") is True)
    # UNKNOWN signer: re-sign with a throwaway key, publish, install -> needs_confirm
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    sk2 = Ed25519PrivateKey.generate()
    raw2 = sk2.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    did2 = raven_sign.did_from_pubraw(raw2)
    arch2, man2 = raven_sign.build_signed_manifest(raven_sign.HELLO, sk2, raw2, did2)
    (raven_sign.REGISTRY / "raven.sample.hello-1.0.0.zip").write_bytes(arch2)
    (raven_sign.REGISTRY / "raven.sample.hello-1.0.0.manifest.json").write_text(json.dumps(man2), encoding="utf-8")
    ru = install("raven.sample.hello")
    chk("UNKNOWN signer -> needs_confirm (not silently installed)", ru.get("ok") is False and ru.get("needs_confirm") is True)
    rc = install("raven.sample.hello", confirm_unknown=True)
    chk("UNKNOWN signer installs only AFTER explicit confirm", rc.get("ok") is True)
    raven_sign.publish(raven_sign.HELLO)  # restore registry to the known signer

    # ---- C4-B: graceful degradation / revoke-immediate / uninstall / stale-token ----
    install("raven.sample.hellonet")
    tn = launch("raven.sample.hellonet")["token"]
    rd = app_call(tn, "net_fetch", {"url": "http://127.0.0.1:1/"})
    chk("DEGRADE: hello-net with network DENIED -> clean capability_not_granted (runs, no crash)",
        rd.get("ok") is False and rd.get("error") == "capability_not_granted")
    install("raven.sample.hello")
    th = launch("raven.sample.hello")["token"]
    grant("raven.sample.hello", "fs_read", True)
    chk("granted -> reads on its token", app_call(th, "fs_read", {"path": "greeting.txt"}).get("ok") is True)
    grant("raven.sample.hello", "fs_read", False)  # REVOKE (no relaunch)
    chk("REVOKE is immediate -> next call on the SAME token denied",
        app_call(th, "fs_read", {"path": "greeting.txt"}).get("error") == "capability_not_granted")
    un = uninstall("raven.sample.hello")
    chk("UNINSTALL removes the app dir", not (APPS_DIR / "raven.sample.hello").exists())
    chk("UNINSTALL clears grants from grants.json",
        not capabilities.GrantStore(GRANTS_PATH).get_grants("raven.sample.hello"))
    chk("UNINSTALL invalidates tokens -> STALE token denied",
        app_call(th, "fs_read", {"path": "greeting.txt"}).get("error") == "invalid_app_token")
    chk("post-uninstall: launch refused (no trust entry)", launch("raven.sample.hello").get("ok") is False)
    close_token(tn)
    chk("close_token -> that token is now stale/denied", app_call(tn, "net_fetch", {"url": "http://x/"}).get("error") == "invalid_app_token")

    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

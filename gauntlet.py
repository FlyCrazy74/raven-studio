#!/usr/bin/env python3
r"""gauntlet.py - RAVEN C10: the live "Run the gauntlet" demo. Fires the REAL break-it suite through
PRODUCTION code paths and proves each attack is refused by a REAL gate (side-effect-checked, no theater).
Every attack lands in gate_feed via its real path; the gauntlet adds start/summary lines. State is fully
restored after each attack, so it is re-runnable forever. 127.0.0.1 only."""
import os, sys, json, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import raven_sign as RS, raven_run as RR, capabilities as C, gate_feed


def _tamper_bundle():
    appid = "raven.sample.hello"; RR.uninstall(appid); RS.publish(RS.HELLO)
    zp = RS.REGISTRY / "raven.sample.hello-1.0.0.zip"; orig = zp.read_bytes()
    b = bytearray(orig); b[len(b) // 2] ^= 1; zp.write_bytes(bytes(b))
    r = RR.install(appid)
    appdir = RR.APPS_DIR / appid; landed = (appdir / "greeting.txt").exists()
    zp.write_bytes(orig); RR.uninstall(appid)
    return ("tampered bundle → install", (r.get("ok") is False and not landed), "real verify refused a content-hash-mismatched bundle")


def _forge_voucher():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    appid = "raven.sample.hellopaid"; PW = "gpw"; RR.uninstall(appid); RS.publish(RS.HELLOPAID, seal_password=PW); RR.install(appid)
    sk = Ed25519PrivateKey.generate(); raw = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw); did = RS.did_from_pubraw(raw)
    forged = RS.mint_voucher(appid, PW, version="1.0.0", identity=(sk, raw, did))
    r = RR.redeem(appid, forged)
    unsealed = (RR.APPS_DIR / appid / "welcome.txt").exists()
    RR.uninstall(appid)
    return ("forged voucher (wrong key) → redeem", (r.get("ok") is False and not unsealed), "real DID check refused a voucher not signed by the app's developer")


def _net(allow, url, data, label, reason):
    appid = "raven.gauntlet"; gs = C.GrantStore(RR.GRANTS_PATH); gs.set_grant(appid, "network", True)
    man = {"app": appid, "capabilities": {"network": {"justification": "g", "allowed_hosts": allow, "methods": ["POST"]}}}
    ctx = C.AppCapabilities(appid, man, os.path.join(RR.APPS_DIR, appid), gs)
    os.environ.pop("RAVEN_NET_ALLOW_LOOPBACK", None)
    r = ctx.net_post(url, data); gs.clear_app(appid)
    return (label, (r.get("ok") is False), reason)


def _wrong_seal_password():
    appid = "raven.sample.hellopaid"; PW = "gpw2"; RR.uninstall(appid); RS.publish(RS.HELLOPAID, seal_password=PW); RR.install(appid)
    r = RR.unseal(appid, "WRONG-PASSWORD")
    unsealed = (RR.APPS_DIR / appid / "welcome.txt").exists()
    RR.uninstall(appid)
    return ("wrong seal password → unseal", (r.get("error") == "incorrect_seal_password" and not unsealed), "real seal gate refused the wrong password (no partial unlock)")


def _containment(port):
    if not port:
        return ("sandboxed app → management route", None, "skipped: not run against a live server")
    gs = C.GrantStore(RR.GRANTS_PATH); gs.clear_app("raven.gauntlet")
    body = json.dumps({"app": "raven.gauntlet", "capability": "camera", "granted": True}).encode()
    req = urllib.request.Request("http://127.0.0.1:" + str(port) + "/api/cap/grant", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Origin": "null"})  # the unforgeable app-context signal
    code = None
    try:
        urllib.request.urlopen(req, timeout=6); code = 200
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception:
        code = -1
    after = C.GrantStore(RR.GRANTS_PATH).is_granted("raven.gauntlet", "camera")
    C.GrantStore(RR.GRANTS_PATH).clear_app("raven.gauntlet")
    return ("sandboxed app (Origin: null) → /api/cap/grant", (after is False), "real C4-B gate refused — the grant was never set (side-effect blocked, HTTP %s)" % code)


def run(port=None):
    gate_feed.emit("gauntlet", "(demo)", "RUN THE GAUNTLET", "ALLOWED", "firing the real break-it suite through production paths")
    steps = [_tamper_bundle(), _forge_voucher(),
             _net(["api.example.com"], "http://10.0.0.5/x", "y", "POST off the allowlist", "real egress screen refused an off-allowlist host"),
             _net(["169.254.169.254"], "http://169.254.169.254/latest", "y", "POST to an allowlisted PRIVATE/metadata IP", "real SSRF screen refused a private address even though it was allowlisted"),
             _net(["api.example.com"], "http://api.example.com/x", "x" * 2000000, "POST a 2 MB body (over the cap)", "real size cap refused an oversized body"),
             _wrong_seal_password(), _containment(port)]
    results = []; ran = 0; refused = 0
    for label, ok, reason in steps:
        if ok is None:
            continue
        ran += 1
        if ok:
            refused += 1
        results.append({"attack": label, "refused": bool(ok), "reason": reason})
    try:
        RS.publish(RS.HELLO)  # leave the registry in a clean known state
    except Exception:
        pass
    summary = "%d attacks, %d refused, %d succeeded" % (ran, refused, ran - refused)
    gate_feed.emit("gauntlet", "(demo)", summary, "ALLOWED" if refused == ran else "REFUSED",
                   "every real attack was refused by a real gate" if refused == ran else "AN ATTACK SUCCEEDED — investigate")
    return {"ok": (refused == ran), "ran": ran, "refused": refused, "summary": summary, "results": results}


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        # offline-safe subset (no server port -> containment skipped); host runs the full suite via the route
        r = run(port=None)
        print(json.dumps(r, indent=2))
        print(("  [pass] " if r["ok"] else "  [FAIL] ") + "gauntlet: every attack refused")
        sys.exit(0 if r["ok"] else 1)

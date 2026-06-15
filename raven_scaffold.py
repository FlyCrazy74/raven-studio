#!/usr/bin/env python3
r"""raven_scaffold.py - NEW-RAVELET-STD: create a new ravelet from the canonical gate-green
server-backed template.

Every new ravelet starts from the PROVEN server stack (real HTML frontend + loopback Python backend,
`network` + `process` declared, relative-path fetch so it gates green) instead of an empty folder.

It copies templates/ravelet-server/ into a staging dir, rewrites the `app` id + display name in
capabilities.json to a fresh unique id, then registers it via the EXACT .rav install path
(raven_rav.pack_rav -> raven_rav.open_rav): signed (Ed25519/did:key), verified (sig+hash), unpacked
into apps/<newid>/, and recorded in the trust store -- byte-identical to any normal install. NO new
gate, NO new hosting surface, NO new crypto. Capabilities stay OFF by default (install grants nothing).

Stdlib + existing modules only.
"""
from __future__ import annotations
import json, os, re, secrets, shutil, sys, tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_LIBS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "libs")
if os.path.isdir(_LIBS) and _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

import raven_run, raven_sign

ROOT = Path(__file__).resolve().parent
TEMPLATE_DIR = ROOT / "templates" / "ravelet-server"   # the single authoritative START-HERE template
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")   # same shape raven_sign enforces


def template_ok() -> bool:
    return all((TEMPLATE_DIR / f).is_file() for f in ("capabilities.json", "index.html", "served_app.py"))


def _new_id() -> str:
    """A fresh unique app id that does not collide with any installed app or existing folder."""
    try:
        t = raven_run._trust()
    except Exception:
        t = {}
    for _ in range(64):
        cand = "raven.new." + secrets.token_hex(4)
        if cand not in t and not (raven_run.APPS_DIR / cand).exists():
            return cand
    return "raven.new." + secrets.token_hex(8)


def new_ravelet(name=None):
    """Create + register a new gate-green server-backed ravelet from the canonical template.
    Returns {ok, app, name, risk, from_template} or {ok:False, error, detail}."""
    if not template_ok():
        return {"ok": False, "error": "template_missing", "detail": str(TEMPLATE_DIR)}
    if not raven_sign.available():
        return {"ok": False, "error": "crypto_unavailable",
                "detail": "signing/verify needs the bundled cryptography (run inside Studio)."}
    appid = _new_id()
    disp = re.sub(r"[\x00-\x1f]", "", str(name or "")).strip()[:80] or ("New Ravelet " + appid.split(".")[-1])
    staging = Path(tempfile.mkdtemp(prefix="ravnew_"))
    try:
        src = staging / appid
        shutil.copytree(TEMPLATE_DIR, src)
        # never ship template bookkeeping / bytecode
        for junk in list(src.rglob("__pycache__")):
            shutil.rmtree(junk, ignore_errors=True)
        marker = src / "_CANONICAL_TEMPLATE.md"
        if marker.exists():
            marker.unlink()
        # rewrite identity in the manifest -> fresh unique id + display name (no template-id collision)
        capf = src / "capabilities.json"
        man = json.loads(capf.read_text(encoding="utf-8"))
        man["app"] = appid
        man["name"] = disp
        if not man.get("version"):
            man["version"] = "1.0.0"
        capf.write_text(json.dumps(man, indent=2) + "\n", encoding="utf-8")
        # register via the SAME path a real .rav install uses: sign -> verify -> unpack -> trust
        import raven_rav
        rav_path = str(staging / (appid + ".rav"))
        pk = raven_rav.pack_rav(str(src), rav_path)
        if not pk.get("ok"):
            return {"ok": False, "error": "pack_failed", "detail": pk}
        op = raven_rav.open_rav(rav_path)
        if not op.get("ok"):
            return {"ok": False, "error": "install_failed", "detail": op}
        return {"ok": True, "app": appid, "name": disp, "risk": op.get("risk"),
                "from_template": "templates/ravelet-server",
                "note": "Created from the canonical server template. Capabilities are OFF by default "
                        "(grant process+network to run the backend). Open in the editor and Save to gate."}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _selftest() -> int:
    n = 0
    def chk(c, l):
        nonlocal n
        assert c, "FAIL: " + l
        n += 1; print("  [pass] " + l)
    chk(template_ok(), "canonical template present (capabilities.json + index.html + served_app.py)")
    man = json.loads((TEMPLATE_DIR / "capabilities.json").read_text(encoding="utf-8"))
    caps = man.get("capabilities") or {}
    chk("process" in caps and "network" in caps, "template declares process + network")
    # template surface uses a RELATIVE backend path (green recipe) and no leading-slash /api/
    html = (TEMPLATE_DIR / "index.html").read_text(encoding="utf-8")
    chk("fetch('api/" in html or 'fetch("api/' in html, "template calls backend with a relative path (fetch('api/...'))")
    chk("'/api/" not in html and '"/api/' not in html, "template has no leading-slash /api/ (would trip management_route)")
    ok, reasons = raven_sign.manifest_safe(man)
    chk(ok, "template manifest passes manifest_safe")
    i1, i2 = _new_id(), _new_id()
    chk(_ID_RE.match(i1) and i1 != i2 and i1.startswith("raven.new."), "fresh ids are valid + unique")
    if raven_sign.available():
        r = new_ravelet("Selftest Ravelet")
        chk(r.get("ok") and r.get("app", "").startswith("raven.new."), "new_ravelet creates + registers a real app")
        appid = r["app"]
        import raven_workbench
        g = raven_workbench.gate(appid)
        chk(g.get("ok") is True, "freshly-created ravelet GATES GREEN with zero edits")
        inst = raven_run._trust()
        chk(appid in inst, "freshly-created ravelet is REGISTERED (shows in Studio)")
        try:
            raven_run.uninstall(appid)
        except Exception:
            pass
        print("  [info] cleaned up the selftest ravelet")
    else:
        print("  [skip] live create (crypto bundled for the embedded python only)")
    print("\n%d checks passed, 0 failed" % n)
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("raven_scaffold: template_ok=%s" % template_ok())

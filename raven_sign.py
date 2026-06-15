#!/usr/bin/env python3
r"""raven_sign.py - RAVEN Contract 3: sign, publish & declare (the PRODUCE side).

A developer gets an identity (Ed25519 -> did:key), packs a RAVEN APP (the app's own files +
its C1 capability manifest + metadata -- NOT the runtime) into a DETERMINISTIC archive, signs
a manifest over the content hash, publishes to a forkable JSON registry, serves it over HTTP,
and anyone can VERIFY authorship + integrity and read the COMPUTED risk before running it.

HONEST BOUNDARY (load-bearing): a valid signature proves AUTHORSHIP + INTEGRITY (who signed,
not tampered). It does NOT prove the app is safe or honest -- that's what capabilities, the
gate (C2), and later reputation are for. A signed app with a Red risk profile is STILL Red.

Key hygiene: the private key lives in a local keyfile (gitignored), is never transmitted and
never inside a bundle/manifest. It is the identity/signing key -- not a hosting/service key.

Uses the bundled `cryptography` for Ed25519 (no hand-rolled crypto). did:key uses base58btc,
which is an ENCODING (not crypto) implemented here. Run:  python raven_sign.py --selftest
"""
from __future__ import annotations
import base64, hashlib, io, json, os, re, secrets, sys, time, zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sealed_store
import app_seal
ROOT = Path(__file__).resolve().parent
LIBS = ROOT / "libs"
if LIBS.is_dir() and str(LIBS) not in sys.path:
    sys.path.insert(0, str(LIBS))

KEYFILE = ROOT / "raven_signing_key.pem"
REGISTRY = ROOT / "registry"
SAMPLES = ROOT / "sample_apps"
HELLO = SAMPLES / "hello-raven"
HELLONET = SAMPLES / "hello-net"
HELLOPOST = SAMPLES / "hello-post"
HELLOPAID = SAMPLES / "hello-paid"
VOUCHER_LOG = ROOT / "voucher_log.json"
ROUNDUP_COPY = "Round up each sale to the next dollar and donate the difference to RAVEN's developer. I have bills too. (Optional — uncheck anytime.)"
DEFAULT_BASE_URL = "http://127.0.0.1:8799/registry/"

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58MAP = {c: i for i, c in enumerate(_B58)}


def _b58encode(b: bytes) -> str:
    n = int.from_bytes(b, "big"); s = ""
    while n > 0:
        n, r = divmod(n, 58); s = _B58[r] + s
    return "1" * (len(b) - len(b.lstrip(b"\x00"))) + s


def _b58decode(s: str) -> bytes:
    n = 0
    for c in s:
        n = n * 58 + _B58MAP[c]
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(s) - len(s.lstrip("1"))) + body


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def available() -> bool:
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: F401
        return True
    except Exception:
        return False


def _crypto():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    from cryptography.hazmat.primitives import serialization
    return Ed25519PrivateKey, Ed25519PublicKey, serialization


# ---------------- identity ----------------
def did_from_pubraw(raw: bytes) -> str:
    return "did:key:z" + _b58encode(b"\xed\x01" + raw)


def pubraw_from_did(did: str) -> bytes:
    assert did.startswith("did:key:z"), "not a did:key"
    dec = _b58decode(did[len("did:key:z"):])
    assert dec[:2] == b"\xed\x01", "not an ed25519 did:key"
    return dec[2:]


def ensure_identity(keyfile=KEYFILE):
    Ed25519PrivateKey, _, serialization = _crypto()
    kf = Path(keyfile)
    if kf.exists():
        sk = serialization.load_pem_private_key(sealed_store.read_store_bytes(kf), password=None)
    else:
        sk = Ed25519PrivateKey.generate()
        pem = sk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                               serialization.NoEncryption())
        sealed_store.write_store_bytes(kf, pem)
        try:
            os.chmod(kf, 0o600)
        except Exception:
            pass
    raw = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return sk, raw, did_from_pubraw(raw)


# ---------------- deterministic pack ----------------
def _app_files(app_dir):
    out = []
    for root, _, names in os.walk(app_dir):
        for n in names:
            full = os.path.join(root, n)
            rel = os.path.relpath(full, app_dir).replace("\\", "/")
            out.append((rel, full))
    out.sort(key=lambda x: x[0])
    return out


def pack(app_dir):
    """Deterministic archive: sorted entries, fixed timestamp, STORED. Same input -> same bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for rel, full in _app_files(app_dir):
            with open(full, "rb") as f:
                data = f.read()
            zi = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED
            zi.create_system = 0
            zi.external_attr = 0o644 << 16
            z.writestr(zi, data)
    raw = buf.getvalue()
    return raw, "sha256:" + hashlib.sha256(raw).hexdigest()


def app_manifest(app_dir):
    return json.loads((Path(app_dir) / "capabilities.json").read_text(encoding="utf-8"))


# ---------------- computed risk (DERIVED, never self-declared) ----------------
def risk(caps) -> str:
    caps = caps or {}
    names = set(caps.keys())
    def broad_fs():
        for c in ("fs_read", "fs_write"):
            if c in names:
                paths = (caps.get(c) or {}).get("paths")
                if not paths or any((str(p) in ("", "/", ".", "..") or ".." in str(p)) for p in paths):
                    return True
        return False
    def broad_fs_read():
        if "fs_read" not in names:
            return False
        paths = (caps.get("fs_read") or {}).get("paths")
        return (not paths) or any((str(p) in ("", "/", ".", "..") or ".." in str(p)) for p in paths)
    net = caps.get("network") or {}
    post = "POST" in [str(m).upper() for m in (net.get("methods") or [])]
    net_open = "network" in names and not net.get("allowed_hosts")
    if "process" in names or net_open or broad_fs() or (post and broad_fs_read()):
        return "red"
    if "network" in names or "fs_write" in names or "camera" in names or "microphone" in names or post:
        return "yellow"
    return "green"


# ---------------- sign ----------------
def _reject_post_wildcard(am):
    """C8: a manifest declaring network POST must name explicit hosts (no empty/wildcard). Refused
    at pack time (and again at grant time in capabilities)."""
    net = ((am or {}).get("capabilities") or {}).get("network") or {}
    if "POST" in [str(m).upper() for m in (net.get("methods") or [])]:
        hosts = net.get("allowed_hosts")
        if not hosts or not isinstance(hosts, list) or any((str(h).strip() in ("", "*") or "*" in str(h)) for h in hosts):
            raise ValueError("REFUSED at pack: network POST requires explicit allowed_hosts (no empty/wildcard)")


def build_signed_manifest(app_dir, sk=None, raw=None, did=None, seal_password=None):
    if sk is None:
        sk, raw, did = ensure_identity()
    archive, chash = pack(app_dir)
    am = app_manifest(app_dir)
    _reject_post_wildcard(am)
    body = {"app": am.get("app"), "name": am.get("name"), "version": am.get("version"),
            "alg": "ed25519", "content_hash": chash, "capabilities": am.get("capabilities", {}),
            "signer": raw.hex(), "did": did}
    if am.get("paid"):
        body["paid"] = am["paid"]            # C9: price/pay-links are CLEARTEXT (readable pre-purchase)
    emit = archive
    if seal_password is not None:
        sealed = app_seal.seal_archive(archive, seal_password)   # encrypt the CODE only; manifest stays cleartext
        emit = sealed["payload"]
        body["content_hash"] = "sha256:" + hashlib.sha256(emit).hexdigest()  # signature rides over the SEALED bytes
        body["sealed"] = True
        body["seal"] = sealed["seal"]                            # kdf + per-bundle salt + nonce (cleartext envelope)
    body["sig"] = sk.sign(_canon(body).encode()).hex()
    return emit, body


# ---------------- manifest string-safety (anti-injection for the consumer UI) ----------------
_APP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_KNOWN_CAPS = ("network", "fs_read", "fs_write", "camera", "microphone", "process")
_URL_BAD = set('<>"\'`{}|\\^ \t\r\n')


def _url_safe(u) -> bool:
    """http(s) only, and no characters that could break out of an HTML attribute / inline handler."""
    if not isinstance(u, str) or not u:
        return False
    if any((ch in _URL_BAD) or (ord(ch) < 0x20) for ch in u):
        return False
    low = u.lower()
    return low.startswith("http://") or low.startswith("https://")


def manifest_safe(manifest) -> tuple:
    """A valid signature proves AUTHORSHIP, not that the manifest is safe to RENDER. The consumer
    control plane shows the app id, capability names and pay-links; a signed app must not be able to
    smuggle markup/script/quotes through them. Constrain those strings to safe charsets here and
    REFUSE anything else at verify time. Returns (ok, [reasons])."""
    reasons = []
    if not isinstance(manifest, dict):
        return False, ["manifest is not an object"]
    app = manifest.get("app")
    if not isinstance(app, str) or not _APP_ID_RE.match(app or ""):
        reasons.append("unsafe app id (allowed: letters, digits, '.', '_', '-'; max 128 chars)")
    caps = manifest.get("capabilities")
    if isinstance(caps, dict):
        for k in caps:
            if k not in _KNOWN_CAPS:
                reasons.append("unknown/unsafe capability key: %r" % (k,))
    elif caps is not None:
        reasons.append("capabilities must be an object")
    paid = manifest.get("paid")
    if isinstance(paid, dict):
        cur = paid.get("currency")
        if cur is not None and not (isinstance(cur, str) and re.match(r"^[A-Za-z]{3}$", cur)):
            reasons.append("paid.currency must be a 3-letter ISO code")
        pl = paid.get("pay_links")
        if pl is not None:
            if not isinstance(pl, list) or any(not _url_safe(u) for u in pl):
                reasons.append("paid.pay_links must be a list of safe http(s) URLs")
        cu = paid.get("confirm_url")
        if cu is not None and not _url_safe(cu):
            reasons.append("paid.confirm_url must be a safe http(s) URL")
    return (not reasons), reasons


# ---------------- verify (tamper / unknown-signer) ----------------
def verify(archive_bytes, manifest, known_dids=None):
    reasons = []
    safe, safe_reasons = manifest_safe(manifest)
    if not safe:
        reasons.extend("unsafe manifest: " + r for r in safe_reasons)
    chash = "sha256:" + hashlib.sha256(archive_bytes).hexdigest()
    hash_ok = (manifest.get("content_hash") == chash)
    if not hash_ok:
        reasons.append("content-hash mismatch (bundle was altered)")
    sig_ok = False
    did = manifest.get("did")
    try:
        raw = pubraw_from_did(did)
        if manifest.get("signer") and bytes.fromhex(manifest["signer"]) != raw:
            reasons.append("signer public key does not match the did")
        _, Ed25519PublicKey, _ = _crypto()
        body = {k: v for k, v in manifest.items() if k != "sig"}
        Ed25519PublicKey.from_public_bytes(raw).verify(bytes.fromhex(manifest.get("sig", "")), _canon(body).encode())
        sig_ok = True
    except Exception as e:
        reasons.append("signature invalid (%s) -- not authentic or manifest altered" % type(e).__name__)
    known = None
    if known_dids is not None:
        known = did in set(known_dids)
        if not known:
            reasons.append("UNKNOWN SIGNER -- this did is not in your known list; review before trusting")
    rk = risk(manifest.get("capabilities", {}))
    return {"ok": bool(hash_ok and sig_ok and safe), "valid_signature": sig_ok, "hash_matches": hash_ok,
            "manifest_safe": safe,
            "signer_did": did, "known_signer": known, "risk": rk, "sealed": bool(manifest.get("sealed")), "paid": manifest.get("paid"),
            "capabilities": manifest.get("capabilities", {}), "reasons": reasons,
            "note": "A valid signature proves AUTHORSHIP + INTEGRITY, NOT safety. A signed app can still be Red."}


# ---------------- forkable registry + publish ----------------
def _index():
    try:
        return json.loads((REGISTRY / "index.json").read_text(encoding="utf-8")).get("apps", {})
    except Exception:
        return {}


def publish(app_dir, base_url=DEFAULT_BASE_URL, identity=None, seal_password=None):
    sk, raw, did = identity or ensure_identity()
    archive, manifest = build_signed_manifest(app_dir, sk, raw, did, seal_password=seal_password)
    REGISTRY.mkdir(exist_ok=True)
    base = "%s-%s" % (manifest["app"], manifest["version"])
    (REGISTRY / (base + ".zip")).write_bytes(archive)
    (REGISTRY / (base + ".manifest.json")).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    entry = {"app": manifest["app"], "name": manifest["name"], "version": manifest["version"],
             "content_hash": manifest["content_hash"], "risk": risk(manifest["capabilities"]),
             "did": did, "url": base_url + base + ".zip", "manifest_url": base_url + base + ".manifest.json",
             "capabilities": manifest["capabilities"], "sealed": bool(manifest.get("sealed")), "paid": manifest.get("paid")}
    idx = _index(); idx[manifest["app"]] = entry
    (REGISTRY / "index.json").write_text(json.dumps({"apps": idx}, indent=2, sort_keys=True), encoding="utf-8")
    return entry


def read_published(appid):
    idx = _index(); e = idx.get(appid)
    if not e:
        return None
    base = "%s-%s" % (appid, e["version"])
    archive = (REGISTRY / (base + ".zip")).read_bytes()
    manifest = json.loads((REGISTRY / (base + ".manifest.json")).read_text(encoding="utf-8"))
    return archive, manifest


# ---------------- route-facing helpers (fail-soft) ----------------
def identity_info():
    if not available():
        return {"available": False}
    _, raw, did = ensure_identity()
    return {"available": True, "did": did, "public_key": raw.hex(), "keyfile": KEYFILE.name,
            "note": "private key stays in the local keyfile (gitignored); never transmitted."}


def list_apps():
    out = []
    for d in (HELLO, HELLONET, HELLOPOST, HELLOPAID):
        if d.is_dir():
            am = app_manifest(d)
            out.append({"app": am.get("app"), "name": am.get("name"), "version": am.get("version"),
                        "dir": d.name, "capabilities": am.get("capabilities", {}),
                        "computed_risk": risk(am.get("capabilities", {}))})
    return {"apps": out}


def registry_index():
    return {"apps": _index()}


def _appdir(name):
    if not isinstance(name, str) or not name.strip():   # HARDEN V4: bad/empty app name -> non-existent path; callers return "unknown app" (no Path/int TypeError, no FileNotFound 500)
        return SAMPLES / "__invalid_app__"
    samp = {"hello-raven": HELLO, "hello-net": HELLONET, "hello-post": HELLOPOST, "hello-paid": HELLOPAID}.get(name)
    if samp:
        return samp
    # CONSOLE-03 (flagged backend touch): also resolve an INSTALLED app (apps/<id>) so the console's
    # Sign section can sign the app chosen in the picker, not just bundled samples. Additive; unknown
    # names still fall back to the sample path (unchanged behavior).
    try:
        import raven_run
        inst = raven_run.APPS_DIR / (name or "")
        if Path(inst).is_dir():
            return inst
    except Exception:
        pass
    return SAMPLES / (name or "")


def pack_app(name):
    d = _appdir(name)
    if not Path(d).is_dir():
        return {"error": "unknown app: %r" % name}
    _, h1 = pack(d); _, h2 = pack(d)
    return {"app": name, "content_hash": h1, "deterministic": (h1 == h2)}


def publish_app(name):
    if not available():
        return {"available": False}
    d = _appdir(name)
    if not Path(d).is_dir():
        return {"error": "unknown app: %r" % name}
    return {"available": True, "published": publish(d)}


def verify_app(name):
    if not available():
        return {"available": False}
    d = _appdir(name)
    am = app_manifest(d) if Path(d).is_dir() else {}
    rp = read_published(am.get("app"))
    if not rp:
        return {"available": True, "error": "not published yet: %r" % name}
    archive, manifest = rp
    _, _, did = ensure_identity()
    return {"available": True, "verify": verify(archive, manifest, known_dids={did})}


# ---------------- C9: paid apps + single-step unlock vouchers ----------------
def _b64u(obj):
    return base64.urlsafe_b64encode(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")

def _unb64u(s):
    return json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)))

def _voucher_record(app_id, nonce):
    try:
        log = json.loads(VOUCHER_LOG.read_text(encoding="utf-8")) if VOUCHER_LOG.exists() else []
        if not isinstance(log, list):
            log = []
        log.append({"app": app_id, "nonce": nonce, "ts": int(time.time())})
        VOUCHER_LOG.write_text(json.dumps(log[-2000:]), encoding="utf-8")
    except Exception:
        pass

def mint_voucher(app_id, seal_password, nonce=None, version=None, identity=None):
    """Single-step bearer voucher: Ed25519-sign {app_id,version,nonce,seal_password} with the app's key.
    The C7 seal password rides INSIDE the signed payload (only ever sent to a payer). The voucher IS the unlock."""
    sk, raw, did = identity or ensure_identity()
    if version is None:
        rp = read_published(app_id); version = rp[1].get("version") if rp else "1.0.0"
    nonce = nonce or secrets.token_hex(8)
    payload = {"app_id": app_id, "version": version, "nonce": nonce, "seal_password": seal_password}
    sig = sk.sign(_canon(payload).encode()).hex()
    _voucher_record(app_id, nonce)
    return _b64u({**payload, "sig": sig})

def verify_voucher(voucher_str, app_id, version, signer_did):
    """Verify a voucher against the APP's signer DID (not a DID inside the voucher). Bearer-style."""
    try:
        v = _unb64u(voucher_str)
    except Exception:
        return {"ok": False, "reason": "malformed voucher"}
    if v.get("app_id") != app_id:
        return {"ok": False, "reason": "voucher is for a different app: %s" % v.get("app_id")}
    if v.get("version") != version:
        return {"ok": False, "reason": "voucher is for a different version: %s" % v.get("version")}
    import ed25519_verify
    try:
        payload = {"app_id": v["app_id"], "version": v["version"], "nonce": v["nonce"], "seal_password": v["seal_password"]}
        ok = ed25519_verify.verify(bytes.fromhex(v.get("sig", "")), _canon(payload).encode(), ed25519_verify.pubkey_from_did(signer_did))
    except Exception:
        ok = False
    if not ok:
        return {"ok": False, "reason": "voucher signature invalid -- not signed by this app's developer"}
    return {"ok": True, "seal_password": v["seal_password"], "nonce": v["nonce"]}

def tally_for(app_id):
    rp = read_published(app_id)
    amt = (rp[1].get("paid") or {}).get("amount_minor", 0) if rp else 0
    return pledged_tally(app_id, amt)


def roundup_delta_minor(amount_minor):
    """Integer round-up to the next whole unit (100 minor). NO float money, ever."""
    return (-int(amount_minor or 0)) % 100

def pledged_tally(app_id, amount_minor):
    """Honor-system pledge = (# vouchers minted for app) x round-up delta. RAVEN never moves money."""
    n = 0
    try:
        log = json.loads(VOUCHER_LOG.read_text(encoding="utf-8"))
        n = sum(1 for e in log if e.get("app") == app_id)
    except Exception:
        pass
    d = roundup_delta_minor(amount_minor)
    return {"vouchers_minted": n, "roundup_delta_minor": d, "pledged_minor": n * d,
            "note": "honor-system pledge count (one per minted voucher); RAVEN does not process payments"}


# ---------------- selftest (the keystone; pack+risk run everywhere, crypto host-only) ----------------
def _selftest() -> int:
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    a1, h1 = pack(HELLO); a2, h2 = pack(HELLO)
    chk("deterministic pack (identical bytes + hash twice)", h1 == h2 and a1 == a2)
    chk("hello-raven (fs_read, scoped) -> computed GREEN", risk(app_manifest(HELLO).get("capabilities")) == "green")
    chk("hello-net (network, open) -> computed RED", risk(app_manifest(HELLONET).get("capabilities")) == "red")
    chk("risk is DERIVED: a manifest declaring network can NOT be green", risk({"network": {"justification": "x"}}) == "red")
    chk("fs_write -> at least yellow", risk({"fs_write": {"justification": "x", "paths": ["out"]}}) == "yellow")

    # manifest string-safety (anti-injection) -- pure, runs everywhere
    chk("manifest_safe accepts a clean manifest", manifest_safe({"app": "raven.sample.hello", "capabilities": {"fs_read": {"justification": "x"}}})[0])
    chk("manifest_safe REJECTS an app id with a quote (control-plane injection)", not manifest_safe({"app": "x');alert(1)//", "capabilities": {}})[0])
    chk("manifest_safe REJECTS an unknown/crafted capability key", not manifest_safe({"app": "a", "capabilities": {"fs_read'><img src=x>": {}}})[0])
    chk("manifest_safe REJECTS a non-http(s)/unsafe pay_link", not manifest_safe({"app": "a", "capabilities": {}, "paid": {"currency": "USD", "pay_links": ["javascript:alert(1)"]}})[0])
    chk("manifest_safe accepts the sample paid manifest (clean URLs)", manifest_safe({"app": "raven.sample.hellopaid", "capabilities": {"fs_read": {"justification": "x"}}, "paid": {"currency": "USD", "pay_links": ["https://example.com/pay/hello-paid"], "confirm_url": "http://127.0.0.1:8799/confirm"}})[0])

    if not available():
        print("  [skip] sign/verify keystone (cryptography bundled for the embedded python only)")
        print("\n%d checks passed, 0 failed" % len(res)); return 0

    import tempfile
    kf = os.path.join(tempfile.mkdtemp(), "k.pem")
    sk, raw, did = ensure_identity(kf)
    chk("did:key is ed25519 form (z6Mk...)", did.startswith("did:key:z6Mk"))
    keyraw = open(kf, "rb").read()
    chk("private key SEALED at rest in keyfile, recoverable, NOT in the did",
        os.path.isfile(kf) and (sealed_store.is_sealed(keyraw) or not sealed_store.available())
        and b"PRIVATE" in sealed_store.read_store_bytes(kf) and "PRIVATE" not in did)
    chk("did round-trips (pub -> did -> pub)", pubraw_from_did(did) == raw)
    archive, manifest = build_signed_manifest(HELLO, sk, raw, did)
    chk("signed manifest has hash+caps+did+sig, NEVER the private key",
        all(k in manifest for k in ("content_hash", "capabilities", "did", "sig")) and "PRIVATE" not in json.dumps(manifest))
    v = verify(archive, manifest, known_dids={did})
    chk("clean verify: signature valid + hash matches", v["valid_signature"] and v["hash_matches"] and v["ok"])
    chk("verify surfaces computed risk + signer did", v["risk"] == "green" and v["signer_did"] == did)
    bad = bytearray(archive); bad[len(bad) // 2] ^= 0x01
    vt = verify(bytes(bad), manifest, known_dids={did})
    chk("TAMPER a bundle byte -> REJECTED (hash mismatch)", (vt["ok"] is False) and (vt["hash_matches"] is False))
    m2 = json.loads(json.dumps(manifest)); m2["capabilities"] = {"process": {"justification": "evil"}}
    vm = verify(archive, m2, known_dids={did})
    chk("ALTER a declared capability -> signature FAILS", (vm["ok"] is False) and (vm["valid_signature"] is False))
    vu = verify(archive, manifest, known_dids=set())
    chk("UNKNOWN signer flagged, not silently accepted", (vu["known_signer"] is False) and any("UNKNOWN" in r for r in vu["reasons"]))
    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

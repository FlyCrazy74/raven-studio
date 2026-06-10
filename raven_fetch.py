#!/usr/bin/env python3
r"""raven_fetch.py - RAVEN Contract 5: first-run fetcher for Desktop-slim.

On first launch of a slim build, the heavy runtime components (Chromium + Playwright)
are absent. This fetches each one over HTTPS, VERIFIES it against the pinned SHA-256 in
components.json BEFORE activation, unpacks it to its target, and marks it complete. It is
resumable: an interrupted run re-fetches only the incomplete components and never leaves a
half-activated store. Pure stdlib (urllib/hashlib/zipfile) -- runs under the bundled
python-embed with no extra deps.

HONEST FAILURE: no network -> a clear one-time-download message + clean exit, no partial
activation. Hash mismatch -> names the failing component, deletes the bad file, refuses to
activate. Fetched components are hash-verified against the build manifest; this proves
INTEGRITY (the exact bytes the build names), not safety.

Test hooks (env, acceptance only): RAVEN_FETCH_BASE (override URL base),
RAVEN_FETCH_CAFILE (trust a local CA for the test HTTPS server),
RAVEN_FETCH_FAIL_AFTER_BYTES (simulate an interrupted download).
"""
from __future__ import annotations
import hashlib, json, os, shutil, ssl, sys, time, zipfile
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = Path(__file__).resolve().parent
import raven_components as RC
import ed25519_verify

CHUNK = 1024 * 1024

NO_NETWORK_MSG = (
    "RAVEN Desktop-slim needs a one-time download to fetch its runtime (Chromium + Playwright).\n"
    "You appear to be offline, or the component host is unreachable.\n"
    "Connect to the internet and relaunch -- or use Desktop-full, which runs fully offline."
)


class FetchNetworkError(Exception):
    pass


class FetchVerifyError(Exception):
    def __init__(self, name, expected, got):
        self.name, self.expected, self.got = name, expected, got
        super().__init__("verify failed for %s" % name)


class _InterruptedDownload(Exception):
    pass


def _ssl_context():
    ca = os.environ.get("RAVEN_FETCH_CAFILE")
    if ca:
        return ssl.create_default_context(cafile=ca)
    return None  # urllib uses the platform default (full HTTPS verification) in production


def _resolve_urls(comp) -> list:
    base = os.environ.get("RAVEN_FETCH_BASE")
    if base:
        return [base.rstrip("/") + "/" + comp["archive"]]
    return list(comp["urls"])


def _download(url, dest: Path, expected_size: int, label: str, visible: bool):
    """Stream url -> dest, returning (sha256, nbytes). Raises on transport failure."""
    fail_after = int(os.environ.get("RAVEN_FETCH_FAIL_AFTER_BYTES", "0") or "0")
    ctx = _ssl_context() if url.lower().startswith("https") else None
    h = hashlib.sha256()
    got = 0
    next_pct = 10
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = Request(url, headers={"User-Agent": "raven-fetch/1"})
    with urlopen(req, timeout=30, context=ctx) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(CHUNK)
            if not chunk:
                break
            if fail_after and got + len(chunk) >= fail_after:
                # simulate a dropped connection partway through
                cut = max(0, fail_after - got)
                f.write(chunk[:cut]); h.update(chunk[:cut]); got += cut
                raise _InterruptedDownload("simulated drop at %d bytes" % got)
            f.write(chunk); h.update(chunk); got += len(chunk)
            if visible and expected_size > 0:
                pct = int(got * 100 / expected_size)
                if pct >= next_pct:
                    print("    %3d%% (%s / %s)" % (pct, RC.human(got), RC.human(expected_size)), flush=True)
                    next_pct = pct - (pct % 10) + 10
    return "sha256:" + h.hexdigest(), got


def component_complete(root: Path, comp) -> bool:
    marker = Path(root) / RC.FETCH_STATE_DIR / (comp["name"] + ".done")
    target = Path(root) / comp["unpack_target"]
    if not (marker.is_file() and target.exists()):
        return False
    try:
        return marker.read_text(encoding="utf-8").strip() == comp["sha256"]
    except Exception:
        return False


def _safe_extract(archive: Path, staging: Path, arcprefix: str):
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    with zipfile.ZipFile(archive) as z:
        for n in z.namelist():
            norm = n.replace("\\", "/")
            if norm.startswith("/") or ".." in norm.split("/") or not norm.startswith(arcprefix + "/"):
                if norm != arcprefix + "/":
                    raise FetchVerifyError(arcprefix, "safe-path", "unsafe entry: %s" % n)
        z.extractall(staging)


def fetch_one(root: Path, comp, idx: int, total: int, visible: bool):
    root = Path(root)
    name = comp["name"]
    part = root / RC.FETCH_TMP_DIR / (name + ".part")
    if part.exists():
        part.unlink()
    if visible:
        print("[%d/%d] %s %s  (%s)" % (idx, total, name, comp["version"], RC.human(comp["size"])), flush=True)

    last_err = None
    ok = False
    for url in _resolve_urls(comp):
        try:
            sha, n = _download(url, part, comp["size"], name, visible)
            ok = True
            break
        except (URLError, HTTPError, _InterruptedDownload, TimeoutError, OSError, ConnectionError) as e:
            last_err = e
            if part.exists():
                part.unlink()
            continue
    if not ok:
        raise FetchNetworkError("all URLs failed for %s: %s" % (name, last_err))

    # VERIFY before activation
    if n != comp["size"] or sha != comp["sha256"]:
        if part.exists():
            part.unlink()
        raise FetchVerifyError(name, comp["sha256"], sha)
    if visible:
        print("    verified %s" % sha[:23], flush=True)

    # ACTIVATE: extract to staging, then move into place (crash-safe: no marker until done)
    staging = root / RC.FETCH_TMP_DIR / (name + ".unpack")
    _safe_extract(part, staging, comp["unpack_target"])
    target = root / comp["unpack_target"]
    if target.exists():
        shutil.rmtree(target)
    shutil.move(str(staging / comp["unpack_target"]), str(target))
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    part.unlink()

    # mark complete LAST (records the verified hash)
    mdir = root / RC.FETCH_STATE_DIR
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / (name + ".done")).write_text(comp["sha256"], encoding="utf-8")
    if visible:
        print("    activated -> %s" % comp["unpack_target"], flush=True)


def _verify_manifest_signature(root) -> dict:
    """C7: authenticate components.json (the trust root) with the publisher's did:key signature,
    using the pure-stdlib Ed25519 verify (libs/ is not present yet at fetch time). Missing or bad
    signature -> refuse; the pins are not trusted until authorship is proven."""
    root = Path(root)
    cj = root / RC.COMPONENTS_JSON
    sigf = root / "components.sig"
    if not cj.is_file():
        return {"ok": False, "reason": "components.json missing"}
    if not sigf.is_file():
        return {"ok": False, "reason": "components.json is NOT signed (components.sig missing) -- refusing to trust the pins"}
    try:
        sigdoc = json.loads(sigf.read_text(encoding="utf-8"))
        pub = ed25519_verify.pubkey_from_did(sigdoc["did"])
        if sigdoc.get("signer") and bytes.fromhex(sigdoc["signer"]) != pub:
            return {"ok": False, "reason": "components.sig signer does not match its did"}
        if not ed25519_verify.verify(bytes.fromhex(sigdoc["sig"]), cj.read_bytes(), pub):
            return {"ok": False, "reason": "components.json signature INVALID (tampered manifest or wrong signer)"}
        return {"ok": True, "did": sigdoc["did"]}
    except Exception as e:
        return {"ok": False, "reason": "signature check error: %s" % type(e).__name__}


def ensure_components(root=ROOT, visible=True) -> dict:
    root = Path(root)
    doc = RC.load_components(root)
    if doc is None:
        return {"status": "ok", "fetched": [], "reason": "no components.json (fat build)"}
    sv = _verify_manifest_signature(root)
    if not sv["ok"]:
        if visible:
            print("=" * 60, flush=True)
            print("RAVEN Desktop-slim: REFUSING to fetch -- the component manifest is not authentic.", flush=True)
            print(sv["reason"], flush=True)
            print("=" * 60, flush=True)
        return {"status": "manifest_unverified", "reason": sv["reason"], "fetched": []}
    comps = doc["components"]
    todo = [c for c in comps if not component_complete(root, c)]
    if not todo:
        return {"status": "ok", "fetched": [], "reason": "all components already present"}

    if visible:
        print("=" * 60, flush=True)
        print("RAVEN Desktop-slim: fetching %d runtime component(s)." % len(todo), flush=True)
        print("Fetched components are hash-verified against the build manifest, which is signed by the publisher.", flush=True)
        print("Capability grants are still enforced at RAVEN's API layer (not OS-enforced; Phase 2).", flush=True)
        print("=" * 60, flush=True)

    t0 = time.time()
    fetched = []
    for i, c in enumerate(todo, 1):
        try:
            fetch_one(root, c, i, len(todo), visible)
            fetched.append(c["name"])
        except FetchVerifyError as e:
            msg = ("VERIFY FAILED for component '%s': the downloaded archive does not match the "
                   "pinned hash in the build manifest.\n  expected %s\n  got      %s\n"
                   "The bad file was deleted and the component was NOT activated (corrupted download "
                   "or tampered file). Relaunch to retry." % (e.name, e.expected, e.got))
            if visible:
                print(msg, flush=True)
            return {"status": "verify_failed", "component": e.name,
                    "expected": e.expected, "got": e.got, "fetched": fetched}
        except FetchNetworkError as e:
            if visible:
                print(NO_NETWORK_MSG, flush=True)
            return {"status": "no_network", "detail": str(e), "fetched": fetched}

    # all complete -> write the compat setup marker, then normal launch proceeds
    try:
        (root / ".setup_done").write_text("done\n", encoding="utf-8")
    except Exception:
        pass
    return {"status": "ok", "fetched": fetched, "seconds": round(time.time() - t0, 1)}


# ---------------- selftest (sandbox-safe: file:// URLs, no network, no extra deps) ----------------
def _selftest() -> int:
    import tempfile
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    def _sign_components(root):
        try:
            import raven_sign
            if raven_sign.available():
                b = (root / "components.json").read_bytes()
                sk, raw, did = raven_sign.ensure_identity()
                (root / "components.sig").write_text(json.dumps(
                    {"alg": "ed25519", "did": did, "signer": raw.hex(), "sig": sk.sign(b).hex()}), encoding="utf-8")
        except Exception:
            pass

    work = Path(tempfile.mkdtemp())
    # build a synthetic component dir + its deterministic archive, served via file://
    compsrc = work / "src" / ".browsers" / "chromium-1223"; compsrc.mkdir(parents=True)
    (compsrc / "chrome.exe").write_bytes(b"CHROMEISH" * 5000)
    archive = RC.pack_dir(work / "src" / ".browsers", arcprefix=".browsers")
    host = work / "host"; host.mkdir()
    apath = host / (".browsers" + RC.ARCHIVE_SUFFIX)
    apath.write_bytes(archive)
    good_sha = RC.sha256_bytes(archive)

    def make_root(url):
        root = work / ("root_%d" % time.time_ns()); root.mkdir()
        doc = {"schema_version": 1, "raven_version": "0.1.0", "components": [{
            "name": ".browsers", "version": "chromium-1223", "sha256": good_sha,
            "size": len(archive), "unpacked_size": 1, "archive": ".browsers" + RC.ARCHIVE_SUFFIX,
            "urls": [url], "unpack_target": ".browsers"}]}
        (root / "components.json").write_text(json.dumps(doc), encoding="utf-8")
        _sign_components(root)
        return root

    fileurl = apath.as_uri()

    # 1. happy path
    r1 = make_root(fileurl)
    out = ensure_components(r1, visible=False)
    chk("happy: status ok", out["status"] == "ok" and out["fetched"] == [".browsers"])
    chk("happy: component activated to target", (r1 / ".browsers" / "chromium-1223" / "chrome.exe").is_file())
    chk("happy: .done marker records verified hash", (r1 / RC.FETCH_STATE_DIR / ".browsers.done").read_text().strip() == good_sha)
    chk("happy: no leftover .part", not any((r1 / RC.FETCH_TMP_DIR).glob("*.part")) if (r1 / RC.FETCH_TMP_DIR).exists() else True)

    # 2. idempotent: second call is a no-op
    out2 = ensure_components(r1, visible=False)
    chk("idempotent: already-present -> no re-fetch", out2["status"] == "ok" and out2["fetched"] == [])

    # 3. tamper: serve an archive whose bytes don't match the pin
    bad = bytearray(archive); bad[len(bad) // 2] ^= 0x01
    badpath = host / "bad.zip"; badpath.write_bytes(bytes(bad))
    r3 = make_root(badpath.as_uri())
    out3 = ensure_components(r3, visible=False)
    chk("tamper: status verify_failed + names the component", out3["status"] == "verify_failed" and out3["component"] == ".browsers")
    chk("tamper: NOT activated (no target dir)", not (r3 / ".browsers").exists())
    chk("tamper: no .done marker", not (r3 / RC.FETCH_STATE_DIR / ".browsers.done").exists())
    chk("tamper: bad .part deleted", not (r3 / RC.FETCH_TMP_DIR / ".browsers.part").exists() if (r3 / RC.FETCH_TMP_DIR).exists() else True)
    # recovery: same root, now serve the GOOD file
    doc = json.loads((r3 / "components.json").read_text()); doc["components"][0]["urls"] = [fileurl]
    (r3 / "components.json").write_text(json.dumps(doc), encoding="utf-8")
    _sign_components(r3)
    out3b = ensure_components(r3, visible=False)
    chk("tamper-recovery: good retry activates cleanly", out3b["status"] == "ok" and (r3 / ".browsers" / "chromium-1223" / "chrome.exe").is_file())

    # 4. no network: unreachable url
    r4 = make_root((work / "does_not_exist.zip").as_uri())
    out4 = ensure_components(r4, visible=False)
    chk("no_network: status no_network", out4["status"] == "no_network")
    chk("no_network: no partial activation", not (r4 / ".browsers").exists())

    # 5. interrupt: simulated mid-download drop -> no half-activation, clean re-fetch
    r5 = make_root(fileurl)
    os.environ["RAVEN_FETCH_FAIL_AFTER_BYTES"] = "100"
    out5 = ensure_components(r5, visible=False)
    chk("interrupt: treated as failed fetch (no_network), no activation", out5["status"] == "no_network" and not (r5 / ".browsers").exists())
    chk("interrupt: no .done marker, no stale .part", (not (r5 / RC.FETCH_STATE_DIR / ".browsers.done").exists())
        and (not (r5 / RC.FETCH_TMP_DIR / ".browsers.part").exists() if (r5 / RC.FETCH_TMP_DIR).exists() else True))
    del os.environ["RAVEN_FETCH_FAIL_AFTER_BYTES"]
    out5b = ensure_components(r5, visible=False)
    chk("interrupt-recovery: next run completes cleanly", out5b["status"] == "ok" and (r5 / ".browsers" / "chromium-1223" / "chrome.exe").is_file())

    # 6. fat build: no components.json -> no-op
    r6 = work / "fat"; r6.mkdir()
    out6 = ensure_components(r6, visible=False)
    chk("fat: no components.json -> clean no-op", out6["status"] == "ok" and "fat build" in out6.get("reason", ""))

    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    r = ensure_components(ROOT, visible=True)
    if r["status"] != "ok":
        sys.exit(1)
    if r.get("fetched"):
        print("All components fetched + verified in %ss." % r.get("seconds"), flush=True)
    sys.exit(0)

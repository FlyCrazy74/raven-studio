#!/usr/bin/env python3
r"""raven_components.py - RAVEN Contract 5: the component split + the trust root for Desktop-slim.

Defines what ships in the slim CORE versus what is FETCHED on first run, and the
deterministic archive + SHA-256 helpers that both pack_slim.py (producer) and
raven_fetch.py (consumer) share. The pinned hashes baked into components.json are
the TRUST ROOT for the slim build: a fetched archive whose bytes do not match its
pinned hash is REJECTED and DELETED, never activated.

HONEST BOUNDARY (load-bearing): C5 changes DISTRIBUTION, not enforcement. Capability
grants are still enforced at RAVEN's API layer, NOT OS-enforced (that is Phase 2 /
AppContainer). Hash-pinning proves a fetched component is the exact bytes the build
manifest names -- INTEGRITY, not safety.

THE SPLIT (decided in C5, see DOGFOOD learnings): only the embeddable Python (python-embed)
is kept in CORE -- fetching the interpreter creates a bootstrap problem (you need a Python to
run the fetcher), and it is the one heavy thing the fetcher itself needs. Everything else heavy
-- libs/ (cryptography/mcp/pywin32) and the two giants .browsers (Chromium) + .venv (Playwright)
-- is fetched on first run, leaving a ~25 MB slim core vs a ~1 GB fat build.
"""
from __future__ import annotations
import hashlib, io, json, os, sys, zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = Path(__file__).resolve().parent

COMPONENTS_JSON = "components.json"     # baked into slim at pack time; the trust root
FETCH_STATE_DIR = ".fetch_state", ".tor_data"       # per-component <name>.done markers (records verified hash)
FETCH_TMP_DIR = ".fetch_tmp"           # in-progress .part downloads + unpack staging
ARCHIVE_SUFFIX = ".rvncomp.zip"        # deterministic component archive
SCHEMA_VERSION = 1

# --- THE SPLIT ---
FETCHED_DIRS = ["libs", ".browsers", ".venv"]  # heavy runtime fetched on first run (libs = crypto/mcp/pywin32)

# Excluded from the slim distributable entirely (build-only OR runtime/local state):
EXCLUDE_FROM_SLIM = {
    "wheels",            # build-only: input to the legacy offline venv build, which slim's fetch replaces
    "__pycache__", ".git",
    "apps", "registry", "_mcp_work", "_capdemo_app",
    "grants.json", "ui_state.json", "mcp_audit.json", ".setup_done", "launch.log",
    "raven_signing_key.pem",
    FETCH_STATE_DIR, FETCH_TMP_DIR,
}
EXCLUDE_DOC_PREFIXES = ("DOGFOOD-LEARNINGS", "HANDOVER", "BACKFIRE", "BATCH")

REQUIRED_COMPONENT_KEYS = ("name", "version", "sha256", "size", "archive", "urls", "unpack_target")


# ---------------- deterministic archive + hashing ----------------
def _walk_files(d: Path):
    out = []
    for root, _, names in os.walk(d):
        for n in names:
            full = Path(root) / n
            rel = str(full.relative_to(d)).replace("\\", "/")
            out.append((rel, full))
    out.sort(key=lambda x: x[0])
    return out


def pack_dir(d: Path, arcprefix: str) -> bytes:
    """Deterministic archive of directory `d`, rooted at `arcprefix` inside the zip
    (so extractall to ROOT recreates ROOT/<arcprefix>/...). Sorted entries, fixed 1980
    timestamp, DEFLATED level 6. Same input -> same bytes (re-runnable)."""
    d = Path(d)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for rel, full in _walk_files(d):
            data = full.read_bytes()
            zi = zipfile.ZipInfo(arcprefix + "/" + rel, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 0
            zi.external_attr = 0o644 << 16
            z.writestr(zi, data)
    return buf.getvalue()


def sha256_bytes(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


def sha256_file(p, bufsize=1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(bufsize), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def dir_size(d: Path) -> int:
    total = 0
    for _, full in _walk_files(Path(d)):
        try:
            total += full.stat().st_size
        except OSError:
            pass
    return total


def human(n: int) -> str:
    f = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if f < 1024 or unit == "GB":
            return ("%.0f %s" % (f, unit)) if unit == "B" else ("%.1f %s" % (f, unit))
        f /= 1024.0


# ---------------- version detection (best-effort; hash is the trust root) ----------------
def detect_version(name: str, src_dir: Path, raven_version: str) -> str:
    try:
        if name == ".browsers":
            for child in sorted(os.listdir(src_dir)):
                if child.startswith("chromium-") and not child.startswith("chromium_headless"):
                    return child  # e.g. chromium-1223
        if name == ".venv":
            sp = Path(src_dir) / "Lib" / "site-packages"
            if sp.is_dir():
                for child in sorted(os.listdir(sp)):
                    if child.startswith("playwright-") and child.endswith(".dist-info"):
                        return child.replace(".dist-info", "")  # playwright-1.60.0
    except Exception:
        pass
    return raven_version or "unknown"


# ---------------- components.json schema ----------------
def validate_components(doc) -> None:
    assert isinstance(doc, dict), "components.json must be an object"
    assert doc.get("schema_version") == SCHEMA_VERSION, "unexpected schema_version"
    comps = doc.get("components")
    assert isinstance(comps, list) and comps, "components must be a non-empty list"
    seen = set()
    for c in comps:
        for k in REQUIRED_COMPONENT_KEYS:
            assert k in c, "component missing key: %s" % k
        assert c["name"] not in seen, "duplicate component: %s" % c["name"]
        seen.add(c["name"])
        assert isinstance(c["urls"], list) and c["urls"], "component %s needs >=1 url" % c["name"]
        assert str(c["sha256"]).startswith("sha256:"), "component %s sha256 format" % c["name"]
        assert isinstance(c["size"], int) and c["size"] >= 0, "component %s size" % c["name"]
        # unpack_target must be a simple relative dir (no escape)
        t = str(c["unpack_target"])
        assert t and not t.startswith(("/", "\\")) and ".." not in t.split("/"), \
            "component %s unpack_target unsafe: %r" % (c["name"], t)


def load_components(root) -> dict | None:
    p = Path(root) / COMPONENTS_JSON
    if not p.is_file():
        return None
    doc = json.loads(p.read_text(encoding="utf-8"))
    validate_components(doc)
    return doc


# ---------------- selftest ----------------
def _selftest() -> int:
    import tempfile
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    tmp = Path(tempfile.mkdtemp())
    d = tmp / "comp"; (d / "sub").mkdir(parents=True)
    (d / "a.txt").write_bytes(b"hello")
    (d / "sub" / "b.bin").write_bytes(bytes(range(256)) * 10)

    a1 = pack_dir(d, ".browsers"); a2 = pack_dir(d, ".browsers")
    chk("deterministic archive: identical bytes twice", a1 == a2)
    chk("deterministic hash: identical sha256 twice", sha256_bytes(a1) == sha256_bytes(a2))
    chk("archive entries are rooted at arcprefix", all(
        n.startswith(".browsers/") for n in zipfile.ZipFile(io.BytesIO(a1)).namelist()))

    # a content change flips the hash (tamper-evident)
    (d / "a.txt").write_bytes(b"hellX")
    a3 = pack_dir(d, ".browsers")
    chk("content change -> different hash (tamper-evident)", sha256_bytes(a3) != sha256_bytes(a1))

    good = {"schema_version": 1, "components": [{
        "name": ".browsers", "version": "chromium-1223", "sha256": sha256_bytes(a1),
        "size": len(a1), "archive": ".browsers" + ARCHIVE_SUFFIX,
        "urls": ["https://dist.example/.browsers" + ARCHIVE_SUFFIX], "unpack_target": ".browsers"}]}
    validate_components(good)
    chk("valid components.json passes schema", True)

    bad = json.loads(json.dumps(good)); bad["components"][0]["unpack_target"] = "../escape"
    try:
        validate_components(bad); ok = False
    except AssertionError:
        ok = True
    chk("unsafe unpack_target rejected by schema", ok)

    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print("raven_components: split = core(everything) - fetched(%s); run --selftest" % ", ".join(FETCHED_DIRS))

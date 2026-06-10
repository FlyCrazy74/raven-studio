#!/usr/bin/env python3
r"""pack_slim.py - RAVEN Contract 5: produce the Desktop-slim distributable.

Sibling to raven_sign.py (the C2/C3 produce side). From a fat build it:
  1. assembles a SLIM tree (core files only) into <out>/slim/,
  2. packs each FETCHED component (the giants .browsers + .venv) into a deterministic,
     hash-pinned archive in <out>/components/,
  3. bakes <out>/slim/components.json (the trust root: name/version/sha256/size/urls/target),
  4. writes the fetch-aware slim launchers (START_HERE.vbs/.bat) into the slim tree.

Desktop-full (the source) is never modified. Hashing is deterministic + re-runnable
(see raven_components.pack_dir). Run:  python pack_slim.py --selftest
"""
from __future__ import annotations
import argparse, json, os, shutil, sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = Path(__file__).resolve().parent
import raven_components as RC

DEFAULT_BASE_URL = "https://REPLACE-ME.example/raven/components/"  # Tim sets the real host before distribution

SLIM_VBS = r'''' RAVEN Desktop-slim launcher (recommended entry point).
' First run fetches the heavy runtime (Chromium + Playwright) over HTTPS, hash-verified
' against the build manifest, then opens the app. Subsequent runs go straight to the app
' with NO console window. Close the app window (X) to quit.
Option Explicit
Dim fso, sh, base, pyw
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = base & "\python-embed\pythonw.exe"
If fso.FolderExists(base & "\.browsers") And fso.FileExists(pyw) Then
    sh.Run """" & pyw & """ """ & base & "\launcher.py""", 0, False
Else
    sh.Run """" & base & "\START_HERE.bat""", 1, False
End If
'''

SLIM_BAT = r'''@echo off
REM ============================================================
REM  RAVEN Desktop-slim - one-time visible component fetch, then launch.
REM  Fetched components are hash-verified against the build manifest.
REM ============================================================
setlocal
cd /d "%~dp0"
if exist "%~dp0.browsers" set "PLAYWRIGHT_BROWSERS_PATH=%~dp0.browsers"
set "PYEXE=%~dp0python-embed\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"
echo ============================================================
echo   RAVEN Desktop-slim - one-time component fetch
echo   Downloading + verifying the runtime (Chromium, Playwright).
echo   Fetched components are hash-verified against the build manifest.
echo ============================================================
"%PYEXE%" "%~dp0raven_fetch.py"
if errorlevel 1 (
  echo.
  echo Fetch did not complete. See the message above. Desktop-full is the offline option.
  pause
  exit /b 1
)
set "PYWEXE=%~dp0python-embed\pythonw.exe"
if not exist "%PYWEXE%" set "PYWEXE=%PYEXE%"
start "" "%PYWEXE%" "%~dp0launcher.py"
endlocal
exit /b 0
'''


def _read_version(src: Path) -> str:
    try:
        for line in (src / "VERSION").read_text(encoding="utf-8").splitlines():
            t = line.strip()
            if t and not t.startswith("#"):
                return t
    except Exception:
        pass
    return "0.0.0"


def _is_core_entry(name: str, fetched_dirs) -> bool:
    if name in fetched_dirs:
        return False
    if name in RC.EXCLUDE_FROM_SLIM:
        return False
    if name == RC.COMPONENTS_JSON:
        return False  # regenerated fresh
    if name.startswith(RC.EXCLUDE_DOC_PREFIXES):
        return False
    if name.startswith("."):
        # keep only a small allowlist of dotfiles; drop .git/.venv/.browsers/.setup_done/etc.
        return name in {".gitignore"}
    return True


def build_slim(src_root, out_dir, base_url=DEFAULT_BASE_URL, fetched_dirs=None):
    fetched_dirs = list(fetched_dirs or RC.FETCHED_DIRS)
    src = Path(src_root).resolve()
    out = Path(out_dir).resolve()
    slim = out / "slim"
    comps_out = out / "components"
    if out.exists():
        shutil.rmtree(out)
    slim.mkdir(parents=True)
    comps_out.mkdir(parents=True)
    raven_version = _read_version(src)

    # 1. copy core entries
    copied = []
    for name in sorted(os.listdir(src)):
        if not _is_core_entry(name, fetched_dirs):
            continue
        s = src / name
        d = slim / name
        if s.is_dir():
            shutil.copytree(s, d)
        else:
            shutil.copy2(s, d)
        copied.append(name)

    # 2. pack each fetched component -> deterministic, hash-pinned archive
    components = []
    for name in fetched_dirs:
        sdir = src / name
        if not sdir.is_dir():
            continue
        archive = RC.pack_dir(sdir, arcprefix=name)
        fname = name + RC.ARCHIVE_SUFFIX
        (comps_out / fname).write_bytes(archive)
        components.append({
            "name": name,
            "version": RC.detect_version(name, sdir, raven_version),
            "sha256": RC.sha256_bytes(archive),
            "size": len(archive),
            "unpacked_size": RC.dir_size(sdir),
            "archive": fname,
            "urls": [base_url.rstrip("/") + "/" + fname],
            "unpack_target": name,
        })

    # 3. bake components.json (no timestamps -> re-runnable/deterministic)
    doc = {"schema_version": RC.SCHEMA_VERSION, "raven_version": raven_version,
           "components": components}
    RC.validate_components(doc)
    text = json.dumps(doc, indent=2, sort_keys=True)
    (slim / RC.COMPONENTS_JSON).write_text(text, encoding="utf-8")
    (comps_out / RC.COMPONENTS_JSON).write_text(text, encoding="utf-8")
    # C7: sign the trust root so the slim build carries AUTHORSHIP (not just integrity).
    try:
        import raven_sign
        if raven_sign.available():
            sk, raw, did = raven_sign.ensure_identity()
            sigdoc = {"alg": "ed25519", "did": did, "signer": raw.hex(),
                      "sig": sk.sign((slim / RC.COMPONENTS_JSON).read_bytes()).hex(),
                      "over": "components.json bytes on disk"}
            sigtext = json.dumps(sigdoc, indent=2)
            (slim / "components.sig").write_text(sigtext, encoding="utf-8")
            (comps_out / "components.sig").write_text(sigtext, encoding="utf-8")
    except Exception:
        pass

    # 4. fetch-aware slim launchers (overwrite the copied fat ones)
    (slim / "START_HERE.vbs").write_text(SLIM_VBS, encoding="utf-8")
    (slim / "START_HERE.bat").write_text(SLIM_BAT, encoding="utf-8")

    # sanity: the fetcher + shared lib must be present in slim core
    for must in ("raven_fetch.py", "raven_components.py", "launcher.py", "server.py", "python-embed"):
        if not (slim / must).exists():
            raise SystemExit("CORE MISSING from slim: %s" % must)

    summary = {
        "src": str(src), "out": str(out),
        "fat_size": RC.dir_size(src),
        "slim_size": RC.dir_size(slim),
        "fetched_total": sum(c["size"] for c in components),
        "fetched_unpacked_total": sum(c["unpacked_size"] for c in components),
        "components": [{"name": c["name"], "version": c["version"], "size": c["size"],
                        "sha256": c["sha256"]} for c in components],
        "core_entries": copied,
    }
    return summary


# ---------------- selftest (sandbox-safe, synthetic tree) ----------------
def _selftest() -> int:
    import tempfile
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    work = Path(tempfile.mkdtemp())
    src = work / "fat"; src.mkdir()
    (src / "VERSION").write_text("0.1.0\n", encoding="utf-8")
    (src / "server.py").write_text("# server\n", encoding="utf-8")
    (src / "launcher.py").write_text("# launcher\n", encoding="utf-8")
    # the real fetcher + shared lib must exist in src to be copied to slim
    shutil.copy2(ROOT / "raven_components.py", src / "raven_components.py")
    shutil.copy2(ROOT / "raven_fetch.py", src / "raven_fetch.py")
    (src / "page.html").write_text("<html></html>", encoding="utf-8")
    (src / "DOGFOOD-LEARNINGS-X.md").write_text("dev doc", encoding="utf-8")  # should be excluded
    (src / "wheels").mkdir(); (src / "wheels" / "x.whl").write_bytes(b"BUILDONLY")  # excluded
    (src / "python-embed").mkdir(); (src / "python-embed" / "python.exe").write_bytes(b"PYEXE")
    # synthetic giants
    bdir = src / ".browsers" / "chromium-1223"; bdir.mkdir(parents=True)
    (bdir / "chrome.exe").write_bytes(b"CHROMEBINARY" * 1000)
    vdir = src / ".venv" / "Lib" / "site-packages" / "playwright-1.60.0.dist-info"; vdir.mkdir(parents=True)
    (src / ".venv" / "Lib" / "site-packages" / "playwright").mkdir()
    (src / ".venv" / "Lib" / "site-packages" / "playwright" / "__init__.py").write_bytes(b"PW" * 500)

    s1 = build_slim(src, work / "out1", base_url="https://h/c/")
    slim = work / "out1" / "slim"
    chk("slim EXCLUDES fetched .browsers/.venv", not (slim / ".browsers").exists() and not (slim / ".venv").exists())
    chk("slim EXCLUDES build-only wheels", not (slim / "wheels").exists())
    chk("slim EXCLUDES dev docs", not (slim / "DOGFOOD-LEARNINGS-X.md").exists())
    chk("slim KEEPS python-embed (core, no bootstrap dep)", (slim / "python-embed" / "python.exe").exists())
    chk("slim KEEPS code (server/launcher/page/fetcher)", all(
        (slim / f).exists() for f in ("server.py", "launcher.py", "page.html", "raven_fetch.py", "raven_components.py")))
    doc = json.loads((slim / "components.json").read_text())
    RC.validate_components(doc)
    names = {c["name"]: c for c in doc["components"]}
    chk("components.json has both giants", set(names) == {".browsers", ".venv"})
    chk("version detection: chromium-1223", names[".browsers"]["version"] == "chromium-1223")
    chk("version detection: playwright-1.60.0", names[".venv"]["version"] == "playwright-1.60.0")
    # archive integrity: file on disk matches the pinned hash + size
    for c in doc["components"]:
        ap = work / "out1" / "components" / c["archive"]
        chk("archive %s present + hash matches pin" % c["name"],
            ap.is_file() and RC.sha256_file(ap) == c["sha256"] and ap.stat().st_size == c["size"])
    chk("slim launchers written (fetch-aware)", (slim / "START_HERE.vbs").exists()
        and "raven_fetch" in (slim / "START_HERE.bat").read_text()
        and "hash-verified against the build manifest" in (slim / "START_HERE.bat").read_text())
    chk("slim_size << fat_size", s1["slim_size"] < s1["fat_size"])

    # determinism / re-runnable: second pack -> identical archive hashes
    s2 = build_slim(src, work / "out2", base_url="https://h/c/")
    h1 = {c["name"]: c["sha256"] for c in json.loads((work / "out1" / "slim" / "components.json").read_text())["components"]}
    h2 = {c["name"]: c["sha256"] for c in json.loads((work / "out2" / "slim" / "components.json").read_text())["components"]}
    chk("re-runnable: identical component hashes across two packs", h1 == h2)

    print("\n%d checks passed, 0 failed" % len(res)); return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Produce the RAVEN Desktop-slim distributable.")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--src", default=str(ROOT), help="fat build root (default: this folder)")
    ap.add_argument("--out", default=str(ROOT / "dist"), help="output dir (slim/ + components/)")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    a = ap.parse_args(argv)
    if a.selftest:
        return _selftest()
    summary = build_slim(a.src, a.out, base_url=a.base_url)
    print(json.dumps(summary, indent=2))
    print("\nslim:    %s" % RC.human(summary["slim_size"]))
    print("fat:     %s" % RC.human(summary["fat_size"]))
    print("fetched: %s (archives) / %s (unpacked)" % (
        RC.human(summary["fetched_total"]), RC.human(summary["fetched_unpacked_total"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())

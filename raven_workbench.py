#!/usr/bin/env python3
r"""raven_workbench.py - RAVELET-WORKBENCH-02: the editor's contained source + gate engine.
Net-new piece: load/list/save a ravelet's OWN files (in-place source editing did not exist; the build
path is generative-only). EVERY path is confined to apps/<appid>/ (reuses the hardened-sandbox pattern:
resolve under the app root + relative_to -> traversal OUT is impossible). The gate-on-save REUSES the
existing platform gate (raven_sign.manifest_safe for the declaration/manifest + raven_scrub for the
Layer-1 content safety) -- no new safety logic. Stdlib + the existing modules only.
"""
from __future__ import annotations
import json
from pathlib import Path
import raven_run, raven_sign

# files we never expose/edit through the editor (runtime cruft / not source)
_SKIP_DIRS = {"__pycache__"}
_SKIP_FILES = {"_served_run.log"}
# only the RENDERED surface is scanned by the Layer-1 content scrubber (it is a browser-surface
# scanner; server .py is governed by the process capability + sandbox, not this scrubber).
_SURFACE_EXT = {".html", ".htm"}


def _appdir(appid):
    d = (raven_run.APPS_DIR / (appid or "")).resolve()
    if not appid or not d.is_dir():
        return None
    return d


def _safe(appid, relpath):
    """Resolve relpath INSIDE apps/<appid>/ or raise. The single confinement chokepoint."""
    d = _appdir(appid)
    if d is None:
        raise ValueError("no such ravelet")
    p = (d / (relpath or "")).resolve()
    p.relative_to(d)          # ValueError if the path escapes the ravelet folder (traversal blocked)
    return d, p


def list_files(appid):
    d = _appdir(appid)
    if d is None:
        return {"ok": False, "error": "no_such_ravelet"}
    out = []
    for p in sorted(d.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(d)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        if p.name in _SKIP_FILES:
            continue
        out.append({"path": str(rel).replace("\\", "/"), "bytes": p.stat().st_size})
    return {"ok": True, "app": appid, "files": out}


def get_file(appid, relpath, max_bytes=2_000_000):
    try:
        d, p = _safe(appid, relpath)
    except Exception as e:
        return {"ok": False, "error": "path_denied", "detail": str(e)[:120]}
    if not p.is_file():
        return {"ok": False, "error": "not_found"}
    if p.stat().st_size > max_bytes:
        return {"ok": False, "error": "too_large"}
    try:
        return {"ok": True, "path": relpath, "content": p.read_text(encoding="utf-8", errors="replace")}
    except Exception as e:
        return {"ok": False, "error": "read_failed", "detail": str(e)[:120]}


def save_file(appid, relpath, content, max_bytes=2_000_000):
    try:
        d, p = _safe(appid, relpath)
    except Exception as e:
        return {"ok": False, "error": "path_denied", "detail": str(e)[:120]}
    if content is None or not isinstance(content, str):
        return {"ok": False, "error": "bad_content"}
    if len(content.encode("utf-8")) > max_bytes:
        return {"ok": False, "error": "too_large"}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.parent.resolve().relative_to(d)        # re-confine the parent (defense in depth)
        p.write_text(content, encoding="utf-8")
        return {"ok": True, "path": relpath, "bytes": len(content.encode("utf-8"))}
    except Exception as e:
        return {"ok": False, "error": "write_failed", "detail": str(e)[:120]}


def gate(appid):
    """Re-run the WHOLE ravelet through the EXISTING gate: declaration (manifest_safe) + Layer-1 content
    scrub of the rendered surface. Returns {ok (green), passed, reasons[]}. Reuses platform gate code."""
    d = _appdir(appid)
    if d is None:
        return {"ok": False, "passed": False, "reasons": ["no such ravelet"]}
    reasons = []
    # 1) declaration / manifest gate (the same check verify/install enforce)
    capf = d / "capabilities.json"
    man = None
    if capf.is_file():
        try:
            man = json.loads(capf.read_text(encoding="utf-8"))
        except Exception as e:
            reasons.append("capabilities.json is not valid JSON: %s" % str(e)[:80])
    else:
        # fall back to the manifest the trust registry holds for this app
        try:
            man = {"app": appid, "capabilities": (raven_run._trust().get(appid) or {}).get("capabilities", {})}
        except Exception:
            man = None
    if isinstance(man, dict):
        ok, rs = raven_sign.manifest_safe(man)
        if not ok:
            reasons += ["manifest: " + r for r in rs]
    elif man is not None:
        reasons.append("manifest is not an object")
    # capability-aware: a ravelet that DECLARES network may legitimately call fetch/xhr/ws/etc.; an
    # UNDECLARED one may not. We use this to reconcile the content scrub with the manifest gate below.
    declares_network = isinstance(man, dict) and isinstance(man.get("capabilities"), dict) and ("network" in (man.get("capabilities") or {}))
    # 2) Layer-1 content safety scrub of the rendered surface (existing scanner)
    try:
        import raven_scrub
        for p in d.rglob("*"):
            # PLUGIN-SYSTEM-01: gate the rendered surface AND dropped-in plugin code (plugins/**/*.js),
            # so a plugin cannot smuggle an undeclared capability past the same capability-aware scrub.
            _is_surface = p.suffix.lower() in _SURFACE_EXT
            _is_plugin_js = (p.suffix.lower() == ".js" and "plugins" in p.parts)
            if p.is_file() and (_is_surface or _is_plugin_js) and "__pycache__" not in p.parts:
                txt = p.read_text(encoding="utf-8", errors="ignore")
                for v in raven_scrub._scan_code(p.name, txt):
                    code = v.get("code", "")
                    if declares_network and code.startswith("network_"):
                        continue   # DECLARED network -> network calls allowed (capability-aware). UNDECLARED network is still flagged.
                    reasons.append("%s (%s): %s" % (p.name, code, v.get("detail")))
    except Exception as e:
        reasons.append("content scrub error: %s" % str(e)[:80])
    passed = not reasons
    return {"ok": passed, "passed": passed, "reasons": reasons[:25], "app": appid}


def ai_edit(appid, relpath, request):
    """Preview-mode conversational edit: feed the model the CURRENT file + the change request, get the
    edited file back, save it. EDITS one file in place -- never regenerates the whole app (no clobber).
    Reuses the existing model path (raven_build._default_model_fn). The gate runs separately on Save."""
    g = get_file(appid, relpath)
    if not g.get("ok"):
        return {"ok": False, "error": "load_failed", "detail": g}
    try:
        import raven_build
        sys_msg = ("You edit ONE file of a web app in place. Apply the requested change to the file "
                   "below and return ONLY the complete edited file content -- no commentary, no "
                   "markdown, no code fences.")
        usr_msg = "FILE %s:\n%s\n\nCHANGE:\n%s" % (relpath, g["content"], request or "")
        r = raven_build._default_model_fn([{"role": "system", "content": sys_msg},
                                           {"role": "user", "content": usr_msg}])
    except Exception as e:
        return {"ok": False, "error": "model_unavailable", "detail": str(e)[:120]}
    if not r.get("ok"):
        return {"ok": False, "error": "model_error", "detail": r.get("error")}
    new = (r.get("text") or "").strip()
    if not new:
        return {"ok": False, "error": "empty_model_output"}
    if new.startswith("```"):
        import re as _re
        new = _re.sub(r"^```[a-zA-Z0-9]*\n?", "", new)
        new = _re.sub(r"\n?```\s*$", "", new)
    sv = save_file(appid, relpath, new)
    return {"ok": sv.get("ok"), "saved_path": relpath, "bytes": sv.get("bytes"), "error": sv.get("error")}


def _selftest():
    import tempfile, shutil, os
    n = 0
    def chk(c, l):
        nonlocal n
        assert c, "FAIL: " + l
        n += 1; print("  [pass] " + l)
    tmp = Path(tempfile.mkdtemp(prefix="wb_"))
    global _appdir
    saved = _appdir
    appd = tmp / "demo.app"; (appd).mkdir(parents=True)
    (appd / "index.html").write_text("<!doctype html><html><body><h1>hi</h1></body></html>", encoding="utf-8")
    (appd / "capabilities.json").write_text(json.dumps({"app": "demo.app", "name": "Demo", "version": "1.0.0", "capabilities": {"fs_read": {}}}), encoding="utf-8")
    _appdir = lambda a: appd if a == "demo.app" else None
    try:
        chk(any(f["path"] == "index.html" for f in list_files("demo.app")["files"]), "list_files lists the ravelet's files")
        chk(get_file("demo.app", "index.html")["content"].startswith("<!doctype"), "get_file reads within the folder")
        chk(get_file("demo.app", "../../../../etc/passwd")["error"] == "path_denied", "get_file BLOCKS traversal out of the folder")
        chk(save_file("demo.app", "../escape.txt", "x")["error"] == "path_denied", "save_file BLOCKS traversal out of the folder")
        chk(save_file("demo.app", "note.txt", "hello")["ok"] and (appd / "note.txt").read_text() == "hello", "save_file writes within the folder")
        g = gate("demo.app"); chk(g["ok"] is True, "gate GREEN on a clean ravelet (known cap + clean html)")
        # violating edit: unknown capability -> declaration gate must FAIL (red)
        (appd / "capabilities.json").write_text(json.dumps({"app": "demo.app", "name": "Demo", "version": "1.0.0", "capabilities": {"evilcap": {}}}), encoding="utf-8")
        g2 = gate("demo.app"); chk(g2["ok"] is False and any("evilcap" in r for r in g2["reasons"]), "gate RED on an unknown declared capability (manifest_safe catches it)")
        # capability-aware: DECLARED network -> fetch() is allowed (green)
        (appd / "capabilities.json").write_text(json.dumps({"app": "demo.app", "name": "Demo", "version": "1.0.0", "capabilities": {"network": {}}}), encoding="utf-8")
        (appd / "index.html").write_text("<!doctype html><html><body><script>fetch('http://127.0.0.1/api')</script></body></html>", encoding="utf-8")
        g3 = gate("demo.app"); chk(g3["ok"] is True, "capability-aware: DECLARED network -> fetch() allowed (GREEN)")
        # honesty: UNDECLARED network -> fetch() is STILL flagged (red); the rule was not just disabled
        (appd / "capabilities.json").write_text(json.dumps({"app": "demo.app", "name": "Demo", "version": "1.0.0", "capabilities": {}}), encoding="utf-8")
        g4 = gate("demo.app"); chk(g4["ok"] is False and any("network_fetch" in r for r in g4["reasons"]), "honesty: UNDECLARED network -> fetch() STILL flagged (RED)")
        return n
    finally:
        _appdir = saved; shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    print("raven_workbench.py self-test (confinement + gate reuse)")
    print("\n%d checks passed, 0 failed" % _selftest())

#!/usr/bin/env python3
r"""raven_plugins.py - PLUGIN-SYSTEM-01: the ravelet plugin system.

A PLUGIN is the Type-2 ravelet flavor: a reusable, capability-DECLARING UI/function unit a creator
drops into a host ravelet (not a destination you open). Plugins live in the repo catalog
plugins/<id>/ as plugin.json (manifest: id/name/version/entry/assets/capabilities) + asset files.

add_plugin(host, plugin):
  1. copies the plugin's assets into the HOST ravelet's OWN folder, apps/<appid>/plugins/<id>/
     (FOLDER-CONFINED -- every write is re-checked under the app root; a plugin cannot land outside);
  2. MERGES the plugin's declared capabilities into the host capabilities.json (honest union -- only
     KNOWN capability keys; a plugin cannot smuggle an unknown key);
  3. wires the plugin <script> into the host index.html (+ ensures the host harness exists).

The combined ravelet is then gated by the EXISTING gate (raven_workbench.gate, which now also scans
plugin .js with the same capability-aware scrubber). A plugin therefore CANNOT smuggle an undeclared
capability: its declared caps merge transparently, and its code is scanned -- undeclared network/etc
is still caught and goes RED. No gate weakening; folder-confinement + sandbox unchanged.

Stdlib + existing modules only.
"""
from __future__ import annotations
import json, os, re, shutil, sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import raven_run, raven_workbench

ROOT = Path(__file__).resolve().parent
CATALOG = ROOT / "plugins"
_KNOWN_CAPS = ("network", "fs_read", "fs_write", "camera", "microphone", "process")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
HARNESS_MARK = "RAVEN_PLUGINS_HARNESS"


def _plugin_dir(pid):
    if not _ID_RE.match(pid or ""):
        return None
    d = (CATALOG / pid).resolve()
    try:
        d.relative_to(CATALOG.resolve())
    except ValueError:
        return None
    return d if (d / "plugin.json").is_file() else None


def list_plugins():
    """The catalog of installable plugins (skips _-prefixed = internal/test)."""
    out = []
    if CATALOG.is_dir():
        for d in sorted(CATALOG.iterdir()):
            if not d.is_dir() or d.name.startswith("_") or not (d / "plugin.json").is_file():
                continue
            try:
                m = json.loads((d / "plugin.json").read_text(encoding="utf-8"))
                out.append({"id": m.get("id") or d.name, "name": m.get("name") or d.name,
                            "version": m.get("version"), "capabilities": m.get("capabilities") or {},
                            "description": m.get("description", "")})
            except Exception:
                pass
    return {"ok": True, "plugins": out}


def _ensure_harness(html: str) -> str:
    """Make a host page plugin-ready (idempotent). The template already ships the harness (mark
    present) -> no-op; a bare host gets a generic harness (slot + registry + mount loop + a default
    RAVEN_HOST that targets #msg/#send if present, else no-ops)."""
    if HARNESS_MARK in html:
        return html
    harness = ('<div id="raven-plugin-slot" style="display:flex;flex-wrap:wrap;justify-content:center"></div>\n'
               '<script>/*' + HARNESS_MARK + '*/\n'
               'window.RAVEN_PLUGINS=window.RAVEN_PLUGINS||[];\n'
               'window.RAVEN_HOST=window.RAVEN_HOST||{slot:null,_cbs:[],'
               'setInput:function(t){var m=document.getElementById("msg");if(m)m.value=t;},'
               'submit:function(){var s=document.getElementById("send");if(s)s.click();},'
               'onReply:function(cb){this._cbs.push(cb);},'
               '_fireReply:function(t){this._cbs.forEach(function(cb){try{cb(t);}catch(e){}});}};\n'
               'window.addEventListener("load",function(){var sl=document.getElementById("raven-plugin-slot");'
               'window.RAVEN_HOST.slot=sl;(window.RAVEN_PLUGINS||[]).forEach(function(p){try{p.mount({slot:sl,host:window.RAVEN_HOST});}catch(e){}});});\n'
               '</script>\n')
    if "</body>" in html:
        return html.replace("</body>", harness + "</body>", 1)
    return html + "\n" + harness


def add_plugin(appid, plugin_id):
    appdir = raven_workbench._appdir(appid)
    if appdir is None:
        return {"ok": False, "error": "no_such_ravelet"}
    appdir = appdir.resolve()
    pd = _plugin_dir(plugin_id)
    if pd is None:
        return {"ok": False, "error": "no_such_plugin", "detail": plugin_id}
    man = json.loads((pd / "plugin.json").read_text(encoding="utf-8"))
    pid = man.get("id") or plugin_id
    if not _ID_RE.match(pid):
        return {"ok": False, "error": "bad_plugin_id"}
    entry = man.get("entry")
    if not entry:
        return {"ok": False, "error": "plugin_no_entry"}
    caps = man.get("capabilities") or {}
    bad = [k for k in caps if k not in _KNOWN_CAPS]
    if bad:
        return {"ok": False, "error": "unknown_capability", "detail": bad}

    # 1) copy assets into the HOST ravelet's OWN folder, each write confined under the app root
    dest = (appdir / "plugins" / pid).resolve()
    try:
        dest.relative_to(appdir)
    except ValueError:
        return {"ok": False, "error": "path_denied"}
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    assets = list(dict.fromkeys([entry] + [a for a in (man.get("assets") or []) if a]))
    for a in assets:
        src = (pd / a)
        tgt = (dest / a).resolve()
        try:
            tgt.relative_to(appdir)       # re-confine every asset path (no traversal out)
        except ValueError:
            continue
        if src.is_file():
            tgt.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, tgt)
            copied.append("plugins/%s/%s" % (pid, a))
    shutil.copyfile(pd / "plugin.json", dest / "plugin.json")   # record what was dropped

    # 2) merge declared caps into the host capabilities.json (union; host keeps existing)
    capf = appdir / "capabilities.json"
    host = {"app": appid, "capabilities": {}}
    if capf.is_file():
        try:
            host = json.loads(capf.read_text(encoding="utf-8"))
        except Exception:
            pass
    hc = host.get("capabilities") or {}
    added = []
    for k, v in caps.items():
        if k not in hc:
            hc[k] = v if isinstance(v, dict) else {"justification": str(v)}
            added.append(k)
    host["capabilities"] = hc
    capf.write_text(json.dumps(host, indent=2) + "\n", encoding="utf-8")

    # 3) wire into index.html: ensure harness + inject the plugin <script> (idempotent)
    idx = appdir / "index.html"
    wired = False
    if idx.is_file():
        html = _ensure_harness(idx.read_text(encoding="utf-8"))
        tag = '<script src="plugins/%s/%s"></script>' % (pid, entry)
        if tag not in html:
            html = html.replace("</body>", "  " + tag + "\n</body>", 1) if "</body>" in html else (html + "\n" + tag + "\n")
        idx.write_text(html, encoding="utf-8")
        wired = True

    return {"ok": True, "app": appid, "plugin": pid, "added_capabilities": added,
            "files": copied, "wired_into_index": wired,
            "note": "Plugin dropped into the ravelet's own folder; declared caps merged. Save to re-gate."}


def _selftest():
    import tempfile
    n = 0
    def chk(c, l):
        nonlocal n
        assert c, "FAIL: " + l
        n += 1; print("  [pass] " + l)
    lp = list_plugins()
    chk(lp["ok"] and any(p["id"] == "voice" for p in lp["plugins"]), "catalog lists the voice plugin")
    voice = [p for p in lp["plugins"] if p["id"] == "voice"][0]
    chk("microphone" in voice["capabilities"] and "network" in voice["capabilities"], "voice declares microphone+network")
    chk(_plugin_dir("../../etc") is None and _plugin_dir("no.such") is None, "plugin id traversal/unknown rejected")
    # harness idempotency
    h1 = _ensure_harness("<html><body>x</body></html>")
    chk(HARNESS_MARK in h1 and _ensure_harness(h1) == h1, "harness injected once + idempotent")
    print("\n%d checks passed, 0 failed" % n)
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print(json.dumps(list_plugins(), indent=2))

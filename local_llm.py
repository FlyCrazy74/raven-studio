#!/usr/bin/env python3
r"""local_llm.py - RAVEN module: auto-detect a local LLM server.

Probes the well-known localhost ports for OpenAI-compatible servers (LM Studio,
Ollama, llama.cpp, vLLM). For any that answer GET /v1/models, it reports the
provider, base URL, and loaded model id(s) so your UI can offer a one-click "use
this endpoint" fill.

Design notes:
  - LOCALHOST ONLY, short timeouts -> no hanging, no port scanning of remote hosts.
  - Stdlib only (urllib). No API key sent (a 401 is surfaced as 'auth required').
  - report-only: it never changes your settings; the UI decides what to do with it.
  - NEVER raises: detect() always returns a well-formed dict so a route can't crash.
  - Imports are top-level (incl. concurrent.futures) so no first-time import runs in
    a request-handler thread.

Run standalone:  python local_llm.py            # prints what it finds
                 python local_llm.py --selftest  # offline test against a stub
"""
from __future__ import annotations

import concurrent.futures as _cf
import json
import os
import sys
import urllib.request

LOCAL_TARGETS = [
    ("lmstudio", "http://localhost:1234/v1"),
    ("ollama",   "http://localhost:11434/v1"),
    ("llamacpp", "http://localhost:8080/v1"),
    ("vllm",     "http://localhost:8000/v1"),
]

TIMEOUT = float(os.environ.get("DETECT_TIMEOUT", "4.0"))  # per-probe; tolerant of a busy
# local model server (a loaded LM Studio/Ollama can be slow to answer /v1/models),
# but still bounded so a truly dead port fails reasonably fast. Tune via $DETECT_TIMEOUT.


def _get(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.getcode(), json.loads(r.read().decode("utf-8"))


def probe_one(provider, base_url, timeout=TIMEOUT) -> dict:
    """Probe a single endpoint. Returns a dict describing what's there (or why not)."""
    url = base_url.rstrip("/") + "/models"
    try:
        code, data = _get(url, timeout)
        ids = [m.get("id") for m in (data.get("data") or []) if isinstance(m, dict)]
        return {"provider": provider, "base_url": base_url, "up": True,
                "models": ids, "model": ids[0] if ids else None, "count": len(ids)}
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {"provider": provider, "base_url": base_url, "up": True,
                    "auth_required": True, "models": [], "model": None,
                    "note": "server up but requires an API token"}
        return {"provider": provider, "base_url": base_url, "up": False, "error": "HTTP %s" % e.code}
    except Exception as e:
        return {"provider": provider, "base_url": base_url, "up": False,
                "error": "%s" % type(e).__name__}


def detect(targets=None) -> dict:
    """Probe all known local endpoints CONCURRENTLY (total time ~= one timeout, not N).
    Falls back to SEQUENTIAL if the thread pool misbehaves, and NEVER raises -- always
    returns {any, detected:[...]} so a server route/handler can't crash on it."""
    targets = targets or LOCAL_TARGETS
    results = []
    try:
        with _cf.ThreadPoolExecutor(max_workers=max(1, len(targets))) as ex:
            for fut in [ex.submit(probe_one, t[0], t[1]) for t in targets]:
                try:
                    results.append(fut.result())
                except Exception:
                    pass
    except Exception:
        results = []
        for prov, url in targets:          # sequential fallback (no nested thread pool)
            try:
                results.append(probe_one(prov, url))
            except Exception:
                pass
    found = [r for r in results if r.get("up")]
    return {"any": bool(found), "detected": found}


def _selftest() -> int:
    """Offline test: spin up a stub /v1/models server and confirm detect() finds it."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Stub(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path.endswith("/models"):
                b = json.dumps({"data": [{"id": "test-model-7b"}]}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b)))
                self.end_headers(); self.wfile.write(b)
            else:
                self.send_response(404); self.end_headers()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    n = 0
    r = detect([("teststub", "http://127.0.0.1:%d/v1" % port), ("dead", "http://localhost:9")])
    assert r["any"] is True; n += 1; print("  [pass] detect finds the live stub")
    assert r["detected"][0]["model"] == "test-model-7b"; n += 1; print("  [pass] reports model id")
    assert all(d["base_url"] != "http://localhost:9" for d in r["detected"]); n += 1; print("  [pass] dead port excluded")
    r2 = detect([("dead", "http://localhost:9")])
    assert r2["any"] is False; n += 1; print("  [pass] nothing running -> any False")
    httpd.shutdown(); httpd.server_close()
    print("\n%d checks passed, 0 failed" % n)
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    out = detect()
    print(json.dumps(out, indent=2))
    if not out["any"]:
        print("\n(no local LLM detected — start LM Studio / Ollama / llama.cpp / vLLM and retry)")

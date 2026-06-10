#!/usr/bin/env python3
r"""llm_chat.py - RAVEN module: chat with a loaded local LLM.

Sends an OpenAI-compatible /v1/chat/completions request to a local model endpoint
(the one local_llm.detect() found, or one you pass in) and returns the reply text.
Stdlib only. Works with LM Studio / Ollama / llama.cpp / vLLM and any OpenAI-compatible
server. If the endpoint needs a token, pass api_key.

Run standalone:  python llm_chat.py "your prompt"     # uses auto-detected endpoint
                 python llm_chat.py --selftest          # offline test against a stub
"""
from __future__ import annotations

import json
import sys
import urllib.request
import urllib.error


def chat(messages, base_url=None, model=None, api_key=None, temperature=0.4, timeout=120):
    """Send a chat completion. `messages` = [{"role","content"}, ...].
    If base_url/model are None, auto-detects a local server. Returns (text, info)."""
    if not base_url or not model:
        import local_llm
        d = local_llm.detect()
        if not d["any"]:
            return None, {"ok": False, "error": "no local LLM detected — start one and retry"}
        first = d["detected"][0]
        base_url = base_url or first["base_url"]
        model = model or first.get("model") or "local-model"

    url = base_url.rstrip("/") + "/chat/completions"
    payload = {"model": model, "messages": messages, "temperature": temperature}
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read().decode("utf-8"))
        text = resp["choices"][0]["message"]["content"]
        usage = resp.get("usage") or {}
        return text, {"ok": True, "model": model, "base_url": base_url, "usage": usage}
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8")[:200]
        except Exception:
            pass
        hint = " (endpoint may require an API key)" if e.code == 401 else ""
        return None, {"ok": False, "error": "HTTP %s%s" % (e.code, hint), "detail": body}
    except Exception as e:
        return None, {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:160])}


def chat_turn(message, history=None, system=None, base_url=None, model=None, api_key=None) -> dict:
    """Convenience wrapper for a UI turn. Returns a JSON-able dict."""
    msgs = []
    if system:
        msgs.append({"role": "system", "content": system})
    for h in (history or []):
        if h.get("role") in ("user", "assistant") and h.get("content"):
            msgs.append({"role": h["role"], "content": h["content"]})
    msgs.append({"role": "user", "content": message})
    text, info = chat(msgs, base_url=base_url, model=model, api_key=api_key)
    if text is None:
        return {"ok": False, "error": info.get("error"), "detail": info.get("detail", "")}
    return {"ok": True, "reply": text, "model": info.get("model"), "usage": info.get("usage", {})}


def _selftest() -> int:
    """Offline test against a stub /v1/chat/completions server."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Stub(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            _ = self.rfile.read(n)
            b = json.dumps({"choices": [{"message": {"role": "assistant",
                "content": "stub reply"}}], "usage": {"total_tokens": 5}}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(b)))
            self.end_headers(); self.wfile.write(b)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/v1" % port
    n = 0
    r = chat_turn("hello", base_url=base, model="stub")
    assert r["ok"] is True; n += 1; print("  [pass] chat_turn ok")
    assert r["reply"] == "stub reply"; n += 1; print("  [pass] returns reply text")
    r2 = chat_turn("hi", base_url="http://localhost:9", model="x")
    assert r2["ok"] is False; n += 1; print("  [pass] dead endpoint -> ok False (no hang)")
    httpd.shutdown(); httpd.server_close()
    print("\n%d checks passed, 0 failed" % n)
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    prompt = " ".join(a for a in sys.argv[1:] if not a.startswith("-")) or "Say hello in one short sentence."
    out = chat_turn(prompt)
    print(json.dumps(out, indent=2) if not out.get("ok") else out["reply"])

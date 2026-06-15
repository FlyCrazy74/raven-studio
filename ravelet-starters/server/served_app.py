#!/usr/bin/env python3
"""served_app.py - minimal server-backed Ravelet backend (mirrors Ava's shape).
Serves index.html + PWA assets and answers POST api/echo. Binds loopback only.
Run: python served_app.py --port 8801   |   python served_app.py --selftest
The 'process' capability authorizes Studio to launch this; 'network' authorizes the page's
loopback call. Studio assigns the port at launch.
"""
from __future__ import annotations
import argparse, json, sys, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, body, ct="application/json"):
        if isinstance(body, (dict, list)): body = json.dumps(body)
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code); self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data))); self.end_headers()
        try: self.wfile.write(data)
        except Exception: pass
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, (ROOT / "index.html").read_text(encoding="utf-8"), "text/html; charset=utf-8")
        if self.path == "/manifest.webmanifest":
            return self._send(200, (ROOT / "manifest.webmanifest").read_text(encoding="utf-8"), "application/manifest+json")
        if self.path == "/api/ping":
            return self._send(200, {"ok": True, "app": "raven.starter.server"})
        return self._send(404, {"error": "not found"})
    def do_POST(self):
        if self.path == "/api/echo":
            n = int(self.headers.get("Content-Length", 0))
            b = json.loads(self.rfile.read(n).decode("utf-8")) if n > 0 else {}
            msg = str(b.get("message", ""))[:1000]
            return self._send(200, {"echo": msg})
        return self._send(404, {"error": "not found"})

def make_server(port=0):
    s = ThreadingHTTPServer(("127.0.0.1", port), H)
    return s, s.server_address[1]

def _selftest():
    s, port = make_server(0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    pg = urllib.request.urlopen(base + "/", timeout=5).read().decode()
    assert "<input" in pg and "Server-backed" in pg
    rq = urllib.request.Request(base + "/api/echo",
        data=json.dumps({"message": "hi"}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    a = json.loads(urllib.request.urlopen(rq, timeout=10).read().decode())
    assert a.get("echo") == "hi"
    print("served_app selftest OK on port", port)
    return 0

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(_selftest())
    srv, port = make_server(args.port)
    print("serving on 127.0.0.1:%d" % port)
    srv.serve_forever()

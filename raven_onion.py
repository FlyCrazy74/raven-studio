#!/usr/bin/env python3
r"""raven_onion.py - RAVEN-TORVIEW-01: open / read / interact with .onion addresses NATIVELY, over the
SAME Tor client RAVEN already runs to serve hidden services (raven_share.SHARES.tor). No second Tor,
no bundled Tor Browser. Two primitives:

  fetch(url, method, body)  -> HTTP(S) over the existing Tor SOCKS5 proxy (SOCKS5h: the PROXY resolves
                               the .onion). The AI-callable read/interact primitive. ONION-ONLY.
  render(url)               -> a DEDICATED Tor-routed Chromium context (Playwright + --proxy-server=
                               socks5://127.0.0.1:<socksport>) that loads the REAL visitor page and
                               returns rendered HTML + a screenshot. ONLY this context is routed through
                               Tor; the rest of Studio stays direct.

SCOPE / HARD LINE: onion-only. Any non-.onion host is refused. This is the narrow, no-grant carve-out:
it cannot reach the local network or arbitrary clearnet, so it does not need a capability grant. Stdlib
for fetch (own minimal SOCKS5h client); Playwright (already bundled) for render. Reuses the running Tor.
"""
from __future__ import annotations
import socket, struct, json, ssl
from urllib.parse import urlparse

ONION_SUFFIX = ".onion"


def _is_onion(host) -> bool:
    h = (host or "").strip().lower()
    if not h or h.startswith("["):
        return False
    if ":" in h:
        h = h.split(":", 1)[0]
    return h.endswith(ONION_SUFFIX) and len(h) > len(ONION_SUFFIX)


def _socks_port(start_if_needed=True):
    """The existing Tor's SOCKS port (raven_share.SHARES.tor). Ensures tor is up so onions resolve.
    Reuses the one Tor RAVEN already runs -- never starts a second."""
    import raven_share
    tor = raven_share.SHARES.tor
    if start_if_needed and (not tor.is_running() or not tor.socks_port):
        tor.start()
    if not tor.socks_port:
        raise RuntimeError("tor SOCKS port unavailable")
    return tor.socks_port


def _recvn(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise OSError("socks5 short read")
        buf += chunk
    return buf


def _socks5_connect(proxy_host, proxy_port, dest_host, dest_port, timeout=30):
    """TCP to dest_host:dest_port THROUGH the SOCKS5 proxy, asking the PROXY to resolve the hostname
    (SOCKS5h, ATYP=domain) -- required for .onion. Returns a connected socket."""
    s = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    try:
        s.sendall(b"\x05\x01\x00")                       # VER=5, 1 method, NO-AUTH
        resp = _recvn(s, 2)
        if resp[0:1] != b"\x05" or resp[1:2] != b"\x00":
            raise OSError("socks5 no-auth rejected: %r" % resp)
        host_b = dest_host.encode("ascii")
        if len(host_b) > 255:
            raise OSError("hostname too long")
        req = b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b + struct.pack(">H", dest_port)
        s.sendall(req)
        rep = _recvn(s, 4)
        if rep[1:2] != b"\x00":
            raise OSError("socks5 connect failed, REP=%d" % rep[1])
        atyp = rep[3:4]
        if atyp == b"\x01":
            _recvn(s, 4)
        elif atyp == b"\x04":
            _recvn(s, 16)
        elif atyp == b"\x03":
            ln = _recvn(s, 1)[0]; _recvn(s, ln)
        _recvn(s, 2)                                      # bound port
        return s
    except Exception:
        try: s.close()
        except Exception: pass
        raise


def _dechunk(b):
    out = b""; i = 0
    try:
        while i < len(b):
            j = b.find(b"\r\n", i)
            if j < 0:
                break
            n = int(b[i:j].split(b";")[0], 16)
            if n == 0:
                break
            out += b[j + 2:j + 2 + n]; i = j + 2 + n + 2
    except Exception:
        return b
    return out


def fetch(url, method="GET", body=None, headers=None, timeout=30, max_bytes=2_000_000):
    """HTTP(S) GET/POST to a .onion over the existing Tor SOCKS proxy. ONION-ONLY. The AI-callable
    read/interact primitive. Returns {ok, status, headers, body, via}."""
    url = url or ""
    u = urlparse(url if "://" in url else ("http://" + url))
    if u.scheme not in ("http", "https"):
        return {"ok": False, "error": "bad_scheme", "reason": "only http/https onion URLs"}
    if not _is_onion(u.hostname or ""):
        return {"ok": False, "error": "not_onion", "reason": "this tool only opens .onion addresses"}
    port = u.port or (443 if u.scheme == "https" else 80)
    path = u.path or "/"
    if u.query:
        path += "?" + u.query
    try:
        sp = _socks_port()
    except Exception as e:
        return {"ok": False, "error": "tor_unavailable", "reason": str(e)}
    sock = None
    try:
        sock = _socks5_connect("127.0.0.1", sp, u.hostname, port, timeout=timeout)
        sock.settimeout(timeout)
        if u.scheme == "https":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
            sock = ctx.wrap_socket(sock, server_hostname=u.hostname)
        data = body
        if data is not None and not isinstance(data, (bytes, bytearray)):
            data = json.dumps(data).encode("utf-8")
        hdrs = {"Host": u.hostname, "User-Agent": "RAVEN-onion/1.0", "Accept": "*/*", "Connection": "close"}
        if headers:
            hdrs.update(headers)
        if data is not None:
            hdrs.setdefault("Content-Type", "application/json")
            hdrs["Content-Length"] = str(len(data))
        req = ("%s %s HTTP/1.1\r\n" % (method.upper(), path)).encode("ascii")
        for k, v in hdrs.items():
            req += ("%s: %s\r\n" % (k, v)).encode("ascii")
        req += b"\r\n"
        if data is not None:
            req += data
        sock.sendall(req)
        raw = b""
        while len(raw) < max_bytes:
            try:
                chunk = sock.recv(65536)
            except Exception:
                break
            if not chunk:
                break
            raw += chunk
        head, _, bodyb = raw.partition(b"\r\n\r\n")
        parts = head.split(b"\r\n", 1)[0].decode("latin1", "replace").split(" ")
        status = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
        rheaders = {}
        for hl in head.split(b"\r\n")[1:]:
            if b":" in hl:
                k, v = hl.split(b":", 1)
                rheaders[k.decode("latin1").strip().lower()] = v.decode("latin1").strip()
        if rheaders.get("transfer-encoding", "").lower() == "chunked":
            bodyb = _dechunk(bodyb)
        return {"ok": True, "status": status, "headers": rheaders,
                "body": bodyb.decode("utf-8", "replace"), "via": "tor-socks:%d" % sp}
    except Exception as e:
        return {"ok": False, "error": "http_failed", "reason": str(e)}
    finally:
        try:
            if sock: sock.close()
        except Exception:
            pass


def render(url, timeout=45000, width=480, height=853):
    """Open the onion in a DEDICATED Tor-routed Chromium context (Playwright + SOCKS proxy) and return
    {ok, status, title, html, screenshot}. ONLY this context routes through Tor."""
    url = url or ""
    u = urlparse(url if "://" in url else ("http://" + url))
    if not _is_onion(u.hostname or ""):
        return {"ok": False, "error": "not_onion", "reason": "this tool only opens .onion addresses"}
    try:
        sp = _socks_port()
    except Exception as e:
        return {"ok": False, "error": "tor_unavailable", "reason": str(e)}
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        return {"ok": False, "error": "playwright_unavailable", "reason": str(e)}
    import tempfile, os, time
    shot = os.path.join(tempfile.gettempdir(), "onion_render_%d.png" % int(time.time()))
    full = url if "://" in url else ("http://" + url)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=["--proxy-server=socks5://127.0.0.1:%d" % sp])
            ctx = browser.new_context(viewport={"width": width, "height": height})
            page = ctx.new_page()
            resp = page.goto(full, wait_until="domcontentloaded", timeout=timeout)
            try:
                page.wait_for_timeout(1500)
            except Exception:
                pass
            title = page.title()
            html = page.content()
            try:
                page.screenshot(path=shot)
            except Exception:
                shot = None
            status = resp.status if resp else 0
            browser.close()
            return {"ok": True, "status": status, "title": title,
                    "html": html[:200000], "screenshot": shot, "via": "tor-socks:%d" % sp}
    except Exception as e:
        return {"ok": False, "error": "render_failed", "reason": str(e), "screenshot": None}


import threading as _threading
import http.server as _http

_PROXIES = {}          # port -> (httpd, onion-host)
_PLOCK = _threading.Lock()


def _free_port():
    sk = socket.socket(); sk.bind(("127.0.0.1", 0)); p = sk.getsockname()[1]; sk.close(); return p


def onion_for_app(app):
    """The live .onion currently hosting `app` (from raven_share active shares), or None."""
    try:
        import raven_share
        for sh in raven_share.SHARES.status().get("shares", []):
            if sh.get("app") == app:
                return sh.get("onion")
    except Exception:
        pass
    return None


class _TorProxyHandler(_http.BaseHTTPRequestHandler):
    """Relays every request to a fixed .onion over the EXISTING Tor (reuses fetch()). Bound to its OWN
    loopback port so the onion page runs on its own origin -- isolated from Studio's control plane."""
    def log_message(self, *a):
        pass

    def _relay(self, method):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else None
            url = self.server.onion_base.rstrip("/") + self.path
            r = fetch(url, method=method, body=body, timeout=150)
            if not r.get("ok"):
                payload = json.dumps({"error": "tor_proxy_failed", "detail": r.get("error")}).encode()
                self.send_response(502); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload))); self.end_headers(); self.wfile.write(payload); return
            data = (r.get("body") or "").encode("utf-8", "replace")
            ctype = r["headers"].get("content-type", "text/html; charset=utf-8")
            self.send_response(r.get("status") or 200)
            self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data)
        except Exception as e:
            try:
                self.send_response(502); self.end_headers(); self.wfile.write(str(e).encode())
            except Exception:
                pass

    def do_GET(self):
        self._relay("GET")

    def do_POST(self):
        self._relay("POST")


def start_view(onion):
    """Start a localhost reverse-proxy on its OWN port that relays to the .onion over the EXISTING Tor.
    The pane's iframe loads THIS url (own origin -> isolated from Studio's APIs, can still talk to its
    own proxy). ONION-ONLY. Returns {ok, url, onion, port}."""
    host = (onion or "").strip().lower()
    for pre in ("http://", "https://"):
        if host.startswith(pre):
            host = host[len(pre):]
    host = host.split("/")[0]
    if not _is_onion(host):
        return {"ok": False, "error": "not_onion"}
    try:
        _socks_port()
    except Exception as e:
        return {"ok": False, "error": "tor_unavailable", "reason": str(e)}
    with _PLOCK:
        for port, (httpd, ob) in _PROXIES.items():
            if ob == host:
                return {"ok": True, "url": "http://127.0.0.1:%d/" % port, "onion": host, "port": port, "reused": True}
        port = _free_port()
        httpd = _http.ThreadingHTTPServer(("127.0.0.1", port), _TorProxyHandler)
        httpd.onion_base = "http://" + host
        _threading.Thread(target=httpd.serve_forever, daemon=True).start()
        _PROXIES[port] = (httpd, host)
    return {"ok": True, "url": "http://127.0.0.1:%d/" % port, "onion": host, "port": port, "reused": False}


def stop_view(port=None, onion=None):
    h = (onion or "").strip().lower().split("/")[0] if onion else None
    with _PLOCK:
        targets = [p for p, (hd, ob) in _PROXIES.items() if (port and int(port) == p) or (h and ob == h)]
        for p in targets:
            hd, ob = _PROXIES.pop(p)
            try:
                hd.shutdown(); hd.server_close()
            except Exception:
                pass
    return {"ok": True, "stopped": targets}


def _selftest():
    n = 0
    def chk(c, l):
        nonlocal n
        assert c, "FAIL: " + l
        n += 1; print("  [pass] " + l)
    chk(_is_onion("abcd1234.onion"), "bare .onion recognized")
    chk(_is_onion("abcd1234.onion:80"), ".onion with port recognized")
    chk(not _is_onion("example.com"), "clearnet host rejected")
    chk(not _is_onion("127.0.0.1"), "loopback rejected")
    chk(not _is_onion(".onion"), "empty onion label rejected")
    r = fetch("http://example.com/")
    chk(r["ok"] is False and r["error"] == "not_onion", "fetch REFUSES clearnet (onion-only scope)")
    r2 = fetch("https://1.1.1.1/")
    chk(r2["ok"] is False and r2["error"] == "not_onion", "fetch REFUSES raw IP (onion-only scope)")
    r3 = fetch("ftp://x.onion/")
    chk(r3["ok"] is False and r3["error"] == "bad_scheme", "fetch REFUSES non-http scheme")
    rr = render("http://example.com/")
    chk(rr["ok"] is False and rr["error"] == "not_onion", "render REFUSES clearnet (onion-only scope)")
    sv = start_view("example.com")
    chk(sv["ok"] is False and sv["error"] == "not_onion", "start_view REFUSES clearnet (onion-only scope)")
    return n


if __name__ == "__main__":
    print("raven_onion.py self-test (TORVIEW: onion-only scope guard)")
    print("\n%d checks passed, 0 failed" % _selftest())

#!/usr/bin/env python3
r"""egress_policy.py - RAVEN C8: the ONE outbound-egress screen, shared by the MCP gate
(mcp_gate) and the app network capability APIs (capabilities.net_fetch / net_post).

SSRF / private-range blocking + host-allowlist matching in one place:
  * is_internal(host) - LITERAL screen (name or IP): localhost/.local, RFC1918, link-local
    (incl. the 169.254.169.254 metadata IP), reserved, unspecified. (No DNS; offline-safe.) This
    is exactly the C2 gate's prior `_is_internal`, so mcp_gate delegating to it changes nothing.
  * screen(url, allowlist, allow_loopback) - the FULL screen for net_post: must be allowlisted,
    then must NOT be internal by name, literal IP, OR best-effort DNS resolution (closes the
    name-resolves-to-private SSRF) -- internal is blocked EVEN when allowlisted. A narrow,
    explicit, OFF-BY-DEFAULT loopback exemption exists only for RAVEN's own local test endpoints.

Stdlib only. Run: python egress_policy.py --selftest
"""
from __future__ import annotations
import ipaddress, os, socket, sys
from urllib.parse import urlparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _ip_internal(ip) -> bool:
    try:
        a = ipaddress.ip_address(ip)
        return a.is_loopback or a.is_private or a.is_link_local or a.is_reserved or a.is_unspecified
    except ValueError:
        return False


def is_internal(host) -> bool:
    """LITERAL internal-target screen by name or IP (no DNS). Matches the C2 gate's prior check."""
    if not host:
        return True
    h = host.lower()
    if h in ("localhost", "localhost.localdomain") or h.endswith(".localhost") or h.endswith(".local"):
        return True
    return _ip_internal(h)


def is_loopback(host) -> bool:
    if not host:
        return True
    h = host.lower()
    if h == "localhost" or h.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _resolves_internal(host) -> bool:
    """Best-effort: does host RESOLVE to any internal IP? (closes DNS-rebinding SSRF). Resolution
    failure -> False (fail-open) so offline/air-gapped flows aren't broken; the literal is_internal
    screen is the primary deterministic guard."""
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return False
    return any(_ip_internal(sa[0]) for *_, sa in infos)


def host_allowed(host, allowlist) -> bool:
    """Exact host-allowlist match (same semantics as the C2 gate's egress list). No wildcards."""
    return bool(host) and bool(allowlist) and host in set(allowlist)


def screen(url, allowlist, allow_loopback=False) -> dict:
    """Screen an outbound target -> {ok, host, reason?, exempt?}. Allowlisted first; then internal
    is blocked (by name, literal IP, or resolution) EVEN when allowlisted, save an explicit
    off-by-default loopback exemption for RAVEN's own test endpoints."""
    host = (urlparse(str(url)).hostname or "").lower()
    if not host:
        return {"ok": False, "host": host, "reason": "no_host_in_url"}
    if not host_allowed(host, allowlist):
        return {"ok": False, "host": host, "reason": "host_not_in_allowlist"}
    if is_internal(host) or _resolves_internal(host):
        if allow_loopback and is_loopback(host):
            return {"ok": True, "host": host, "exempt": "loopback_test_mode"}
        return {"ok": False, "host": host, "reason": "ssrf_blocked_internal_address"}
    return {"ok": True, "host": host}


def _selftest() -> int:
    res = []
    def chk(n, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + n); assert ok, n
    chk("loopback IP internal", is_internal("127.0.0.1"))
    chk("RFC1918 internal", is_internal("10.1.2.3") and is_internal("192.168.1.1"))
    chk("link-local / metadata internal", is_internal("169.254.169.254"))
    chk("localhost name internal", is_internal("localhost"))
    chk("public host NOT internal", (not is_internal("example.com")) and (not is_internal("93.184.216.34")))
    chk("allowlist exact match only", host_allowed("api.x.com", ["api.x.com"]) and not host_allowed("evil.com", ["api.x.com"]))
    chk("screen: allowlisted public host -> ok", screen("https://api.x.com/p", ["api.x.com"])["ok"])
    chk("screen: off-allowlist -> denied", screen("https://evil.com/p", ["api.x.com"])["reason"] == "host_not_in_allowlist")
    chk("screen: allowlisted PRIVATE IP still SSRF-blocked", screen("http://10.0.0.5/p", ["10.0.0.5"])["reason"].startswith("ssrf"))
    chk("screen: allowlisted METADATA IP blocked", screen("http://169.254.169.254/latest", ["169.254.169.254"])["reason"].startswith("ssrf"))
    chk("screen: localhost blocked by DEFAULT (no exemption)", screen("http://localhost/p", ["localhost"])["reason"].startswith("ssrf"))
    chk("screen: loopback exemption allows 127.0.0.1 (test mode)", screen("http://127.0.0.1/p", ["127.0.0.1"], allow_loopback=True)["ok"])
    chk("screen: loopback exemption does NOT allow private IP", not screen("http://10.0.0.5/p", ["10.0.0.5"], allow_loopback=True)["ok"])
    print("\n%d checks passed, 0 failed" % len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

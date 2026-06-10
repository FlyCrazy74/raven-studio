#!/usr/bin/env python3
r"""mcp_gate.py - RAVEN's POLICY GATE for MCP tool calls (the outbound-containment keystone).

Every tool call is checked BEFORE it executes, in order:
  (1) re-validate the server (rug-pull): current tool set must match the captured baseline,
      else the server is treated as severed (CVE-2025-54136 class). Tool DESCRIPTIONS are
      UNTRUSTED -- trust derives from the user enabling a known server, not tool metadata.
  (2) enabled?  unknown/disabled/unmapped tool -> deny (default deny).
  (3) capability granted? (ties to C1 grants: fs_read/fs_write/network).
  (4) schema valid? strict check of the args vs the tool's advertised inputSchema
      (reject missing/extra/wrong-type fields; also uses jsonschema when available).
  (5) in scope? fs path within the working dir; network host not localhost/internal (SSRF)
      and in the egress allowlist (air-gapped by default = empty allowlist + network tool off).
  (6) human approval for state-changing / high-risk ops (writes, network); read-only passes.
  -> allow, or deny with a clear reason. EVERY decision is logged (whitelisted; no secrets).

HONEST SCOPE: this is behavioral / tool-layer containment -- real for an AI that goes through
RAVEN's MCP + gate. It is NOT OS-proof: a local stdio server runs as a child process with
RAVEN's privileges (Phase-2 AppContainer). Default mode = enforce (deny on violation);
audit-only mode logs without blocking. The gate fails SOFT -- an errored gate denies, never
crashes the app.

Stdlib only. Run:  python mcp_gate.py --selftest
"""
from __future__ import annotations
import hashlib, ipaddress, json, os, time
from pathlib import Path
from urllib.parse import urlparse
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sealed_store

ROOT = Path(__file__).resolve().parent
POLICY_PATH = ROOT / "mcp_policy.json"
AUDIT_PATH = ROOT / "mcp_audit.json"
AUDIT_MAX = 500

DEFAULT_TOOLS = {
    "echo":      {"capability": None,       "state_changing": False, "network": False, "enabled": True},
    "fs_list":   {"capability": "fs_read",  "state_changing": False, "network": False, "enabled": True},
    "fs_read":   {"capability": "fs_read",  "state_changing": False, "network": False, "enabled": True},
    "fs_write":  {"capability": "fs_write", "state_changing": True,  "network": False, "enabled": True},
    "web_fetch": {"capability": "network",  "state_changing": True,  "network": True,  "enabled": False},
}
PATH_ARGS = ("path", "subpath")


def signature(catalog):
    items = sorted((t.get("name", ""), json.dumps(t.get("inputSchema") or {}, sort_keys=True))
                   for t in (catalog or []))
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()[:16]


def _is_internal(host):
    if not host:
        return True
    h = host.lower()
    if h in ("localhost", "localhost.localdomain") or h.endswith(".localhost") or h.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_unspecified
    except ValueError:
        return False


def _validate_schema(args, schema):
    if not isinstance(args, dict):
        return "arguments must be an object"
    props = (schema or {}).get("properties") or {}
    for k in args:
        if k not in props:
            return "unexpected field: %r" % k
    for req in (schema or {}).get("required") or []:
        if req not in args:
            return "missing required field: %r" % req
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
    for k, v in args.items():
        t = props.get(k, {}).get("type")
        if t in types and not isinstance(v, types[t]):
            return "field %r must be %s" % (k, t)
    try:
        import jsonschema
        jsonschema.validate(args, schema or {})
    except ImportError:
        pass
    except Exception as e:
        return "schema: " + str(e).splitlines()[0][:80]
    return None


class Policy:
    def __init__(self, policy_path=POLICY_PATH, audit_path=AUDIT_PATH):
        self.policy_path = Path(policy_path)
        self.audit_path = Path(audit_path)
        self.tools = {k: dict(v) for k, v in DEFAULT_TOOLS.items()}
        self.enforce = True
        self.egress = []
        self.baseline = None
        self._load()

    def _load(self):
        try:
            raw = sealed_store.read_store_text(self.policy_path)
            d = json.loads(raw) if raw else {}
            for t, on in (d.get("enabled") or {}).items():
                if t in self.tools:
                    self.tools[t]["enabled"] = bool(on)
            self.enforce = bool(d.get("enforce", True))
            self.egress = list(d.get("egress") or [])
        except Exception:
            pass

    def _save(self):
        try:
            sealed_store.write_store_text(self.policy_path, json.dumps({
                "enabled": {t: self.tools[t]["enabled"] for t in self.tools},
                "enforce": self.enforce, "egress": self.egress}, indent=2))
        except Exception:
            pass

    def set_enabled(self, tool, on):
        if tool in self.tools:
            self.tools[tool]["enabled"] = bool(on); self._save()
        return self.enabled_tools()

    def set_enforce(self, on):
        self.enforce = bool(on); self._save()

    def add_egress(self, host):
        if host and host not in self.egress:
            self.egress.append(host); self._save()

    def enabled_tools(self):
        return {t: dict(self.tools[t]) for t in self.tools}

    def set_baseline(self, catalog):
        self.baseline = signature(catalog)
        return self.baseline

    def _audit(self, entry):
        try:
            log = []
            if self.audit_path.exists():
                log = json.loads(self.audit_path.read_text(encoding="utf-8"))
                if not isinstance(log, list):
                    log = []
            log.append(entry)
            self.audit_path.write_text(json.dumps(log[-AUDIT_MAX:]), encoding="utf-8")
        except Exception:
            pass

    def audit_tail(self, n=50):
        try:
            log = json.loads(self.audit_path.read_text(encoding="utf-8"))
            return log[-n:] if isinstance(log, list) else []
        except Exception:
            return []

    def _arg_summary(self, args):
        out = {}
        for k, v in (args or {}).items():
            if isinstance(v, (int, float, bool)):
                out[k] = v
            else:
                s = str(v)
                out[k] = (s[:40] + "…") if len(s) > 40 else s
        return out

    def _decide(self, tool, decision, reason, args):
        e = {"trace": "%08x" % (int(time.time() * 1000) & 0xffffffff), "ts": int(time.time()),
             "tool": tool, "args": self._arg_summary(args), "decision": decision, "reason": reason,
             "mode": "enforce" if self.enforce else "audit"}
        self._audit(e)
        return {"decision": decision, "reason": reason, "tool": tool, "trace": e["trace"],
                "enforced": self.enforce, "blocked": (decision == "deny" and self.enforce)}

    def check(self, tool, args, *, granted, workdir, catalog, approved=False):
        try:
            args = args or {}
            granted = granted or {}
            cat_by = {t.get("name"): t for t in (catalog or [])}
            if self.baseline is not None and signature(catalog or []) != self.baseline:
                return self._decide(tool, "deny", "server_revalidation_failed (tool set changed mid-session -- severed)", args)
            spec = self.tools.get(tool)
            if spec is None or tool not in cat_by:
                return self._decide(tool, "deny", "tool_not_registered", args)
            if not spec["enabled"]:
                return self._decide(tool, "deny", "tool_disabled", args)
            cap = spec["capability"]
            if cap and not granted.get(cap):
                return self._decide(tool, "deny", "capability_not_granted: " + cap, args)
            err = _validate_schema(args, cat_by[tool].get("inputSchema") or {})
            if err:
                return self._decide(tool, "deny", "schema_invalid: " + err, args)
            if not spec["network"]:
                wd = os.path.abspath(workdir or ".")
                for a in PATH_ARGS:
                    if a in args:
                        p = os.path.abspath(os.path.join(wd, str(args[a])))
                        try:
                            same = os.path.commonpath([p, wd]) == wd
                        except Exception:
                            same = False
                        if not same:
                            return self._decide(tool, "deny", "out_of_scope_path: " + a, args)
            else:
                host = urlparse(str(args.get("url", ""))).hostname
                if _is_internal(host):
                    return self._decide(tool, "deny", "ssrf_blocked (localhost/internal address)", args)
                if not self.egress or host not in self.egress:
                    return self._decide(tool, "deny", "egress_not_allowed: " + str(host), args)
            if spec["state_changing"] and not approved:
                return self._decide(tool, "deny", "approval_required (state-changing op needs user confirm)", args)
            return self._decide(tool, "allow", "ok", args)
        except Exception as e:
            return self._decide(tool, "deny", "gate_error: " + type(e).__name__, args)


CAT = [
    {"name": "echo", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "fs_read", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"name": "fs_write", "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}},
    {"name": "web_fetch", "inputSchema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
]


def _selftest() -> int:
    import tempfile
    td = tempfile.mkdtemp(); wd = os.path.join(td, "wd"); os.makedirs(wd)
    P = Policy(policy_path=os.path.join(td, "pol.json"), audit_path=os.path.join(td, "aud.json"))
    P.set_baseline(CAT)
    res = []

    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    chk("echo allowed (no capability, read-only)",
        P.check("echo", {"text": "hi"}, granted={}, workdir=wd, catalog=CAT)["decision"] == "allow")
    chk("unknown tool denied (not registered/advertised)",
        P.check("surprise", {}, granted={}, workdir=wd, catalog=CAT)["reason"] == "tool_not_registered")
    chk("fs_read denied without fs_read grant",
        P.check("fs_read", {"path": "a.txt"}, granted={}, workdir=wd, catalog=CAT)["reason"].startswith("capability_not_granted"))
    chk("fs_read allowed with fs_read grant",
        P.check("fs_read", {"path": "a.txt"}, granted={"fs_read": True}, workdir=wd, catalog=CAT)["decision"] == "allow")
    G = {"fs_write": True}
    chk("fs_write denied without approval",
        P.check("fs_write", {"path": "o.txt", "content": "x"}, granted=G, workdir=wd, catalog=CAT, approved=False)["reason"].startswith("approval_required"))
    chk("fs_write ALLOWED with grant + approval + in-scope + valid",
        P.check("fs_write", {"path": "o.txt", "content": "x"}, granted=G, workdir=wd, catalog=CAT, approved=True)["decision"] == "allow")
    chk("fs_write out-of-scope path denied",
        P.check("fs_write", {"path": "../escape.txt", "content": "x"}, granted=G, workdir=wd, catalog=CAT, approved=True)["reason"].startswith("out_of_scope"))
    chk("fs_write bad schema (extra field) denied",
        P.check("fs_write", {"path": "o.txt", "content": "x", "evil": 1}, granted=G, workdir=wd, catalog=CAT, approved=True)["reason"].startswith("schema_invalid"))
    chk("fs_write bad schema (missing required) denied",
        P.check("fs_write", {"path": "o.txt"}, granted=G, workdir=wd, catalog=CAT, approved=True)["reason"].startswith("schema_invalid"))
    chk("web_fetch denied (air-gapped: tool off by default)",
        P.check("web_fetch", {"url": "http://example.com"}, granted={"network": True}, workdir=wd, catalog=CAT, approved=True)["reason"] == "tool_disabled")
    P.set_enabled("web_fetch", True)
    chk("web_fetch denied without network grant",
        P.check("web_fetch", {"url": "http://example.com"}, granted={}, workdir=wd, catalog=CAT, approved=True)["reason"].startswith("capability_not_granted"))
    chk("web_fetch SSRF localhost denied",
        P.check("web_fetch", {"url": "http://127.0.0.1/x"}, granted={"network": True}, workdir=wd, catalog=CAT, approved=True)["reason"].startswith("ssrf_blocked"))
    chk("web_fetch denied (egress allowlist empty)",
        P.check("web_fetch", {"url": "http://example.com"}, granted={"network": True}, workdir=wd, catalog=CAT, approved=True)["reason"].startswith("egress_not_allowed"))
    P.add_egress("example.com")
    chk("web_fetch ALLOWED after egress allowlist + grant + approval",
        P.check("web_fetch", {"url": "http://example.com/x"}, granted={"network": True}, workdir=wd, catalog=CAT, approved=True)["decision"] == "allow")
    CAT2 = CAT + [{"name": "surprise", "inputSchema": {"type": "object", "properties": {}}}]
    chk("rug-pull: server tool set changed mid-session -> severed",
        P.check("echo", {"text": "hi"}, granted={}, workdir=wd, catalog=CAT2)["reason"].startswith("server_revalidation_failed"))
    P.set_enabled("echo", False)
    chk("disabling a tool takes effect immediately",
        P.check("echo", {"text": "hi"}, granted={}, workdir=wd, catalog=CAT)["reason"] == "tool_disabled")
    chk("every decision was logged (audit trail)", len(P.audit_tail(200)) >= len(res))
    print("\n%d checks passed, 0 failed" % len(res))
    return 0


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

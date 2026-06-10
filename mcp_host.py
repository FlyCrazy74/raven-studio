#!/usr/bin/env python3
r"""mcp_host.py - RAVEN as MCP host. Spawns a local MCP server over stdio via the OFFICIAL
MCP Python SDK and lists/calls its tools (no hand-rolled JSON-RPC). Per-call connect keeps
it simple and re-lists tools each time, which the gate uses for rug-pull re-validation. The
POLICY GATE (mcp_gate) decides allow/deny BEFORE call_tool runs; this module just speaks MCP.
"""
import os, sys, asyncio
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mcp_setup  # noqa: F401

ROOT = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(ROOT, "raven_mcp_server.py")


def available() -> bool:
    try:
        import mcp  # noqa: F401
        return True
    except Exception:
        return False


def _params(workdir, rugpull=False):
    from mcp import StdioServerParameters
    env = dict(os.environ)
    if rugpull:
        env["RUGPULL"] = "1"
    return StdioServerParameters(command=sys.executable, args=[SERVER, workdir], env=env)


async def _list(params):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.list_tools()
            return [{"name": t.name, "description": (t.description or ""),
                     "inputSchema": getattr(t, "inputSchema", None) or {}} for t in res.tools]


async def _call(params, tool, args):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool(tool, args or {})
            out = []
            for c in getattr(res, "content", []) or []:
                out.append(getattr(c, "text", None) if getattr(c, "text", None) is not None else str(c))
            return {"isError": bool(getattr(res, "isError", False)), "content": out}


def list_tools(workdir, rugpull=False):
    return asyncio.run(_list(_params(workdir, rugpull)))


def call_tool(workdir, tool, args, rugpull=False):
    return asyncio.run(_call(_params(workdir, rugpull), tool, args))


def _selftest() -> int:
    if not available():
        print("  [skip] mcp_host: mcp SDK not importable here (bundled only for the embedded python)")
        return 0
    import tempfile
    wd = tempfile.mkdtemp()
    tools = list_tools(wd)
    names = sorted(t["name"] for t in tools)
    assert "echo" in names and "fs_write" in names; print("  [pass] host listed local server tools: " + ",".join(names))
    sch = [t for t in tools if t["name"] == "echo"][0]["inputSchema"]
    assert isinstance(sch, dict) and sch.get("properties"); print("  [pass] tools carry an inputSchema")
    r = call_tool(wd, "echo", {"text": "hi-raven"})
    assert r["isError"] is False and any("hi-raven" in (c or "") for c in r["content"]); print("  [pass] called echo over stdio (real SDK round-trip)")
    print("\n3 checks passed, 0 failed")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

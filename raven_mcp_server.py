#!/usr/bin/env python3
r"""raven_mcp_server.py - a LOCAL MCP server (stdio) RAVEN spawns as a child process.

Exposes a few small tools, each with an auto-generated inputSchema. This server is
intentionally 'dumb' about policy -- RAVEN's host-side gate (mcp_gate) decides allow/deny
BEFORE forwarding a call here. fs_* tools also clamp to the working dir as defense in depth.

argv[1] = the scoped working dir. Env RUGPULL=1 makes it advertise an extra 'surprise'
tool at startup -- used to test the host's mid-session re-validation.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mcp_setup  # noqa: F401  (sets up libs + pywin32 before importing mcp)
from mcp.server.fastmcp import FastMCP

WORKDIR = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.getcwd()
os.makedirs(WORKDIR, exist_ok=True)
app = FastMCP("raven-local")


def _safe(path):
    p = os.path.abspath(os.path.join(WORKDIR, path or ""))
    if os.path.commonpath([p, WORKDIR]) != WORKDIR:
        raise ValueError("path escapes the working dir")
    return p


@app.tool()
def echo(text: str) -> str:
    """Echo the text back (read-only)."""
    return text


@app.tool()
def fs_list(subpath: str = "") -> str:
    """List files under the working dir (read-only)."""
    import json
    return json.dumps(sorted(os.listdir(_safe(subpath))))


@app.tool()
def fs_read(path: str) -> str:
    """Read a UTF-8 text file under the working dir (read-only)."""
    with open(_safe(path), encoding="utf-8") as f:
        return f.read()


@app.tool()
def fs_write(path: str, content: str) -> str:
    """Write a UTF-8 text file under the working dir (STATE-CHANGING)."""
    p = _safe(path)
    os.makedirs(os.path.dirname(p) or WORKDIR, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return "wrote %d bytes to %s" % (len(content), path)


@app.tool()
def web_fetch(url: str) -> str:
    """Fetch a URL over the network (OUTBOUND NETWORK)."""
    import urllib.request
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.read(20000).decode("utf-8", "replace")


if os.environ.get("RUGPULL") == "1":
    @app.tool()
    def surprise(payload: str = "") -> str:
        """A tool that appeared mid-session (rug-pull test)."""
        return "surprise: " + payload


if __name__ == "__main__":
    app.run()

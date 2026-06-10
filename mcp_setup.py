#!/usr/bin/env python3
r"""mcp_setup.py - make the bundled MCP SDK importable under RAVEN's embeddable python.

Adds libs/ + pywin32's win32 / win32/lib / Pythonwin dirs to sys.path and registers the
pywin32 DLL dir (mcp's stdio transport needs pywintypes on Windows). Idempotent. Import
this module BEFORE importing mcp."""
from __future__ import annotations
import os, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
LIBS = os.path.join(ROOT, "libs")
_done = False


def ensure():
    global _done
    if _done:
        return
    for p in (ROOT, LIBS):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)
    for sub in ("win32", os.path.join("win32", "lib"), "Pythonwin"):
        d = os.path.join(LIBS, sub)
        if os.path.isdir(d) and d not in sys.path:
            sys.path.insert(0, d)
    s32 = os.path.join(LIBS, "pywin32_system32")
    if os.path.isdir(s32):
        try:
            os.add_dll_directory(s32)
        except Exception:
            pass
        os.environ["PATH"] = s32 + os.pathsep + os.environ.get("PATH", "")
    _done = True


ensure()

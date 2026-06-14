#!/usr/bin/env python3
r"""ui_state.py - RAVEN: persist the window-manager layout across sessions.

Stores per-window geometry (left/top/width/height + open flag) and the chat
transcript TEXT to a gitignored file (ui_state.json). A WHITELIST is applied on
save so ONLY layout + chat role/text are written -- never a key, credential, or
anything else (the app can't accidentally persist a secret here). Server-side, so
it survives a browser cache clear. No localStorage.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / "ui_state.json"   # gitignored; NON-SECRET only


def load() -> dict:
    try:
        d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _num(v):
    try:
        return int(v)
    except Exception:
        return 0


def _clean_chat(chat) -> dict:
    if not isinstance(chat, dict):
        return {"messages": []}
    out = []
    for m in (chat.get("messages") or [])[:500]:
        if isinstance(m, dict):
            out.append({"role": str(m.get("role", "user"))[:16],
                        "content": str(m.get("content", ""))[:20000]})
    return {"messages": out}


def save(data) -> dict:
    """Persist a WHITELISTED blob: panel geometry + open flag, and chat text only.
    Anything else in `data` (incl. any secret) is dropped by construction."""
    if not isinstance(data, dict):
        data = {}
    panels = {}
    for pid, s in (data.get("panels") or {}).items():
        if isinstance(s, dict):
            panels[str(pid)[:64]] = {"left": _num(s.get("left")), "top": _num(s.get("top")),
                                     "width": _num(s.get("width")), "height": _num(s.get("height")),
                                     "uh": _num(s.get("uh")), "open": bool(s.get("open", True))}
    blob = {"panels": panels, "chat": _clean_chat(data.get("chat"))}
    try:
        STATE_PATH.write_text(json.dumps(blob), encoding="utf-8")
    except Exception:
        pass
    return blob


if __name__ == "__main__":
    print(json.dumps(load(), indent=2))

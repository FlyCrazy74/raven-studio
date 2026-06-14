#!/usr/bin/env python3
r"""raven_model.py - RAVEN U1 + U1-A: the OpenAI-compatible model connector + Connection Manager.

ONE interface, TWO transports (local LM Studio / remote bring-your-own key), behind a single
chat(messages, provider). U1-A adds: a MULTI-PROVIDER sealed store (named map), per-provider
model id (fixes the hardcoded-id liability), an explicit ACTIVE-provider selection + DISCONNECT
(persisted), and prefills for Gemini / OpenRouter / Custom.

WHY THE MODEL ID IS SETTABLE (the U1-A lesson): hardcoding Gemini model ids is a production
liability -- Google retires them on a rolling cadence (gemini-2.0-flash was shut down 2026-06-01,
which is the 404 Tim hit). The fix is a CURRENT sane default per provider + a model field the
Creator can set + a clean, actionable error when a model id is retired.

REUSE (no new deps, no new crypto): stdlib urllib transport; egress_policy (C8) per-active-host
allowlist; sealed_store (C6) per-provider sealing; local_llm detect/connect.

Run:  python raven_model.py --selftest      # offline checks (no network, no model needed)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
import urllib.error
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
_LIBS = ROOT / "libs"
if _LIBS.is_dir() and str(_LIBS) not in sys.path:
    sys.path.insert(0, str(_LIBS))

import egress_policy
import sealed_store
import local_llm

# ---- the U1-scoped, model-agnostic system prompt (verbatim file; prepended every call) ----
SYSTEM_PROMPT_PATH = ROOT / "raven_system_prompt.txt"

# U1 single-slot store (kept for one-time MIGRATION into the U1-A named map).
PROVIDER_STORE_PATH = ROOT / "model_provider.json"
# U1-A: the named multi-provider map (each entry sealed via C6).
PROVIDERS_STORE_PATH = ROOT / "model_providers.json"
# U1-A: the persisted explicit active-provider selection (sealed; survives restart).
ACTIVE_STORE_PATH = ROOT / "model_active.json"

# Current free model defaults (verified at build time -- lists shift; see U1A_LEARNINGS).
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_DEFAULT_MODEL = "gemini-2.5-flash"          # gemini-2.0-flash was retired 2026-06-01
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"  # Tim's pick; proven live @ build time
OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENAI_DEFAULT_MODEL = "gpt-4o-mini"   # placeholder; the live model dropdown lists the key's real models
DEFAULT_REMOTE_NAME = "Gemini"

LMSTUDIO_BASE_URL = "http://localhost:1234/v1"

# Prefills for the "Add provider" UI: the Creator only pastes a key.
PROVIDER_PREFILLS = {
    "gemini":     {"name": "Gemini",     "base_url": GEMINI_BASE_URL,     "model": GEMINI_DEFAULT_MODEL},
    "openrouter": {"name": "OpenRouter", "base_url": OPENROUTER_BASE_URL, "model": OPENROUTER_DEFAULT_MODEL},
    "openai":     {"name": "OpenAI",     "base_url": OPENAI_BASE_URL,     "model": OPENAI_DEFAULT_MODEL},
    "custom":     {"name": "Custom",     "base_url": "",                  "model": ""},
}

DATA_USE_DISCLOSURE = ("Free AI providers may use your requests to improve their models. "
                       "Use a private/paid endpoint if that matters to you.")

_CHAT_TIMEOUT = float(os.environ.get("RAVEN_MODEL_TIMEOUT", "120"))


# ----------------------------------------------------------------------------- system prompt
def load_system_prompt() -> str:
    try:
        txt = SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")
        if txt.strip():
            return txt
    except Exception:
        pass
    return ("You are the RAVEN assistant, a helpful chat assistant running inside RAVEN on the "
            "Creator's own machine. Speak plainly, be concise and honest, and never claim tools "
            "or powers you do not have.")


def build_messages(messages) -> list:
    sysmsg = {"role": "system", "content": load_system_prompt()}
    out = [sysmsg]
    for m in (messages or []):
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("content")
        if role in ("system", "user", "assistant") and isinstance(content, str):
            out.append({"role": role, "content": content})
    return out


# ----------------------------------------------------------------------------- provider model
def make_provider(name, base_url, api_key=None, kind="remote", model=None) -> dict:
    """Build a Provider dict. Pure -- no validation side effects. `model` is optional (settable)."""
    p = {"name": name or "", "base_url": (base_url or "").strip(),
         "api_key": (api_key or None), "kind": kind if kind in ("local", "remote") else "remote"}
    if model:
        p["model"] = model
    return p


def validate_provider(provider) -> dict:
    if not isinstance(provider, dict):
        return {"ok": False, "error": "provider must be an object"}
    kind = provider.get("kind")
    if kind not in ("local", "remote"):
        return {"ok": False, "error": "provider.kind must be 'local' or 'remote'"}
    base_url = (provider.get("base_url") or "").strip()
    if not base_url:
        return {"ok": False, "error": "provider.base_url is required"}
    u = urlparse(base_url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return {"ok": False, "error": "provider.base_url must be a valid http(s) URL"}
    if kind == "remote" and u.scheme != "https" and not egress_policy.is_loopback(u.hostname):
        return {"ok": False, "error": "remote provider.base_url must be https"}
    return {"ok": True}


def _mask_key(api_key) -> str:
    if not api_key:
        return ""
    s = str(api_key)
    if len(s) <= 8:
        return "*" * len(s)
    return s[:4] + "…" + s[-4:]


def provider_public(provider, pid=None) -> dict:
    """A UI-safe view of a provider: the key is MASKED, never echoed in full."""
    if not isinstance(provider, dict):
        return {}
    d = {"name": provider.get("name", ""), "base_url": provider.get("base_url", ""),
         "kind": provider.get("kind", ""),
         "model": provider.get("model", ""),
         "has_key": bool(provider.get("api_key")),
         "key_masked": _mask_key(provider.get("api_key"))}
    if pid is not None:
        d["id"] = pid
    return d


def _default_model_for(provider) -> str:
    """A CURRENT, sane default model id when the caller didn't pin one (U1-A: no dead ids)."""
    if provider.get("kind") == "local":
        return "local-model"           # LM Studio ignores/echoes; the loaded model answers.
    base = (provider.get("base_url") or "").lower()
    name = (provider.get("name") or "").lower()
    if "generativelanguage" in base or "gemini" in name:
        return GEMINI_DEFAULT_MODEL     # gemini-2.5-flash (2.0-flash retired 2026-06-01)
    if "openrouter" in base or "openrouter" in name:
        return OPENROUTER_DEFAULT_MODEL
    if "api.openai.com" in base or name == "openai":
        return OPENAI_DEFAULT_MODEL
    return "gpt-3.5-turbo"             # harmless default for other OpenAI-compatible endpoints.


# ----------------------------------------------------------------------------- egress screen
def _screen_for(provider) -> dict:
    """Screen the provider's chat URL through the C8 egress wall. remote -> allowlist is EXACTLY
    this provider's host (SSRF-closed). local -> loopback-only (no internet)."""
    base_url = (provider.get("base_url") or "").strip()
    url = base_url.rstrip("/") + "/chat/completions"
    host = (urlparse(base_url).hostname or "").lower()
    if provider.get("kind") == "local":
        return egress_policy.screen(url, [host], allow_loopback=True)
    return egress_policy.screen(url, [host], allow_loopback=False)


def chat_url_for(provider) -> str:
    """The exact assembled chat URL (so a selftest can assert the Gemini path has no injected /v1)."""
    return (provider.get("base_url") or "").strip().rstrip("/") + "/chat/completions"


# ----------------------------------------------------------------------------- the chat call
def chat(messages, provider, timeout=None) -> dict:
    """POST an OpenAI-compatible chat completion -> {ok, text, error}. NEVER raises to the caller."""
    timeout = _CHAT_TIMEOUT if timeout is None else timeout
    v = validate_provider(provider)
    if not v["ok"]:
        return {"ok": False, "text": "", "error": v["error"]}

    scr = _screen_for(provider)
    if not scr.get("ok"):
        return {"ok": False, "text": "",
                "error": "egress refused: %s (host=%s)" % (scr.get("reason", "blocked"), scr.get("host", ""))}

    url = chat_url_for(provider)
    model = provider.get("model") or _default_model_for(provider)
    payload = {"model": model, "messages": build_messages(messages),
               "temperature": float(provider.get("temperature", 0.4))}
    headers = {"Content-Type": "application/json"}
    api_key = provider.get("api_key")
    if api_key:
        headers["Authorization"] = "Bearer " + str(api_key)

    data = json.dumps(payload).encode("utf-8")
    last = None
    for _attempt in range(2):   # one auto-retry on a transient (503/429 capacity blip)
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = json.loads(r.read().decode("utf-8"))
            text = (((resp.get("choices") or [{}])[0].get("message") or {}).get("content"))
            if text is None:
                return {"ok": False, "text": "", "error": "model returned no message content",
                        "detail": json.dumps(resp)[:200]}
            return {"ok": True, "text": text, "error": None,
                    "model": model, "usage": resp.get("usage") or {}}
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8")[:300]
            except Exception:
                pass
            last = {"ok": False, "text": "", "error": _http_error_message(e.code, model, provider, body),
                    "detail": body, "status": e.code}
            if e.code in (503, 429) and _attempt == 0:
                import time as _t; _t.sleep(3); continue   # transient -> retry once
            return last
        except urllib.error.URLError as e:
            return {"ok": False, "text": "", "error": "cannot reach endpoint: %s" % (getattr(e, "reason", e),)}
        except Exception as e:
            return {"ok": False, "text": "", "error": "%s: %s" % (type(e).__name__, str(e)[:160])}
    return last or {"ok": False, "text": "", "error": "request failed"}


def _http_error_message(code, model, provider, body) -> str:
    """Turn a provider HTTP error into a clean, ACTIONABLE message (U1-A: no bare 404s)."""
    blow = (body or "").lower()
    base = (provider.get("base_url") or "").lower()
    # 404 / model-not-found / retired -> name a current model for the provider.
    looks_model = ("not found" in blow or "is not found" in blow or "does not exist" in blow
                   or "no such model" in blow or "retired" in blow or "deprecat" in blow
                   or "unsupported" in blow or code == 404)
    if looks_model:
        if "generativelanguage" in base:
            sug = GEMINI_DEFAULT_MODEL
        elif "openrouter" in base:
            sug = OPENROUTER_DEFAULT_MODEL
        else:
            sug = "a current model id for this provider"
        return ("model '%s' may be retired or invalid for this provider -- try '%s' "
                "(set the model field). [HTTP %s]" % (model, sug, code))
    if code in (401, 403):
        return "HTTP %s -- the API key looks missing, invalid, or expired for this provider." % code
    if code == 429:
        return "This provider is rate-limited or out of free quota right now; try again in a moment."
    if code == 503 or "high demand" in blow or "overloaded" in blow or "unavailable" in blow:
        return "This model is busy right now (the provider is at high demand); try again in a moment."
    return "HTTP %s%s" % (code, (" -- " + body[:120]) if body else "")


# ----------------------------------------------------------------- multi-provider sealed store (D2)
def _read_providers() -> dict:
    """Read the sealed named-provider map -> {pid: {name,base_url,api_key,model?,kind}}.
    Fails CLOSED (empty) on a sealed file that won't open here. Auto-migrates the U1 single slot."""
    out = {}
    try:
        raw = sealed_store.read_store_bytes(PROVIDERS_STORE_PATH)
    except sealed_store.SealError as e:
        print("[raven_model] providers store will not open (%s) -- treating as empty" % e, file=sys.stderr)
        raw = None
    if raw:
        try:
            d = json.loads(raw.decode("utf-8"))
            if isinstance(d, dict):
                out = {k: v for k, v in d.items() if isinstance(v, dict)}
        except Exception:
            out = {}
    # one-time migration of the U1 single-slot entry (don't lose Tim's saved provider)
    migrated = _migrate_single_slot(out)
    if migrated:
        _write_providers(out)
    return out


def _migrate_single_slot(into: dict) -> bool:
    """If the U1 single-slot store exists and isn't already represented, fold it into the map."""
    try:
        raw = sealed_store.read_store_bytes(PROVIDER_STORE_PATH)
    except sealed_store.SealError:
        return False
    except Exception:
        return False
    if not raw:
        return False
    try:
        d = json.loads(raw.decode("utf-8"))
    except Exception:
        return False
    if not (d.get("base_url") and d.get("api_key")):
        return False
    # choose an id from the provider's nature
    base = (d.get("base_url") or "").lower()
    pid = "gemini" if "generativelanguage" in base else ("openrouter" if "openrouter" in base else "custom")
    if pid in into:
        # already present (same id) -> consider migrated, remove the old slot to avoid re-migrating
        try:
            PROVIDER_STORE_PATH.unlink()
        except Exception:
            pass
        return False
    into[pid] = {"name": d.get("name") or PROVIDER_PREFILLS.get(pid, {}).get("name", pid),
                 "base_url": d["base_url"], "api_key": d["api_key"], "kind": "remote",
                 "model": d.get("model") or ""}
    try:
        PROVIDER_STORE_PATH.unlink()   # retire the single slot after folding it in
    except Exception:
        pass
    return True


def _write_providers(m: dict) -> None:
    sealed_store.write_store_bytes(PROVIDERS_STORE_PATH, json.dumps(m).encode("utf-8"))


def add_provider(pid, name, base_url, api_key, model=None) -> dict:
    """Add/update a named remote provider (sealed at rest). Returns masked public view (no raw key)."""
    pid = (str(pid or "").strip().lower() or "custom")
    prov = make_provider(name, base_url, api_key, kind="remote", model=model)
    v = validate_provider(prov)
    if not v["ok"]:
        return {"ok": False, "error": v["error"]}
    if not api_key:
        return {"ok": False, "error": "an API key is required for a remote provider"}
    m = _read_providers()
    m[pid] = {"name": prov["name"], "base_url": prov["base_url"], "api_key": api_key,
              "kind": "remote", "model": (model or "")}
    try:
        _write_providers(m)
    except Exception as e:
        return {"ok": False, "error": "could not seal provider: %s" % (type(e).__name__,)}
    return {"ok": True, "id": pid, "provider": provider_public(m[pid], pid), "sealed": providers_sealed_on_disk()}


def remove_provider(pid) -> dict:
    pid = str(pid or "").strip().lower()
    m = _read_providers()
    if pid in m:
        del m[pid]
        try:
            _write_providers(m)
        except Exception as e:
            return {"ok": False, "error": "%s" % (type(e).__name__,)}
        # if the removed one was active, clear the explicit selection
        sel = get_active_selection()
        if sel.get("id") == pid:
            _clear_active_selection()
        return {"ok": True, "id": pid}
    return {"ok": False, "error": "no such provider: %r" % pid}


def get_provider(pid):
    """Return a ready Provider dict for pid, or None."""
    m = _read_providers()
    d = m.get(str(pid or "").strip().lower())
    if not d:
        return None
    return make_provider(d.get("name"), d.get("base_url"), d.get("api_key"),
                         kind="remote", model=(d.get("model") or None))


def list_providers() -> list:
    """All saved remote providers, MASKED (no raw keys)."""
    m = _read_providers()
    return [provider_public(v, k) for k, v in m.items()]


def providers_sealed_on_disk() -> bool:
    try:
        if not PROVIDERS_STORE_PATH.exists():
            return False
        return sealed_store.is_sealed(PROVIDERS_STORE_PATH.read_bytes())
    except Exception:
        return False


# --- U1 compatibility shims (so existing callers/tests keep working) ---
def save_remote_provider(name, base_url, api_key, model=None) -> dict:
    """U1 compat: save a single remote provider. Now routes into the named map (id by nature)."""
    base = (base_url or "").lower()
    pid = "gemini" if "generativelanguage" in base else ("openrouter" if "openrouter" in base else "custom")
    return add_provider(pid, name, base_url, api_key, model)


def load_remote_provider():
    """U1 compat: the 'first' configured remote provider (named-map aware)."""
    m = _read_providers()
    if not m:
        return None
    # prefer the active selection if it's a remote; else first entry
    sel = get_active_selection()
    if sel.get("id") and sel["id"] in m:
        d = m[sel["id"]]
    else:
        d = next(iter(m.values()))
    return make_provider(d.get("name"), d.get("base_url"), d.get("api_key"),
                         kind="remote", model=(d.get("model") or None))


def clear_remote_provider() -> dict:
    """U1 compat: clear ALL remote providers + the single slot + the active selection."""
    try:
        for p in (PROVIDERS_STORE_PATH, PROVIDER_STORE_PATH):
            if p.exists():
                p.unlink()
        _clear_active_selection()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % (type(e).__name__,)}


def sealed_on_disk() -> bool:
    """U1 compat: whether the providers store is sealed at rest."""
    return providers_sealed_on_disk()


# ----------------------------------------------------------------- active selection + disconnect (D3)
def get_active_selection() -> dict:
    """Read the persisted explicit selection -> {id?} or {disconnected:true} or {} (none set)."""
    try:
        raw = sealed_store.read_store_bytes(ACTIVE_STORE_PATH)
    except Exception:
        return {}
    if not raw:
        return {}
    try:
        d = json.loads(raw.decode("utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write_active_selection(d: dict) -> None:
    sealed_store.write_store_bytes(ACTIVE_STORE_PATH, json.dumps(d).encode("utf-8"))


def _clear_active_selection() -> None:
    try:
        if ACTIVE_STORE_PATH.exists():
            ACTIVE_STORE_PATH.unlink()
    except Exception:
        pass


def set_active(pid) -> dict:
    """Make a provider the explicit active one. 'lmstudio' selects the local model; any saved
    remote id selects that remote. The choice persists across restart."""
    pid = str(pid or "").strip().lower()
    if pid in ("lmstudio", "local"):
        _write_active_selection({"id": "lmstudio"})
        return {"ok": True, "active": "lmstudio"}
    m = _read_providers()
    if pid in m:
        _write_active_selection({"id": pid})
        return {"ok": True, "active": pid}
    return {"ok": False, "error": "no such provider: %r" % pid}


def disconnect() -> dict:
    """Disconnect the active provider: record an explicit DISCONNECTED state so auto-connect does
    not silently re-grab LM Studio. The Creator then picks another provider."""
    _write_active_selection({"disconnected": True})
    return {"ok": True, "active": "none", "disconnected": True}


# ----------------------------------------------------------------- LM Studio detect + connect
def _lmstudio_from_detect():
    try:
        d = local_llm.detect()
    except Exception:
        return None
    for e in (d.get("detected") or []):
        if e.get("provider") == "lmstudio" or (e.get("base_url", "").startswith(LMSTUDIO_BASE_URL[:24])):
            return e
    det = d.get("detected") or []
    return det[0] if det else None


def connect_lmstudio() -> dict:
    """Auto-CONNECT: detect LM Studio, verify with a 1-token probe, hold a ready state. NEVER raises."""
    entry = _lmstudio_from_detect()
    if not entry:
        return {"state": "not_found"}
    base_url = entry.get("base_url") or LMSTUDIO_BASE_URL
    model = entry.get("model")
    if not model:
        return {"state": "detected_not_connected", "base_url": base_url,
                "reason": entry.get("note") or "no model loaded"}
    # U1-B: detection already confirmed GET /v1/models is up with a model loaded -> treat as
    # connected. (A cold 1-token chat probe here JIT-loads a large model and times out at 20s,
    # FALSELY reporting "not connected" and severing the chat. The real chat call validates
    # generation with the full RAVEN_MODEL_TIMEOUT.)
    return {"state": "connected", "base_url": base_url, "model": model}


def _lmstudio_provider(conn) -> dict:
    return make_provider("LM Studio", conn["base_url"], None, kind="local", model=conn.get("model"))


# --------------------------------------------------------------- active provider + chat entry (D3)
def active_provider() -> dict:
    """Resolve the ONE active provider. PRECEDENCE (U1-A):
       explicit Creator selection (if set) -> local-first (LM Studio if connected) -> first remote -> none.
    An explicit DISCONNECT suppresses local-first auto-grab until the Creator picks again."""
    sel = get_active_selection()

    # 1) explicit selection wins
    if sel.get("id") == "lmstudio":
        conn = connect_lmstudio()
        if conn.get("state") == "connected":
            return {"active": "local", "active_id": "lmstudio", "provider": _lmstudio_provider(conn),
                    "status": {"active": "local", "name": "LM Studio", "base_url": conn["base_url"],
                               "model": conn.get("model"), "lmstudio": conn, "explicit": True}}
        # selected LM Studio but it's not connected -> report, don't silently fall through
        return {"active": "none", "active_id": None, "provider": None,
                "status": {"active": "none", "lmstudio": conn, "explicit": True,
                           "note": "LM Studio was selected but is not connected."}}
    if sel.get("id"):
        prov = get_provider(sel["id"])
        if prov:
            return {"active": "remote", "active_id": sel["id"], "provider": prov,
                    "status": {"active": "remote", "id": sel["id"], "name": prov.get("name"),
                               "base_url": prov.get("base_url"), "model": prov.get("model", ""),
                               "has_key": True, "explicit": True}}
        # selected provider no longer exists -> clear and fall through
        _clear_active_selection()

    # 2) explicit DISCONNECT -> no auto-grab; the Creator must pick
    if sel.get("disconnected"):
        return {"active": "none", "active_id": None, "provider": None,
                "status": {"active": "none", "disconnected": True,
                           "note": "Disconnected. Pick a provider to connect."}}

    # 3) local-first default
    conn = connect_lmstudio()
    if conn.get("state") == "connected":
        return {"active": "local", "active_id": "lmstudio", "provider": _lmstudio_provider(conn),
                "status": {"active": "local", "name": "LM Studio", "base_url": conn["base_url"],
                           "model": conn.get("model"), "lmstudio": conn, "explicit": False}}

    # 4) first configured remote
    m = _read_providers()
    if m:
        pid = next(iter(m.keys()))
        prov = get_provider(pid)
        if prov:
            return {"active": "remote", "active_id": pid, "provider": prov,
                    "status": {"active": "remote", "id": pid, "name": prov.get("name"),
                               "base_url": prov.get("base_url"), "model": prov.get("model", ""),
                               "has_key": True, "explicit": False, "lmstudio": conn}}

    # 5) none
    return {"active": "none", "active_id": None, "provider": None,
            "status": {"active": "none", "lmstudio": conn}}


def chat_active(message, history=None) -> dict:
    """The single entry the server's /api/chat calls."""
    sel = active_provider()
    prov = sel.get("provider")
    if not prov:
        ls = (sel.get("status") or {}).get("lmstudio") or {}
        note = (sel.get("status") or {}).get("note")
        return {"ok": False, "reply": "",
                "error": note or ("No model is active. Connect LM Studio (start it + load a model) "
                                  "or add a provider API key in the Local model panel."),
                "provider": "none", "lmstudio": ls}
    msgs = []
    for h in (history or []):
        if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str):
            msgs.append({"role": h["role"], "content": h["content"]})
    msgs.append({"role": "user", "content": str(message or "")})
    r = chat(msgs, prov)
    if r.get("ok"):
        return {"ok": True, "reply": r.get("text", ""), "model": r.get("model"),
                "provider": sel.get("active"), "active_id": sel.get("active_id"), "usage": r.get("usage", {})}
    return {"ok": False, "reply": "", "error": r.get("error", "model error"),
            "detail": r.get("detail", ""), "provider": sel.get("active"), "active_id": sel.get("active_id")}


# ----------------------------------------------------------------------------- connection-manager status (D4)
def status() -> dict:
    """Connection-manager snapshot for the provider UI. NEVER raises."""
    out = {"ok": True,
           "providers": list_providers(),               # all saved remotes (masked)
           "providers_sealed": providers_sealed_on_disk(),
           "prefills": PROVIDER_PREFILLS,
           "disclosure": DATA_USE_DISCLOSURE,
           # back-compat fields some U1 UI may still read:
           "gemini_base_url": GEMINI_BASE_URL,
           "default_remote_name": DEFAULT_REMOTE_NAME}
    try:
        conn = connect_lmstudio()
    except Exception:
        conn = {"state": "not_found"}
    out["lmstudio"] = conn
    sel = get_active_selection()
    out["selection"] = sel
    try:
        a = active_provider()
        out["active"] = a.get("active")
        out["active_id"] = a.get("active_id")
        out["status"] = a.get("status")
    except Exception as e:
        out["active"] = "none"
        out["status"] = {"error": "%s" % (type(e).__name__,)}
    # convenience: a flat list the UI can render (lmstudio + remotes) with per-row state
    rows = []
    ls_state = "connected" if conn.get("state") == "connected" else (
        "available" if conn.get("state") == "detected_not_connected" else "not_found")
    rows.append({"id": "lmstudio", "name": "LM Studio", "kind": "local", "state": ls_state,
                 "model": conn.get("model", ""), "active": (out.get("active_id") == "lmstudio")})
    for pv in out["providers"]:
        rows.append({"id": pv.get("id"), "name": pv.get("name"), "kind": "remote",
                     "state": "available", "key_masked": pv.get("key_masked"),
                     "model": pv.get("model", ""), "base_url": pv.get("base_url"),
                     "active": (out.get("active_id") == pv.get("id"))})
    out["rows"] = rows
    return out


def list_models(spec=None) -> dict:
    """U1-B: list model ids for a provider via OpenAI-compatible GET /models. spec:
       {id:'lmstudio'}->local; {id:<saved>}->saved remote (base+sealed key);
       {base_url, api_key?}->ad-hoc (add-form, before saving). Egress-walled per host. NEVER raises."""
    spec = spec or {}
    pid = str(spec.get("id") or "").strip().lower()
    base_url, api_key, kind = "", None, "remote"
    if pid in ("lmstudio", "local"):
        base_url, kind = LMSTUDIO_BASE_URL, "local"
    elif pid:
        prov = get_provider(pid)
        if not prov:
            return {"ok": False, "error": "no such provider: %r" % pid, "models": []}
        base_url, api_key, kind = prov.get("base_url", ""), prov.get("api_key"), prov.get("kind", "remote")
    else:
        base_url = str(spec.get("base_url") or "").strip()
        api_key = spec.get("api_key") or None
    if not base_url:
        return {"ok": False, "error": "no base_url for model list", "models": []}
    url = base_url.rstrip("/") + "/models"
    host = (urlparse(base_url).hostname or "").lower()
    scr = egress_policy.screen(url, [host], allow_loopback=(kind == "local"))
    if not scr.get("ok"):
        return {"ok": False, "error": "egress refused: %s (host=%s)" % (scr.get("reason", "blocked"), host), "models": []}
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + str(api_key)
    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8")[:200]
        except Exception:
            pass
        return {"ok": False, "error": _http_error_message(e.code, "(model list)", {"base_url": base_url}, body), "models": []}
    except urllib.error.URLError as e:
        return {"ok": False, "error": "cannot reach endpoint: %s" % (getattr(e, "reason", e),), "models": []}
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:160]), "models": []}
    data = resp.get("data") if isinstance(resp, dict) else None
    ids = []
    if isinstance(data, list):
        for m in data:
            if isinstance(m, dict) and m.get("id"):
                ids.append(str(m["id"]))
    ids = sorted(set(ids))
    return {"ok": True, "models": ids, "count": len(ids), "base_url": base_url}


# ----------------------------------------------------------------------------------- selftest
def _selftest() -> int:
    res = []
    def chk(name, ok):
        res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ") + name); assert ok, name

    # --- system prompt prepend ---
    msgs = build_messages([{"role": "user", "content": "hi"}])
    chk("system prompt is the FIRST message", msgs[0]["role"] == "system")
    chk("system prompt content is the RAVEN frame", "RAVEN" in msgs[0]["content"])
    chk("caller's user turn follows the system prompt", msgs[1] == {"role": "user", "content": "hi"})

    # --- provider validation ---
    chk("valid remote validates", validate_provider(make_provider("X", "https://api.example.com/v1", "k"))["ok"])
    chk("malformed base_url rejected", not validate_provider(make_provider("X", "not a url", "k"))["ok"])
    chk("bad kind rejected", not validate_provider({"name": "x", "base_url": "https://a.com", "kind": "weird"})["ok"])
    chk("remote http (non-loopback) rejected", not validate_provider(make_provider("X", "http://api.example.com/v1", "k"))["ok"])

    # --- D1: model id default + URL assembly (Gemini no /v1 injection) ---
    gp = make_provider("Gemini", GEMINI_BASE_URL, "k", "remote")
    chk("Gemini default model is the CURRENT one (2.5-flash, not 2.0)", _default_model_for(gp) == "gemini-2.5-flash")
    chk("Gemini default is NOT the retired 2.0-flash", _default_model_for(gp) != "gemini-2.0-flash")
    chk("Gemini chat URL = /v1beta/openai/chat/completions (no injected /v1)",
        chat_url_for(gp) == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
    op = make_provider("OpenRouter", OPENROUTER_BASE_URL, "k", "remote")
    chk("OpenRouter default model is a live free slug", _default_model_for(op) == OPENROUTER_DEFAULT_MODEL)
    chk("OpenRouter chat URL = /api/v1/chat/completions",
        chat_url_for(op) == "https://openrouter.ai/api/v1/chat/completions")
    chk("a set model id wins over the default", (make_provider("Gemini", GEMINI_BASE_URL, "k", "remote", model="gemini-2.5-flash-lite").get("model")) == "gemini-2.5-flash-lite")

    # --- D1: clean actionable 404 error ---
    em = _http_error_message(404, "gemini-2.0-flash", gp, '{"error":{"message":"model not found"}}')
    chk("404 -> actionable 'may be retired -- try gemini-2.5-flash'", "retired" in em and "gemini-2.5-flash" in em)
    em2 = _http_error_message(401, "x", gp, "")
    chk("401 -> key-looks-invalid message", "key" in em2.lower())

    # --- egress wall (reused C8) ---
    chk("remote: provider host allowlisted -> ok", _screen_for(gp)["ok"])
    host = urlparse(GEMINI_BASE_URL).hostname
    chk("egress: a DIFFERENT host refused", not egress_policy.screen("https://evil.example.com/chat/completions", [host])["ok"])
    lp = make_provider("LM Studio", LMSTUDIO_BASE_URL, None, "local")
    chk("local: loopback allowed", _screen_for(lp)["ok"])
    chk("local: non-loopback 'local' SSRF-screened", not _screen_for(make_provider("x", "http://10.0.0.5:1234/v1", None, "local"))["ok"])

    # --- graceful failure is a VALUE ---
    chk("malformed url -> {ok:False}", chat([{"role": "user", "content": "hi"}], make_provider("X", "not a url", "k"))["ok"] is False)
    r2 = chat([{"role": "user", "content": "hi"}], make_provider("X", "https://nonexistent.invalid/v1", "k"), timeout=3)
    chk("unreachable -> {ok:False} clean (no hang)", r2["ok"] is False and r2["error"])
    chk("chat_active returns a dict with ok key", isinstance(chat_active("hello"), dict))

    # --- masking ---
    pub = provider_public(make_provider("X", "https://a.com/v1", "supersecretkey1234", "remote"), "x")
    chk("provider_public masks the key", "supersecretkey1234" not in json.dumps(pub) and pub["has_key"])

    # --- D2/D3: multi-provider store + active selection (DPAPI host-only; restores state) ---
    paths = [PROVIDERS_STORE_PATH, PROVIDER_STORE_PATH, ACTIVE_STORE_PATH]
    backups = {p: (p.read_bytes() if p.exists() else None) for p in paths}
    try:
        # start clean
        for p in paths:
            if p.exists():
                p.unlink()
        a1 = add_provider("gemini", "Gemini", GEMINI_BASE_URL, "GKEY-probe-1111", "gemini-2.5-flash")
        a2 = add_provider("openrouter", "OpenRouter", OPENROUTER_BASE_URL, "ORKEY-probe-2222", None)
        chk("add two named providers", a1.get("ok") and a2.get("ok"))
        lst = list_providers()
        chk("list shows both providers (masked)", len(lst) == 2 and all("probe" not in json.dumps(x) for x in lst))
        chk("get_provider returns a ready provider", get_provider("gemini")["base_url"] == GEMINI_BASE_URL)
        if sealed_store.available():
            chk("providers store SEALED at rest", providers_sealed_on_disk() is True)
            raw = PROVIDERS_STORE_PATH.read_bytes()
            chk("raw keys ABSENT from sealed file", b"GKEY-probe-1111" not in raw and b"ORKEY-probe-2222" not in raw)
        else:
            print("  [skip] at-rest seal proof (DPAPI unavailable here)")
        # active selection + disconnect precedence
        chk("set_active(gemini) -> active id gemini", set_active("gemini").get("active") == "gemini")
        chk("active_provider honors explicit gemini", active_provider().get("active_id") == "gemini")
        chk("disconnect -> active none + disconnected", disconnect().get("disconnected") and active_provider().get("active") == "none")
        chk("get_active_selection persists disconnect", get_active_selection().get("disconnected") is True)
        chk("set_active(openrouter) overrides disconnect", set_active("openrouter").get("ok") and active_provider().get("active_id") == "openrouter")
        chk("remove_provider clears it", remove_provider("openrouter").get("ok") and len(list_providers()) == 1)
        chk("removing the active provider cleared the selection", get_active_selection().get("id") != "openrouter")
        # migration: write a U1 single-slot, prove it folds in
        for p in paths:
            if p.exists():
                p.unlink()
        sealed_store.write_store_bytes(PROVIDER_STORE_PATH, json.dumps(
            {"name": "Gemini", "base_url": GEMINI_BASE_URL, "api_key": "MIGRATE-3333"}).encode("utf-8"))
        m = _read_providers()
        chk("U1 single-slot migrates into the named map", "gemini" in m and m["gemini"]["api_key"] == "MIGRATE-3333")
        chk("single-slot file retired after migration", not PROVIDER_STORE_PATH.exists())
    finally:
        for p in paths:
            try:
                if backups.get(p) is not None:
                    p.write_bytes(backups[p])
                elif p.exists():
                    p.unlink()
            except Exception:
                pass

    print("\n%d checks passed, 0 failed" % len(res))
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        out = chat_active(" ".join(sys.argv[1:]))
        print(out.get("reply") if out.get("ok") else ("error: " + str(out.get("error"))))
    else:
        print(json.dumps(status(), indent=2))

#!/usr/bin/env python3
r"""launcher.py - RAVEN: open a local web app as a clean Chromium app-window.

WHAT THIS IS
------------
A reusable skeleton for "a local app you serve to a frameless browser window."
It (1) starts a local HTTP server from server.py, (2) opens that server's page in
Playwright's Chromium as a clean APP WINDOW (no tabs, no address bar), and (3) shuts
the server down cleanly when you close the window. This is the front-door; your
actual logic/tools go in server.py.

HOW TO REUSE IT
---------------
1. Copy this whole folder into a new project.
2. Put your endpoints/tools in server.py (look for "ADD YOUR TOOLS HERE").
3. Put your UI in page.html (it calls the server's /api/* routes via fetch).
4. Double-click START_HERE.vbs (Windows) or run:  python launcher.py

CHROMIUM SOURCE (in priority order)
-----------------------------------
- $PLAYWRIGHT_BROWSERS_PATH if set, else a local ./.browsers folder if present.
- If Playwright or its Chromium isn't installed, it prints the URL and waits, so
  you can open it in any system browser. (To install: pip install playwright &&
  playwright install chromium)

Clean-exit discipline: block on the real window-close event, then hard-exit so the
port is released immediately.
"""
import os
import socket
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
# Portable: if a local libs/ folder exists (packages installed from wheels/), add it
# to sys.path so the bundled/embedded Python finds playwright without a venv.
_libs = ROOT / "libs"
if _libs.exists():
    sys.path.insert(0, str(_libs))

# --- Chromium source: env override, else a local .browsers, else Playwright default ---
if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
    local_browsers = ROOT / ".browsers"
    if local_browsers.exists():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(local_browsers)

import server as S   # your app lives here

APP_TITLE = os.environ.get("APP_TITLE", "RAVEN")
PREF_PORT = int(os.environ.get("APP_PORT", "8770"))
WINDOW_SIZE = os.environ.get("APP_WINDOW_SIZE", "1280,860")
WINDOW_POS = os.environ.get("APP_WINDOW_POS", "60,40")


def _free_port(pref):
    """Use the preferred port if free; otherwise grab any open port."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", pref)); s.close(); return pref
    except OSError:
        s.close()
        s2 = socket.socket(); s2.bind(("127.0.0.1", 0)); p = s2.getsockname()[1]; s2.close(); return p


def open_window(wait=True, shot=None):
    port = _free_port(PREF_PORT)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), S.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    # S-LIB: auto-restore any apps marked hosting (always/currently) on their persistent onions.
    # Background + best-effort so a slow tor bootstrap never blocks the window opening. Runs only on
    # a real launch (here), not on the in-process self-tests that import server directly.
    def _restore_hosted():
        try:
            import raven_restore
            raven_restore.restore_and_check()   # RAVEN-RESTORE-01: full serve incl. server-backed backends + one-time startup self-check
        except Exception as _e:
            print("[RAVEN] auto-restore skipped:", _e)
    threading.Thread(target=_restore_hosted, daemon=True).start()
    url = "http://localhost:%d/" % port
    print("[%s] backend serving at %s" % (APP_TITLE, url))
    print("Opening Chromium app window ... (close it to quit)")

    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("Playwright not available (%s)." % e)
        print("Open this URL in any browser:  %s" % url)
        if wait:
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                pass
        httpd.shutdown(); httpd.server_close(); return

    with sync_playwright() as pw:
        try:
            print("Chromium:", pw.chromium.executable_path)
        except Exception:
            print("Chromium not installed. Run: playwright install chromium")
            print("Open this URL in any browser:  %s" % url)
            if wait:
                try:
                    while True:
                        time.sleep(3600)
                except KeyboardInterrupt:
                    pass
            httpd.shutdown(); httpd.server_close(); return

        browser = pw.chromium.launch(
            headless=False,
            args=["--app=%s" % url,
                  "--window-size=%s" % WINDOW_SIZE,
                  "--window-position=%s" % WINDOW_POS,
                  "--disable-infobars"],
            ignore_default_args=["--enable-automation"])
        page = None
        for _ in range(80):
            pages = [p for c in browser.contexts for p in c.pages]
            if pages:
                page = pages[0]; break
            time.sleep(0.1)
        if page is None:
            page = browser.new_page(no_viewport=True); page.goto(url)
        try:
            page.wait_for_load_state("domcontentloaded")
        except Exception:
            pass
        if shot:
            try:
                page.wait_for_timeout(800); page.screenshot(path=shot)
                print("screenshot ->", shot)
            except Exception as e:
                print("screenshot failed:", e)
        if wait:
            try:
                page.wait_for_event("close", timeout=0)
            except Exception:
                pass
        try:
            browser.close()
        except Exception:
            pass

    httpd.shutdown()
    try:
        httpd.server_close()
    except Exception:
        pass
    print("Window closed. Server stopped.")
    if wait:
        os._exit(0)


if __name__ == "__main__":
    shot = None
    if "--shot" in sys.argv:
        i = sys.argv.index("--shot")
        shot = sys.argv[i + 1] if i + 1 < len(sys.argv) else "screenshot.png"
        open_window(wait=False, shot=shot)
    else:
        open_window(wait=True)

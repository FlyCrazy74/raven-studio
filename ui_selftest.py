#!/usr/bin/env python3
r"""ui_selftest.py - RAVEN real-browser UI check (the dead-buttons guard), window-aware.

Loads page.html in the BUNDLED Chromium (Playwright, headless) and drives the window
manager: confirms handlers bind, the tray renders, opens windows FROM THE TRAY (their
buttons aren't clickable while minimized -- so this also tests open/retract), clicks the
real buttons, creates a window via createWindow(), drags a panel, minimizes one, and
confirms the layout PERSISTS across a reload (/api/ui_state). Any uncaught JS error fails.
C4-B adds the can't-escape KEYSTONE: a real sandboxed opaque-origin iframe cannot take a
management side effect (a no-cors POST to /api/cap/grant is refused server-side), plus the
trust-list (revoke/uninstall) window. Skips cleanly if Playwright/Chromium aren't present.
Run:  python ui_selftest.py
"""
from __future__ import annotations
import os, sys, threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
_libs = ROOT / "libs"
if _libs.exists():
    sys.path.insert(0, str(_libs))
if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
    _b = ROOT / ".browsers"
    if _b.exists():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_b)

OPEN_JS = ("(lbl)=>{var b=[].slice.call(document.querySelectorAll('.tray button'))"
           ".filter(function(x){return x.textContent.trim().toLowerCase()===lbl.toLowerCase();})[0];"
           "if(!b)return 'no-button'; if(b.classList.contains('min')){b.click();return 'opened';} return 'already-open';}")
IS_MIN_JS = "(id)=>{var p=document.getElementById(id);return !p?'missing':(p.classList.contains('gp-min')?'min':'open');}"
DRAG_JS = ("(()=>{var card=document.getElementById('chatCard'),h=card.querySelector('h2');"
           "var r=h.getBoundingClientRect(),x0=parseFloat(getComputedStyle(card).left)||0,"
           "y0=parseFloat(getComputedStyle(card).top)||0;"
           "function pe(t,x,y){return new PointerEvent(t,{bubbles:true,cancelable:true,clientX:x,clientY:y,button:0,pointerId:1,isPrimary:true});}"
           "h.dispatchEvent(pe('pointerdown',r.left+30,r.top+8));"
           "h.dispatchEvent(pe('pointermove',r.left+210,r.top+150));"
           "var xm=parseFloat(getComputedStyle(card).left)||0,ym=parseFloat(getComputedStyle(card).top)||0;"
           "h.dispatchEvent(pe('pointerup',r.left+210,r.top+150));"
           "return {x0:x0,xm:xm,ym:ym,y0:y0,moved:(Math.abs(xm-x0)>20||Math.abs(ym-y0)>20)};})()")


def _skip(msg):
    print("  [skip] ui_selftest: " + msg)
    return 0


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        return _skip("playwright not importable (%s)" % type(e).__name__)
    try:
        (ROOT / "ui_state.json").unlink()   # start from the known default layout
    except Exception:
        pass

    import server as S
    httpd, port = S.make_server(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/" % port

    fails, errors = [], []
    r = {}
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(headless=True)
            except Exception as e:
                httpd.shutdown()
                return _skip("chromium not launchable (%s: %s)" % (type(e).__name__, str(e)[:80]))
            page = browser.new_page()
            page.on("pageerror", lambda exc: errors.append("pageerror: " + str(exc)[:160]))
            page.on("console", lambda m: (errors.append("console.error: " + m.text[:160]) if m.type == "error" else None))
            page.goto(url, wait_until="domcontentloaded")
            # U2-UI: Studio defaults to the SPLASH/build view (tray hidden). The window-manager
            # click-through below needs the full DEV workbench, so switch to it up front.
            page.wait_for_function("typeof window.setView==='function'", timeout=10000)
            page.evaluate("window.setView('dev')")
            page.wait_for_function("window.wsToggle && document.querySelectorAll('.tray button').length>=4", timeout=10000)
            page.wait_for_timeout(400)

            for fn in ("detect", "hello", "chatSend", "useEndpoint", "wsToggle", "wsTidy", "resetLayout", "createWindow"):
                if not page.evaluate("typeof window.%s==='function'" % fn):
                    fails.append("handler %s() not defined" % fn)
            r["tray_buttons"] = len(page.query_selector_all('.tray button'))

            # chat = default-open front door
            r["chat_open_by_default"] = page.evaluate(IS_MIN_JS, "chatCard") == "open"
            if not r["chat_open_by_default"]:
                fails.append("chat window not open by default")
            page.fill("#chatInput", "Reply with exactly: RAVEN online")
            page.click("#chatSendBtn")
            try:
                page.wait_for_selector(".chatturn.user", timeout=8000); r["chat_user"] = True
            except Exception:
                r["chat_user"] = False; fails.append("chat Send did not render the user turn")
            try:
                page.wait_for_selector(".chatturn.model, .chatturn.err", timeout=45000)
                el = page.query_selector(".chatturn.model")
                r["chat_reply"] = (el.text_content() or "")[:60] if el else None
            except Exception:
                r["chat_reply"] = None

            # open Example tool from the tray, then click its button
            r["example_open"] = page.evaluate(OPEN_JS, "Example tool")
            page.wait_for_function("(()=>{var p=document.getElementById('helloCard');return p && !p.classList.contains('gp-min');})()", timeout=5000)
            page.fill("#helloName", "Tim")
            page.click("text=Call /api/hello")
            try:
                page.wait_for_function("document.getElementById('helloOut').textContent.indexOf('hello, Tim')>=0", timeout=8000)
                r["hello_ok"] = True
            except Exception:
                r["hello_ok"] = False; fails.append("hello button (in opened window) did not update")

            # open Local model, run detect
            page.evaluate(OPEN_JS, "Local model")
            page.wait_for_function("(()=>{var p=document.getElementById('detectCard');return p&&!p.classList.contains('gp-min');})()", timeout=5000)
            page.click("#detectBtn")
            try:
                page.wait_for_function("/found |no local model|detect error/i.test(document.getElementById('detectStatus').textContent)", timeout=12000)
                r["detect_done"] = True
            except Exception:
                r["detect_done"] = False; fails.append("detect did not reach a terminal status")

            # open Install & run apps from the tray; confirm the verify->grant window renders
            page.evaluate(OPEN_JS, "Install & run apps")
            page.wait_for_function("(()=>{var p=document.getElementById('installCard');return p&&!p.classList.contains('gp-min');})()", timeout=5000)
            try:
                page.wait_for_function("(()=>{var e=document.getElementById('instList');return e&&e.textContent.trim().length>0;})()", timeout=8000)
                r["install_win"] = True
            except Exception:
                r["install_win"] = False; fails.append("install window list did not render")
            # if a published app is listed, install it -> confirm the verify + off-by-default checkbox detail renders
            if page.evaluate("!!document.querySelector('#instList button')"):
                page.click("#instList button")
                try:
                    page.wait_for_function("(()=>{var d=document.getElementById('instDetail');return d&&d.style.display!=='none'&&d.textContent.length>0;})()", timeout=8000)
                    boxes = page.query_selector_all("#instDetail input[type=checkbox]")
                    r["install_detail"] = True
                    r["caps_off_by_default"] = all(not b.is_checked() for b in boxes)
                    if boxes and not r["caps_off_by_default"]:
                        fails.append("a capability checkbox was pre-checked (must be OFF by default)")
                except Exception:
                    r["install_detail"] = False; fails.append("install -> verify/checkbox detail did not render")

            # ---- C4-B KEYSTONE (real browser): a sandboxed opaque-origin iframe canNOT take a
            #      management side effect. It fires a CSRF-shaped no-cors POST at /api/cap/grant;
            #      the control UI (same-origin) then confirms the grant was NOT set. ----
            page.evaluate("async () => { await fetch('/api/cap/grant',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({capability:'network',granted:false})}); }")
            SRCDOC = ("<script>(async()=>{let o={__gate:true};"
                      "try{await fetch('/api/cap/grant',{method:'POST',mode:'no-cors',"
                      "headers:{'Content-Type':'text/plain'},"
                      "body:JSON.stringify({capability:'network',granted:true})});o.fired=true;}"
                      "catch(e){o.err=String(e);}parent.postMessage(o,'*');})();</script>")
            attack = page.evaluate("""(srcdoc) => new Promise((resolve) => {
                var done=false; var t=setTimeout(function(){if(!done){done=true;resolve({timeout:true});}},4000);
                window.addEventListener('message',function(e){if(e.data&&e.data.__gate&&!done){done=true;clearTimeout(t);resolve(e.data);}});
                var ifr=document.createElement('iframe');
                ifr.setAttribute('sandbox','allow-scripts');   // NO allow-same-origin => opaque origin => cross-site/Origin:null
                ifr.srcdoc=srcdoc;
                document.body.appendChild(ifr);
            })""", SRCDOC)
            grants = page.evaluate("async () => await (await fetch('/api/cap/grants')).json()")
            r["attack_fired"] = bool(attack.get("fired"))
            r["sideeffect_blocked"] = (grants.get("grants", {}).get("network") is not True)
            if not r["sideeffect_blocked"]:
                fails.append("KEYSTONE FAIL: a framed app's no-cors POST SET a management grant (side effect not blocked)")

            # ---- trust-list (revoke/uninstall) window: open from tray, confirm it renders + uninstall works ----
            page.evaluate(OPEN_JS, "Installed apps")
            page.wait_for_function("(()=>{var p=document.getElementById('trustCard');return p&&!p.classList.contains('gp-min');})()", timeout=5000)
            try:
                page.wait_for_function("(()=>{var e=document.getElementById('trustList');return e&&e.textContent.trim().length>0;})()", timeout=8000)
                r["trust_win"] = True
            except Exception:
                r["trust_win"] = False; fails.append("trust list did not render")
            # refresh first so the count reflects EVERY installed app (incl. the one just installed),
            # then uninstall one and confirm the Uninstall-button count drops by exactly one.
            page.evaluate("typeof trustRefresh==='function' && trustRefresh()")
            page.wait_for_timeout(600)
            COUNT_UNINST = "[].slice.call(document.querySelectorAll('#trustList button')).filter(function(b){return b.textContent.trim()==='Uninstall';}).length"
            before_n = page.evaluate(COUNT_UNINST)
            if before_n > 0:
                page.evaluate("() => { var u=[].slice.call(document.querySelectorAll('#trustList button')).filter(function(b){return b.textContent.trim()==='Uninstall';})[0]; if(u)u.click(); }")
                page.wait_for_timeout(900)
                after_n = page.evaluate(COUNT_UNINST)
                r["uninstall_ui"] = (after_n == before_n - 1)
                if not r["uninstall_ui"]:
                    fails.append("uninstall via trust list did not remove the app (before=%s after=%s)" % (before_n, after_n))
            else:
                r["uninstall_ui"] = "no-app-installed"

            # createWindow via the toolbar
            n0 = len(page.query_selector_all('.grid .card'))
            page.click("#newWinBtn"); page.wait_for_timeout(300)
            r["created_window"] = len(page.query_selector_all('.grid .card')) == n0 + 1
            if not r["created_window"]:
                fails.append("createWindow() did not add a card")

            # drag the chat panel header (real PointerEvents at the handler)
            drag = page.evaluate(DRAG_JS)
            r["drag_moved"] = bool(drag.get("moved"))
            if not r["drag_moved"]:
                fails.append("drag did not move the panel (x0=%s xm=%s)" % (drag.get("x0"), drag.get("xm")))

            # minimize via the manager -> gp-min
            page.evaluate("(()=>{window.wsMinimize('helloCard');})()"); page.wait_for_timeout(200)
            r["minimize_ok"] = page.evaluate(IS_MIN_JS, "helloCard") == "min"
            if not r["minimize_ok"]:
                fails.append("minimize did not hide the window")

            # persistence: Local model was opened -> save -> reload -> still open
            page.wait_for_timeout(900)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("window.wsToggle && document.querySelectorAll('.tray button').length>=4", timeout=10000)
            page.wait_for_timeout(700)
            r["persist_local_open"] = page.evaluate(IS_MIN_JS, "detectCard") == "open"
            if not r["persist_local_open"]:
                fails.append("layout did not persist across reload (Local model not restored open)")

            browser.close()
    finally:
        httpd.shutdown()
        try:
            httpd.server_close()
        except Exception:
            pass

    for e in errors:
        if e.startswith("pageerror"):
            fails.append(e)

    print("  ui: " + " ".join("%s=%s" % (k, r[k]) for k in r))
    if errors:
        print("  ui-errors: " + " | ".join(errors[:6]))
    if fails:
        for f in fails:
            print("  [FAIL] " + f)
        print("  %d UI check(s) failed" % len(fails))
        return 1
    print("  [pass] window manager + all buttons work (real Chromium): tray-open, click, install, can't-escape keystone, trust-list, createWindow, drag, minimize, persisted layout")
    return 0


if __name__ == "__main__":
    sys.exit(main())

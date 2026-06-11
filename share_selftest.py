#!/usr/bin/env python3
r"""share_selftest.py - RAVEN S1+S2 permanent leg for the self-host / onion surface.

DEFAULT (offline, fast, always in the green-bar): delegates to raven_share._selftest() -- the app
listener serves ONLY the app surface, refuses every management route (404, not routed) and bad/inactive
Host (403), and QR renders. No tor, no network.

LIVE (set env RAVEN_LIVE_ONION=1): additionally publishes a real .onion for the installed demo app,
fetches it back THROUGH tor's SOCKS proxy (a genuine remote-style request), proves the app loads + the
gated channel answers + every management route is DEAD over the onion (side-effect-checked), then stops
and proves it's unreachable + tor idles down. This leg needs the Tor network; it is host-run, not CI.
"""
import os, sys, json, time, socket
ROOT=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT,"libs"))
import raven_share


def _live() -> int:
    import raven_run, raven_sign, capabilities
    from pathlib import Path
    import socks as pysocks

    APPID="raven.demo.helloname"
    # ensure the demo app is installed + gate-passed
    raven_sign.publish(os.path.join(ROOT,"sample_apps","hello-name"))
    raven_run.install(APPID)

    def tor_fetch(url, socks_port, method="GET", body=None, timeout=90):
        from urllib.parse import urlparse
        u=urlparse(url); host=u.hostname; port=u.port or 80; path=u.path or "/"
        s=pysocks.socksocket(); s.set_proxy(pysocks.SOCKS5,"127.0.0.1",socks_port,rdns=True); s.settimeout(timeout)
        s.connect((host,port))
        req="%s %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n"%(method,path,host)
        data=b""
        if body is not None:
            data=json.dumps(body).encode(); req+="Content-Type: application/json\r\nContent-Length: %d\r\n"%len(data)
        req+="\r\n"; s.sendall(req.encode()+data)
        buf=b""
        while True:
            try: ch=s.recv(4096)
            except Exception: break
            if not ch: break
            buf+=ch
            if len(buf)>200000: break
        s.close()
        head,_,payload=buf.partition(b"\r\n\r\n"); st=0
        try: st=int(head.split(b"\r\n",1)[0].split(b" ")[1])
        except Exception: pass
        return st, payload.decode("utf-8","replace")

    res=[]
    def chk(name, ok): res.append(bool(ok)); print(("  [pass] " if ok else "  [FAIL] ")+name); assert ok, name

    pub=raven_share.SHARES.publish(APPID)
    try:
        chk("LIVE publish -> real v3 .onion", pub.get("ok") and pub["onion"].endswith(".onion") and len(pub["onion"])==62)
        onion=pub["onion"]; token=pub["token"]; sp=raven_share.SHARES.tor.socks_port
        time.sleep(3)
        st,b=tor_fetch("http://%s/app/%s/index.html"%(onion,token), sp)
        chk("LIVE app loads over the real onion (200 + app html)", st==200 and "Hello, Your Name" in b)
        st2,b2=tor_fetch("http://%s/api/app/call"%onion, sp, "POST", {"token":token,"op":"fs_read","args":{"path":"x"}})
        chk("LIVE gated channel answers over the onion", st2==200)
        gp=str(Path(ROOT)/"grants.json")
        before=capabilities.GrantStore(gp).get_grants(APPID)
        stg,_=tor_fetch("http://%s/api/cap/grant"%onion, sp, "POST", {"capability":"fs_write","granted":True})
        after=capabilities.GrantStore(gp).get_grants(APPID)
        mgmt_dead=True
        for mp in ["/api/cap/grant","/api/run/install","/api/sign/identity","/api/version","/"]:
            stm,_=tor_fetch("http://%s%s"%(onion,mp), sp); mgmt_dead = mgmt_dead and (stm==404)
        chk("LIVE every management route DEAD over onion (404) + grant POST 404 + NO side effect",
            mgmt_dead and stg==404 and before==after)
        stop=raven_share.SHARES.stop(onion); time.sleep(2)
        unreachable=False
        try:
            sx,_=tor_fetch("http://%s/app/%s/index.html"%(onion,token), sp, timeout=20); unreachable=(sx==0)
        except Exception: unreachable=True
        chk("LIVE stop -> unreachable + tor idles down",
            stop.get("ok") and unreachable and not raven_share.SHARES.tor.is_running())
    finally:
        try: raven_share.SHARES.stop_all()
        except Exception: pass
        try: raven_share.SHARES.tor.stop()
        except Exception: pass
    print("\n%d checks passed, 0 failed"%len(res)); return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        rc = raven_share._selftest()
        if rc==0 and os.environ.get("RAVEN_LIVE_ONION")=="1":
            print("\n[live onion leg: RAVEN_LIVE_ONION=1]")
            rc=_live()
        sys.exit(rc)

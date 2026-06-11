#!/usr/bin/env python3
"""raven_open.py - invoked by the Windows .rav file association: open a Ravelet in RAVEN.
If RAVEN's server is already running, POST the path to /api/rav/open (verify+install) and the
user can play/host it from the Files/Install tiles. If RAVEN is not running, launch it; the user
then opens the .rav from the Files tile (its path is shown in this helper's message)."""
import os, sys, json, subprocess, urllib.request
ROOT = os.path.dirname(os.path.abspath(__file__))
def main():
    path = sys.argv[1] if len(sys.argv) > 1 else ""
    if not path:
        return
    base = "http://127.0.0.1:8770"
    # 1) if RAVEN is up, hand it the file directly
    try:
        req = urllib.request.Request(base + "/api/rav/open", method="POST",
              data=json.dumps({"path": path}).encode(), headers={"Content-Type": "application/json"})
        r = urllib.request.urlopen(req, timeout=8)
        json.loads(r.read().decode("utf-8"))
        return  # opened (verified+installed). RAVEN's Files/Install tiles show it.
    except Exception:
        pass
    # 2) RAVEN not running -> launch it (windowless); user opens the .rav from the Files tile.
    pyw = os.path.join(ROOT, "python-embed", "pythonw.exe")
    launcher = os.path.join(ROOT, "launcher.py")
    try:
        if os.path.exists(pyw):
            subprocess.Popen([pyw, launcher], cwd=ROOT, close_fds=True)
    except Exception:
        pass
if __name__ == "__main__":
    main()

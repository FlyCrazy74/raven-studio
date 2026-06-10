#!/usr/bin/env python3
r"""selftest.py - run every module's offline self-test + three "verify, don't trust" legs:
     1) page-JS parse check (a syntax error there silently kills every button)
     2) real-browser UI click-through (ui_selftest.py) — do the buttons actually work
     3) route/tool behavioral check (route_selftest.py) — do the routes actually respond sanely
   Usage:  python selftest.py     (exits non-zero on any failure)"""
import re, shutil, subprocess, sys, tempfile, os
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

fails = 0
print("="*56); print("RAVEN SELF-TEST"); print("="*56)

for mod in ("server", "local_llm", "llm_chat", "capabilities", "mcp_gate", "mcp_host", "mcp_runtime", "raven_sign", "raven_run"):
    print("\n[%s]" % mod)
    r = subprocess.run([sys.executable, str(ROOT / (mod + ".py")), "--selftest"],
                       capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    if r.returncode != 0:
        fails += 1; sys.stdout.write(r.stderr)

# leg 1: page.html inline JS must PARSE (a syntax error there silently kills every button)
print("\n[page.html JS]")
html = (ROOT / "page.html").read_text(encoding="utf-8")
m = re.search(r"<script>(.*?)</script>", html, re.S)
node = shutil.which("node")
if not m:
    print("  [FAIL] no <script> block"); fails += 1
elif not node:
    print("  [skip] node not found; cannot parse-check page JS")
else:
    fd, path = tempfile.mkstemp(suffix=".js")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(m.group(1))
    rc = subprocess.run([node, "--check", path], capture_output=True, text=True)
    os.unlink(path)
    if rc.returncode == 0:
        print("  [pass] page.html inline JS parses")
    else:
        print("  [FAIL] page.html JS:", (rc.stderr or "").strip().splitlines()[-1:]); fails += 1

# leg 2: real-browser UI click-through (clicks the actual buttons in the bundled Chromium)
print("\n[page.html UI - real browser]")
r = subprocess.run([sys.executable, str(ROOT / "ui_selftest.py")], capture_output=True, text=True)
sys.stdout.write(r.stdout)
if r.returncode != 0:
    fails += 1; sys.stdout.write(r.stderr)

# leg 3: route/tool behavioral check (each registered route returns sane output)
print("\n[routes - behavioral]")
r = subprocess.run([sys.executable, str(ROOT / "route_selftest.py")], capture_output=True, text=True)
sys.stdout.write(r.stdout)
if r.returncode != 0:
    fails += 1; sys.stdout.write(r.stderr)

# leg 4: management-route gate (a framed app cannot reach control routes or take a side effect)
print("\n[gate - app-context refusal]")
r = subprocess.run([sys.executable, str(ROOT / "gate_selftest.py")], capture_output=True, text=True)
sys.stdout.write(r.stdout)
if r.returncode != 0:
    fails += 1; sys.stdout.write(r.stderr)

print("\n" + "="*56)
print("RESULT:", "ALL GREEN" if fails == 0 else ("%d module(s) FAILED" % fails))
print("="*56)
sys.exit(1 if fails else 0)

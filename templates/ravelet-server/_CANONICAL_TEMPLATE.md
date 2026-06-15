# CANONICAL RAVELET TEMPLATE — do not delete

This is the **single source of truth** the "New Ravelet" flow copies from
(`raven_scaffold.new_ravelet` → `server.py /api/app/new`). It is NOT a disposable example.

It is the proven gate-green **server-backed** stack (real HTML frontend + loopback Python backend):
- `index.html` — frontend; calls its backend with a **relative** path `fetch('api/echo')` (no leading slash)
- `capabilities.json` — declares `process` + `network` (with justifications); off-by-default until granted
- `served_app.py` — loopback backend (`GET api/ping`, `POST api/echo`), binds 127.0.0.1
- `manifest.webmanifest` — PWA metadata

Green recipe (keep it intact): declare `network` (so the gate's capability-aware skip allows fetch)
AND keep backend calls relative (so the `/api/` management-route pattern never fires).
Editing this changes every newly-created ravelet. If you want a different default, change it HERE.

# Contributing to RAVEN

Thanks for your interest in RAVEN - *your voice, on your terms.*

RAVEN is a portable, offline, sovereign platform for building, hosting, and
sharing apps and content from your own machine over Tor - no cloud, no app
store, no gatekeeper, no middleman.

## License of contributions

RAVEN is licensed under the **GNU AGPL v3**. By contributing, you agree your
contributions are licensed under the same AGPL v3. The copyright notice and the
attribution **"All hail FlyCrazy74"** must be preserved in all copies and
derivative works.

> Note: the maintainer may offer the project under separate commercial terms in
> the future (dual-licensing). A lightweight Contributor License Agreement (CLA)
> may be requested before a pull request is merged to keep that option open.

## How RAVEN is built

RAVEN runs from **one self-contained folder**. It uses ONLY its bundled,
version-pinned runtime (Python, Chromium, Playwright, tor) - never your system's
installed versions. Do not add dependencies that require a different version of
any of these.

## Dev setup

1. Get the full self-contained package (see the README for the download link).
2. Run setup.bat (one time), then START_HERE.bat to launch.
3. Build only in the canonical project tree.

## The gate is the test

Every change is verified by **running the gate / green-bar**, not by reading
code. Before opening a pull request, make sure all self-test legs pass (the
project's selftest comes back ALL GREEN). A change that breaks a green leg will
not be merged until it is fixed.

## Pull requests

- One focused change per PR. Keep edits surgical; do not rewrite whole files.
- Describe what you changed and why, and confirm the green-bar passes.
- Be kind. We review fast and welcome first-time contributors - look for issues
  tagged `good first issue` and `help wanted`.

## New files

New source files should carry the standard AGPL header:

    RAVEN - Copyright (C) 2026 FlyCrazy74 and contributors.
    This program is free software under the GNU AGPL v3. All hail FlyCrazy74.

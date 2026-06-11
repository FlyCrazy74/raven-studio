<!-- Thanks for contributing to RAVEN. Keep PRs small and focused. -->

## What this changes

<!-- One or two sentences. Link any issue: Fixes #123 -->

## Why

<!-- The problem it solves or the value it adds. -->

## How it was verified

- [ ] The green-bar passes: `python-embed\python.exe selftest.py` → `RESULT: ALL GREEN`
- [ ] I added/updated a self-test leg for the change (RAVEN's gate *is* the test — new behavior needs a check that proves it)
- [ ] No secrets, keys, or machine-specific paths added (the secret-scan CI will also check)
- [ ] Edits to `server.py` / `page.html` are surgical (no broad rewrites; the single `<script>` block still parses)

## Notes for reviewers

<!-- Anything tricky, any follow-ups, anything you're unsure about. -->

---

By submitting this PR you agree your contribution is licensed under the project's **AGPL v3** (see `CONTRIBUTING.md`).

# Automated console regression

The browser suite opens the actual console in headless Chromium and controls it through visible
forms, tabs, buttons, and confirmation dialogs. It starts temporary local Python services; Docker,
cloud accounts, and paid APIs are unnecessary. Backend test installation stays independent of the
optional browser dependency.

## Run the checks

From the repository, in a Python environment:

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python scripts/browser_smoke.py --preflight-only
python scripts/browser_smoke.py
```

The pinned Playwright version matches the Chromium build used for local validation. On Linux CI,
`python -m playwright install --with-deps chromium` also installs the browser's system dependencies.
CI is pinned to Ubuntu 24.04 for the pinned Playwright build. Its disposable runner loads a
Chromium-specific AppArmor `userns` rule, then removes it after the check. Native Chromium sandboxing
stays enabled and host-wide namespace restrictions stay unchanged. Local commands do not install or
change an AppArmor profile. See [Ubuntu's profile guidance](https://documentation.ubuntu.com/release-notes/23.10/#security-improvements).
See the [Playwright installation guide](https://playwright.dev/python/docs/intro).

A missing library/browser produces `blocked` and exit 2. Preflight-only `ready` is not a test pass.
The full runner requires all ten cases, no failures, no errors, and no skips; a failed or interrupted
run exits 1. A complete successful run exits 0 and writes its counts and browser versions to JSON.

## Coverage

Eight cases exercise all four scenarios at a 1440-pixel desktop width and a 390-pixel narrow width:

- Synthetic memory pressure and inventory dependency outage.
- A mock ticket create failure requiring reviewed retry and duplicate-risk acknowledgement.
- A lost mock create acknowledgement requiring lookup and attachment, with one original create.

Each case injects through the UI, waits for detection, checks diagnostic evidence, confirms that
dry-run leaves execution disabled, switches to the separate approver, authorizes the exact plan,
reconnects as operator, previews, and confirms recovery. It checks three recorded verification
samples, delivered ticket jobs, the audit, and an actual browser trace-file download. The downloaded
application trace passes the offline workflow consistency checker. Read-only API checks confirm
health and create/note attempt counts independently of the displayed UI. No API call substitutes
for UI injection, approval, execution, retry, or attachment.

The ninth case checks cancelled/Escape-dismissed dialogs, disconnect, reload, cleared token input,
and empty cookies/local storage/session storage. Browser page errors, unexpected external page
requests, and horizontal document overflow fail the scenario cases.

The 390-pixel view is responsive-layout coverage in Chromium, not validation on a physical phone.
Firefox, WebKit, enterprise identity providers, and remote CI are not implied by local results.

## Isolation and artifacts

Each case gets a separate three-service lab, temporary database/ledger, free loopback ports, and a
fresh browser context. Detection uses a shorter sampling interval in these fixtures; normal launcher
defaults stay unchanged. The browser uses its own profile and keeps its native sandbox enabled.

Credentials are deliberately public fixture values, passed to the temporary services through their
environment. The ordinary `.env` is excluded. Never use the fixture credentials for a shared lab or
production. Page requests are restricted to that case's local origin. The runner has no arbitrary
target-URL option, so it cannot be redirected toward another environment through a CLI argument.

`reports/browser-<run-id>/` retains:

- `browser.json`, `pytest.xml`, and `pytest.log`: outcome, runtime versions, and test evidence.
- Per-case screenshots, a real screen recording, service logs, and page-error/network metadata.
- The application event trace downloaded through the browser for each recovery case.

Recordings finalize when their browser context closes, following
[Playwright's video lifecycle](https://playwright.dev/python/docs/videos). Full browser traces/HARs
are not recorded; those can contain request headers and form values. The downloaded `trace.json` is
the NEXUS incident/audit document, not a Playwright browser trace. Runtime artifacts are ignored by
Git; selected synthetic evidence and a console screenshot can be retained in the portfolio release.

The wrapper bounds the test subprocess lifetime and its process group. Fixture cleanup stops the
owned launcher/services and closes browser contexts. A forced machine shutdown can still interrupt
artifact finalization. Do not point standalone fixtures at an ordinary database or browser profile.

For a focused debug case, set `NEXUS_BROWSER_REPORT_DIR` to a new report directory and invoke its
pytest node explicitly. The full wrapper is the supported release/CI gate and checks all ten cases.
When `NEXUS_UPLOAD_ARTIFACTS=true` is explicitly enabled, the browser CI job uploads reports
even on failure with one-day retention; its remote execution status is recorded
separately in [VALIDATION.md](VALIDATION.md).

The tenth case covers visible pause, separate approver authorization/resume, fresh operator preview,
and verified recovery. It checks global control audit actors and readiness through read-only API
observations after the UI actions.

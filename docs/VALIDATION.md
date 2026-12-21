# Validation record — v0.9 staging controls

Performed December 17, 2026 using local disposable services and mock ITSM. No production service,
cloud deployment, live ServiceNow, or paid API was used. The published MVP's earlier remote evidence
is preserved in [the v0.8 public record](VALIDATION_V0_8_PUBLIC.md).

## Backend and safety controls

**266 tests passed**, with zero failures/errors/skips, on Python 3.13.11 / macOS arm64. The console
reported **45.33 seconds**; [the JUnit-derived summary](evidence/v0.9-tests.json) retains measured
runtime. Ruff lint/format and JavaScript syntax checks passed. The upstream Starlette TestClient/httpx
deprecation warning remains.

The new cases cover staging defaults, strict flags, authentication/role boundaries, deployment-gate
refusal, stale-resume rejection, persisted controls, transaction rollback, malformed stored controls,
paused preflight, approval preservation, in-flight verification, continued monitoring/delivery,
worker/database readiness failures, schema upgrade/downgrade protection, and rejection of non-finite
monitor/verification/approval timing that would defeat freshness or expiry bounds.

## Real local processes

The [staging smoke run](evidence/v0.9-staging.json) passed all seven named checks and owned cleanup.
Three sequential launches used the same temporary controller database but separate live process
instances. The run proved deployment-disabled side effects, pause persistence, detection and ticket
processing while paused, a non-mutating preview, refused execution with approval retained, refused
operator/stale resume, successful approver resume and approved recovery, and unchanged incident trace
after another restart. `GET /ready` succeeded while the target was unhealthy and execution paused.
All child services were stopped. The ordinary `.env`, database, and interactive walkthrough were excluded.

## Real Chromium

**All 10 cases passed**, with zero failures/errors/skips, in **128.23 seconds** (console duration).
The [browser report](evidence/v0.9-browser.json) retains Chromium 145.0.7632.6 / Playwright 1.58.0.
The earlier nine recovery/delivery/access cases passed; the tenth used visible controls to pause as
operator, authorize and resume as approver, then preview and execute verified recovery as operator.
Read-only API observations checked global audit actors, effective control state, and readiness.

The public CI run below verified all ten cases against the final committed assets. Local
screenshots/recordings remain runtime reports. The earlier published v0.8 media is historical.

## Public CI

Reviewed December 20, 2026: [pull-request run 50153467322](https://github.com/balu44445/nexus-itops/actions/runs/50153467322)
completed successfully on December 17 for source commit
`cbbf448e6d93a5f58d842cbd0368da632dff4892`. All six jobs passed on standard Ubuntu 24.04 runners.
The independent [branch run](https://github.com/balu44445/nexus-itops/actions/runs/50153456671)
also passed. The [API/log-derived summary](evidence/v0.9-ci.json) retains the observed job URLs,
timestamps, runtime versions, staging reports, and container/browser outcomes.

| Job | Observed outcome |
| --- | --- |
| Python 3.11.18 | 266 tests passed (16.78 seconds), lint/format, all three smoke modes, restart smoke, and all seven staging checks plus cleanup passed |
| Python 3.13.18 | Same checks passed; 266 tests completed in 13.59 seconds |
| Browser | 10 cases passed in 107.09 seconds; Chromium 145.0.7632.6 / Playwright 1.58.0 |
| Docker normal | Both fault scenarios, API contracts, binding checks, restart persistence, and cleanup passed |
| Docker ticket failure | Reviewed retry/recovery, restart persistence, and cleanup passed |
| Docker reconciliation | Existing-ticket attachment/recovery, restart persistence, and cleanup passed |

Docker Engine was 28.0.4 and Compose 2.38.2. The image builds and three-service container starts
were real. Controller readiness used `/ready`; separate API checks and retained incident/job history
passed after restart. All three jobs observed a changed controller host port and revalidated bindings.
No particular Python patch version inside the floating `python:3.13-slim` image is inferred from the
host-side Python version.

Each Python job ran the staging smoke independently, including its three launches and owned cleanup.
The browser profile-removal step passed. Artifact uploads were skipped in all six jobs; the retained
summary derives from API metadata and public job logs, not uploaded runtime reports or recordings.
Documentation-only commits may follow the tested source commit to publish this evidence.

The [draft PR](https://github.com/balu44445/nexus-itops/pull/1) remains the review boundary for this
increment. Passing local/CI tests establish the listed controlled-lab behavior, not production readiness.

## Scope and limits

This increment supplies local staging controls. Static role tokens, local origins, one SQLite
controller, mock ITSM, and the current network boundaries remain. No OIDC identity, distributed
lease, real infrastructure runbook, external staging deployment, load evaluation, backup/restore
drill, or live ServiceNow validation is claimed. See the [production roadmap](PRODUCTION_READINESS.md).
A pause blocks new action starts; it does not cancel an in-flight action, suppress monitoring or
pause external ticket writes. Readiness measures database readability and worker progress.

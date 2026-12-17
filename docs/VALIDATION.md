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

The final input styling was adjusted during the local suite; subsequent public CI runs verify the
entire suite against the committed final assets. Local screenshots/recordings are runtime reports,
not new published portfolio videos. The earlier v0.8 media remains historical.

## Public CI

Remote verification for this increment is pending. Earlier v0.8 CI results do not establish v0.9 results.

## Scope and limits

This increment supplies local staging controls. Static role tokens, local origins, one SQLite
controller, mock ITSM, and the current network boundaries remain. No OIDC identity, distributed
lease, real infrastructure runbook, external staging deployment, load evaluation, backup/restore
drill, or live ServiceNow validation is claimed. See the [production roadmap](PRODUCTION_READINESS.md).
A pause blocks new action starts; it does not cancel an in-flight action, suppress monitoring or
pause external ticket writes. Readiness measures database readability and worker progress.

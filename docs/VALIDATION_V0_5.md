# Validation record — v0.5

Performed December 9, 2026 (America/New_York). All operational checks used isolated local services
and mock ITSM. No production infrastructure, paid service, or live ServiceNow was used.

## Automated tests

- Python 3.13.11 on macOS arm64 with pinned dependencies.
- **155 passed, 0 failures, 0 errors, 0 skipped**; latest console output reported 4.52 seconds.
- Ruff checks and JavaScript syntax validation passed.
- One upstream Starlette TestClient warning remains about the future `httpx2` transition.

The [JUnit-derived summary](evidence/v0.5-tests.json) retains counts and measured duration. Thirteen
new cases cover public assets without credentials, security headers, roles, read-only overview
semantics, four allowlisted demo choices, forbidden roles/inputs, non-mock blocking, overlapping
incidents, unfinished delivery, and redacted injection failure. Previous service, policy,
persistence, delivery, trace, reconciliation, and metrics tests pass.

## Browser workflow checks

A real local browser opened the console against a temporary three-process lab with fixture
credentials and a separate temporary database/mock ledger. Observed outcomes:

1. Operator access showed healthy services and injected memory pressure after confirmation.
2. Two matching detection samples opened the incident. Evidence showed orders HTTP 503, stock HTTP
   200, and synthetic memory 96%. Dry-run left the fault active; execution stayed disabled.
3. The separate approver view offered approval without execution. The operator reconnected after
   approval, previewed, and confirmed execution. Both services became healthy. Three recovery
   samples and one consistent execution/recovery workflow were displayed.
4. A second scenario lost a saved mock ticket acknowledgement. Delivery showed
   `MockAcknowledgementLost`, one create attempt, and a correlation candidate. Confirmed attachment
   marked delivery successful with **one create attempt**. Approved service recovery then delivered
   the note with **one note attempt**. No second create was dispatched.
5. Audit displayed reconciliation, approval, dry-run, execution, verification, and delivery events.
   The captured browser error log was empty. Reload returned to Disconnected and cleared records.
   The default narrow view rendered stacked cards and controls legibly.

These are local interactive checks, not automated cross-browser or accessibility coverage. Full
trace download is implemented and its API tested; a browser file download was not checked.

## Live local HTTP regression

The isolated smoke runner passed both scenarios and stopped its owned processes. Retained evidence:
[memory](evidence/v0.5-memory.json), [inventory](evidence/v0.5-dependency.json), and
[run metadata](evidence/v0.5-smoke.json). Unapproved execution was blocked, dry-run left the fault
active, and approved execution produced three verified health samples for each scenario.

| Scenario | Observed detection | Execution and verification | Verified samples |
| --- | --- | --- | --- |
| Synthetic memory pressure | 3.9301 s | 0.6703 s | 3 |
| Injected inventory outage | 3.1080 s | 0.6859 s | 3 |

These are individual local runs, not an MTTR/SLA claim. Scripted approval time does not measure human
decision time. Earlier repeated measurements remain in the v0.4 validation record.

## Limits and previous checkpoints

The optional offline wheel build could not run because the validation environment lacks setuptools;
source-tree execution and the static asset routes were tested. Docker/Compose runtime is unavailable here. Python 3.11 and remote GitHub Actions remain configured
but unexecuted. Live ServiceNow behavior, enterprise identity, distributed coordination, load tests,
formal GENESIS integration, and production diagnostic accuracy remain unvalidated. One visible
correlation match is not global uniqueness or provenance proof.

Historical validation: [v0.4](VALIDATION_V0_4.md), [v0.3](VALIDATION_V0_3.md),
[v0.2](VALIDATION_V0_2.md), [v0.1](VALIDATION_V0_1.md).

# SSO validation — v0.10 staging increment

Source branch: `codex/oidc-sign-in`, based on `codex/staging-controls`. No production system or
live ServiceNow instance is involved. Existing v0.9 evidence remains historical and is not
claimed as validation of these changes.

On December 21, 2026, **301 tests passed** in **10.67 seconds** on Python 3.13.11 / macOS 26.5.2
arm64, source `720fc44ab849322de10b2cf9d8007c721fff4eb2`. Ruff lint/format and whitespace checks
passed. Two upstream httpx integration deprecation warnings remain. Earlier local attempts were
interrupted by disk exhaustion (`ENOSPC` / SQLite disk I/O errors); the final complete run had zero
failures, errors or skips after disposable test files were cleared.

The 35 additional tests exercise the real Authlib/joserfc client with a protocol fixture, including
code/PKCE exchange, ID-token identity claims, missing/dual roles, separate approved recovery,
same-subject role changes, trace verification, approval policy binding, CSRF/origin checks, session
expiry/rotation/persistence, logout revocation, transactional login audit, local-token refusal,
provider endpoint restrictions, explicit HTTP loopback settings, and schema downgrade protection.

## Real provider and public CI

Both [branch run 50832004932](https://github.com/balu44445/nexus-itops/actions/runs/50832004932)
and [pull-request run 50832017993](https://github.com/balu44445/nexus-itops/actions/runs/50832017993)
completed successfully on December 21, 2026 for source head
`c66ba70cd43ed6a26ea706d6ca666356cdcc9082`. All **seven jobs** passed in each run on standard
Ubuntu 24.04 runners. [Curated API/log evidence](evidence/v0.10-ci.json) retains job URLs and safe
runner summaries. Artifact uploads were **skipped in every job** and remain opt-in.

| Branch-run job | Observed result |
| --- | --- |
| Python 3.11 | 301 tests passed in 16.09 seconds; lint/format, all three service smokes, restart smoke, seven staging checks and cleanup passed |
| Python 3.13 | 301 tests passed in 14.79 seconds; the same smoke and staging checks passed |
| Browser | All 10 existing cases passed in 97.77 seconds; Chromium 145.0.7632.6 / Playwright 1.58.0 |
| SSO | Real Keycloak 26.8.3 development container and Chromium 145.0.7632.6; all nine named checks passed |
| Containers: normal | Real image build, scenarios, API contracts, restart persistence, bindings and cleanup passed |
| Containers: ticket failure | Reviewed delivery/recovery, restart persistence and cleanup passed |
| Containers: reconciliation | Existing-ticket attachment/recovery, restart persistence and cleanup passed |

The SSO check used real browser authorization-code/PKCE logins for the operator, approver, and
operator again. It observed role refusals, separate approval, non-mutating preview, verified service
recovery, valid trace, reload persistence, empty local/session storage, and local logout. The
runner returned success only after service/container cleanup completed. No live enterprise tenant,
production service, or live ServiceNow was used. The first CI attempts timed out on Keycloak's
existing-account reauthentication screen; using its restart-login control fixed account selection.
The final runs above passed. Docker is unavailable on this Mac, so the real provider/container
results are remote CI results, not local execution claims.

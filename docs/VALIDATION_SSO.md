# SSO validation — work in progress

Source branch: `codex/oidc-sign-in`, based on `codex/staging-controls`. No production system or
live ServiceNow instance is involved. Existing v0.9 evidence remains historical and is not
claimed as validation of these changes.

Local lint and formatting passed. Functional tests using the real Authlib/joserfc client and
an HTTP protocol fixture exercised login, claim validation, separate roles, approved recovery,
trace verification, CSRF, expiry, rotation, and logout. Local suite attempts were interrupted
by macOS disk exhaustion (`ENOSPC` / SQLite disk I/O errors). They are not a clean suite pass.

The new CI job runs a real Keycloak development container and Chromium against owned loopback
fixtures. Its results must be recorded here after observation. Docker is unavailable locally,
so no local Keycloak pass is claimed.

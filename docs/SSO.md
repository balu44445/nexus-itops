# Browser SSO — staging increment v0.10

NEXUS supports an explicit `oidc` authentication mode using Authlib's authorization-code
flow with PKCE. Local token mode remains the default for the isolated walkthrough. OIDC mode
requires the staging profile and never accepts the local operator or approver tokens.
This increment does not authorize a production deployment or add production runbooks.

## Run the disposable Keycloak check

Prerequisites: Python 3.11+, a local Linux Docker daemon with Compose v2, and Chromium from
Playwright. The test refuses remote Docker endpoints. Standard public CI also runs this check.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements-browser.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python scripts/sso_smoke.py
```

The runner creates an owned Keycloak 26.8.3 development container, temporary realm, random
fixture credentials, exact callback URI, two separate accounts, and three local NEXUS services.
It uses a real Chromium login for each role. API calls using that browser's session then check
role refusals, separate approval, dry-run, verified recovery, and the exported trace. Browser
reload, empty web storage, and local sign-out are checked as well. Execution and injection are
enabled only for these disposable demo targets; ITSM stays mocked. All services and temporary
realm data are removed afterward. No administrator account, external tenant, or paid service is
needed. There are no browser recordings, token dumps, or credential-bearing failure reports.

The safe summary is `reports/sso-smoke.json`. A missing prerequisite is a nonzero blocked result,
never a pass. CI artifact upload stays opt-in. See [validation](VALIDATION_SSO.md) for observed
results; instructions and tests alone are not evidence of a successful provider run.

## Configure your own non-production identity provider

Register a confidential OpenID Connect client with authorization code, PKCE S256, and
`client_secret_basic`. Disable implicit flow, password grants, and service accounts for this
browser client. Register **only** `https://your-nexus-host/auth/callback` as the redirect URI.
Discovery's issuer must exactly match your configured issuer. This first adapter requires the
authorization, token, and public-key endpoints to share that issuer's origin, and RS256 ID tokens.
Providers with separate endpoint origins or a different algorithm require a reviewed adapter
change; they are not claimed to interoperate with this version.

Map assigned application roles into a multivalued **signed ID-token** claim `nexus_roles`.
Assign `nexus-operator` or `nexus-approver`, exactly one per account. Unrelated roles are ignored;
missing, malformed, and dual application roles are rejected. Keycloak's realm-role mapper is
shown in `scripts/sso_smoke.py`. No provider access-token role claim or browser-supplied role is
trusted. No provider userinfo endpoint is needed.

Set the following values through your local process environment or ignored `.env` file:

| Variable | Meaning |
| --- | --- |
| `NEXUS_PROFILE=staging` | Explicit staging profile |
| `NEXUS_AUTH_MODE=oidc` | Disable local-token authentication |
| `NEXUS_PUBLIC_ORIGIN` | Exact externally visible HTTPS origin, without a path |
| `NEXUS_OIDC_ISSUER` | Exact issuer from provider discovery |
| `NEXUS_OIDC_CLIENT_ID` | Registered confidential client |
| `NEXUS_OIDC_CLIENT_SECRET` | Generated secret, at least 24 characters |
| `NEXUS_OIDC_SESSION_SECRET` | Separate generated secret, at least 32 characters |
| `NEXUS_OIDC_SESSION_SECONDS=300` | Fixed application lifetime, allowed range 60–900 seconds |
| `NEXUS_OIDC_ROLES_CLAIM=nexus_roles` | Top-level signed role claim |
| `NEXUS_OIDC_OPERATOR_ROLE=nexus-operator` | Operator assignment |
| `NEXUS_OIDC_APPROVER_ROLE=nexus-approver` | Approver assignment |
| `DEMO_ADMIN_TOKEN` | Separate existing demo service credential |
| `NEXUS_DB_PATH` | New staging database or a backed-up copy; never an active demo database |

Generate secrets with `secrets.token_urlsafe(32)` and store them directly in your secret manager
or ignored environment file; do not commit, paste into tickets, or expose them as command arguments.
Start with `python scripts/local.py` and visit `/console` to use **Sign in with SSO**. This local
launcher still binds only loopback demo services. Keep deployment execution/injection flags false
unless running your own isolated fixtures with explicit authorization.

HTTPS is required for the public origin and issuer. For a wholly loopback development lab only,
`NEXUS_OIDC_ALLOW_HTTP_LOOPBACK=true` permits HTTP for `127.0.0.1`, `localhost`, or `::1`.
The automated Keycloak runner sets this explicitly. Its cookies use development names and lack
the Secure flag. HTTP loopback cookies are host-scoped across ports; do not share that fixture
host with untrusted services. This exception must remain disabled for a shared staging deployment.

## Sessions, approvals, and operations

- Authlib verifies ID-token signature, audience, issuer, nonce, and expiry. Application sessions
  expire at the earlier of the verified token expiry and configured maximum; activity does not
  extend them. There is no refresh-token storage or silent renewal. Role revocation at the provider
  takes effect at the next login or session expiry (normally at most five minutes), not immediately.
- The browser gets an opaque HttpOnly, SameSite=Lax cookie. HTTPS uses `__Host-` names, Secure,
  path `/`, and no Domain. A second signed HttpOnly cookie holds only transient OAuth flow state
  (including nonce/PKCE verifier); it is cleared after callback. Provider tokens are not persisted
  in browser storage, database, or audit. JavaScript holds only a CSRF nonce and session metadata
  in memory. Cookie-authenticated mutations require the exact Origin plus that nonce.
- The database stores a hash of the application session ID, verified issuer/subject, assigned
  role, CSRF nonce, expiry, and configuration binding. Login and logout commit atomically with
  global audit events. Session storage is capped at 1,000 live rows, with expired rows purged on
  login. Successful login rotates the existing local session. Logout revokes that session only;
  it does **not** log out of the provider or other devices. A fresh login prompts for credentials.
  Keycloak may show the previous account on that screen; use its restart-login control to choose
  another account. Reload the console after changing an account in another tab.
- Audit actors are canonical issuer/subject pairs, independent of display names and current roles.
  A person who changes roles cannot execute their own approval. Changing issuer, client, role map,
  public origin, or lifetime invalidates sessions and requires renewed approval. Rotating the
  session secret invalidates sessions. Existing local approvals cannot be used in OIDC mode.
- Schema 4 adds sessions without rewriting incident or audit history. Older controllers refuse
  this database. Back up while stopped, test with a copy, and retain the backup for rollback.
  Never point two controllers at one file. SSO retains the single-controller SQLite limitation.
- Trace v2 records the actor role and identity-policy binding. Historical v1 local traces remain
  readable. These are workflow consistency checks, not independently signed identity attestations,
  tamper-proof audit, or a GENESIS integration.

Use the supplied launcher/container command, which disables access logs. If you run Uvicorn
yourself, include `--no-access-log`. Configure any proxy, tracing agent, and monitoring tool to
suppress callback query strings, Authorization/Cookie headers, and token endpoint bodies. Keep
Authlib and HTTP client debug logging disabled. Provider responses/errors are reduced to generic
messages and exception classes. Place the controller behind your approved HTTPS ingress; restrict
health/metrics/docs and terminate TLS according to your environment's policies. Readiness includes
the session table; it does not assert that the provider is currently reachable.

This version supports browser sessions only in OIDC mode. Machine/API bearer clients, immediate
revocation/back-channel logout, IdP availability monitoring, enterprise tenant configuration,
distributed sessions, HA storage, and production target adapters remain separate work.

References: [Authlib 1.9.12](https://pypi.org/project/Authlib/1.9.12/),
[Keycloak OIDC endpoints](https://www.keycloak.org/securing-apps/oidc-layers),
[Keycloak containers](https://www.keycloak.org/server/containers).

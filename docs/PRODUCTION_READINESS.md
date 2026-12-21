# Staging controls and the path to production

The v0.10 increment adds [OIDC browser sign-in](SSO.md), short-lived sessions, identity-bound
approvals, and schema 4. The local-token staging walkthrough below remains available. Its v0.9
schema and identity descriptions are historical context; see [SSO validation](VALIDATION_SSO.md)
for the current branch's observed results. Production targets and deployment remain unimplemented.

Version 0.9 is the first hardening increment for a **local staging pilot with demo targets**.
It does not authorize or implement production targets, remote shell commands, public ingress,
enterprise identity, or distributed workers. The controller still accepts fixed local demo origins.
No hosting target or real service has been supplied, so development remains local and mock-only.

## Start a separate staging lab

Use the README Python environment and generated private `.env` credentials. These overrides leave
ordinary lab data alone and keep the three services on distinct loopback ports:

```sh
NEXUS_PROFILE=staging \
NEXUS_EXECUTION_ENABLED=false NEXUS_DEMO_CONTROLS_ENABLED=false \
NEXUS_DB_PATH=data/staging/nexus.db SERVICENOW_MODE=mock \
NEXUS_PORT=8100 DEMO_PORT=8101 INVENTORY_PORT=8102 \
python scripts/local.py
```

Open `http://127.0.0.1:8100/console`. Connect using an existing generated role credential from
`.env`. Detection, evidence, approval, preview, and ticket processing remain available; controller
fault injection and new remediation starts are disabled. The demo services' own token-protected
fault endpoints remain laboratory fixtures; this is not an external infrastructure adapter.
The staging profile above is for the Python launcher. The existing Compose stack remains a demo
lab; setting a host profile variable alone does not convert it into a staging deployment.

| Configuration | Demo default | Staging default |
| --- | --- | --- |
| `NEXUS_PROFILE` | `demo` | Explicit `staging` |
| `NEXUS_EXECUTION_ENABLED` | `true` | `false` |
| `NEXUS_DEMO_CONTROLS_ENABLED` | `true` | `false` |

New flags and `NEXUS_MONITOR_ENABLED` accept only `true` or `false` (case-insensitive). Malformed
values refuse startup. Monitor, verification, and approval timing must be finite. Unsupported profiles, including `production`, are rejected. In a disposable
mock-only lab, explicitly enabling a capability permits its use; it does not relax approvals,
allowlisted actions, fresh evidence checks, role separation, or verification requirements.

## Pause and resume new recovery actions

The connected console shows a separate execution-control panel. Enter a single-line reason of
8–300 characters and confirm **Pause execution**. Either authenticated role can pause; only an
approver can **Resume execution**. Deployment-disabled execution cannot be enabled through the API.
Resuming never supplies approval for an incident. Existing approvals retain their ordinary expiry;
operators still preview the current plan before using the UI execution control.

The server checks the gate immediately before committing execution intent and issuing the allowed
side effect. A pause arriving during fresh-evidence collection is honored without consuming the
approval or invoking recovery. An already-started action completes its verification. This control
is not cancellation or rollback, and does not pause fault injection, monitoring, or ticket delivery.

Pause state is an append-only global audit event in the controller database. Its revision is the
audit sequence number. Revision checks and the control event commit in one transaction. The console
captures that revision for each confirmation; stale requests receive HTTP 409 and must refresh.
Unknown or malformed stored controls disable execution. A restart retains the pause, and database
schema **3** makes older controllers refuse the file rather than ignore the new control contract.

For API use, read `GET /api/controls/execution`, then submit:

```json
{"paused": true, "expected_revision": 0, "reason": "Pause for operational review"}
```

Send that body to `POST /api/controls/execution` with the role's `X-Nexus-Token` header. Use the
actual returned revision, not the example zero. To resume, use `paused: false` with approver access.
Audit reasons are operational records; keep credentials and other secrets out of them. Global
control events appear in the authenticated paginated `/api/audit` stream. Per-incident trace exports
contain that incident's events, so they do not include the global control-change stream.
`nexus_execution_enabled` exposes the effective gate as a 0/1 metric.

## Liveness and readiness

`GET /health` remains controller liveness. `GET /ready` returns HTTP 200 only when the audit database
is readable and both workers are running with recent successful iterations. Otherwise it returns
503 with boolean checks and no private exception details. Monitor freshness is bounded by the
larger of 10 seconds and three sampling intervals; delivery freshness is bounded by 10 seconds.
Disabling workers intentionally leaves readiness false. These probes do not write an audit event.

A target outage or an execution pause does not make the controller unready if its own workers are
operating. Readiness checks database readability and worker progress; it is not a database write,
backup, replication, failover, or production-capacity guarantee. Compose now uses `/ready` for the
controller healthcheck; its fixture service readiness checks retain their existing semantics.

## Reproduce the checks

```sh
python -m pytest -q
python scripts/staging_smoke.py
python scripts/browser_smoke.py
```

The staging smoke runner owns random credentials, ports, temporary databases, and three sequential
local service launches. It excludes ordinary `.env` and inherited deployment settings. It checks
safe defaults, deployment-gate refusal, persisted pauses, paused dry-run and blocked execution,
continued detection/delivery, stale-resume refusal, verified recovery after approver resume, and
retained history after another restart. It stops its owned processes and saves `staging.json`,
service logs, and a synthetic incident trace under `reports/staging-<id>/`.
The browser suite adds a visible pause/resume and recovery case to the earlier nine cases.
See [validation](VALIDATION.md) for observed results rather than treating configuration as execution.

## Remaining production decisions and implementation

| Stage | Required outcome before advancing |
| --- | --- |
| Pilot definition | Choose hosting, service owner, one non-production target, permitted actions, approval ownership, and rollback expectations |
| Identity and access | Verified OIDC identities, explicit role mapping, credential rotation, session expiry, TLS, and protected operational endpoints |
| Service adapter | Inventory-backed target allowlist, narrow credentials, bounded network access, reviewed runbook and rollback for the named target |
| Data and operations | Supported shared storage/leases if multiple workers are required; backup/restore drill, retention policy, off-host audit, monitoring and alerts |
| Evaluation | Fault/failure/load trials, sustained observation window, recovery and rollback evidence, and a reviewed incident runbook |
| Limited release | Human-approved rollout with execution disabled initially, then narrowly enabled runbooks after pilot evidence and owner review |

These outcomes require the actual environment and owner choices. This release does not claim them
as complete. GENESIS trace verification remains complementary; no integration has been invented.

The authorization design follows [OWASP's server-side permission guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html).
Separating worker readiness from process liveness follows the [Kubernetes probe model](https://kubernetes.io/docs/concepts/workloads/pods/probes/);
no Kubernetes deployment is included or claimed by this increment.

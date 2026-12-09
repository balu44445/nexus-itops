# Local boundaries and known limitations

## Enforced controls

- Loopback-only published ports and a fixed local demo target allowlist (`localhost`, `127.0.0.1`,
  Compose hostnames `demo` and `inventory`, separately scoped to their clients). No API accepts a target URL from a request.
- Three distinct generated credentials; operator and approver permissions are separate. Default
  execution is dry-run. Unknown actions and extra request fields are rejected.
- Two fixed action/target/endpoint mappings; no subprocess execution, Docker control, host mounts,
  infrastructure credentials, or cloud APIs in the engine.
- Fault-ID and boot-ID checks, fresh preflight evidence, approval expiry, approval consumption,
  execution serialization, multiple recovery samples, and duplicate-action rejection.
- Persistent incident and audit records. External error bodies, tokens, and auth headers are not
  placed in audit details; error records contain exception class names.
- HTTP redirects and environment proxy inheritance are disabled for controller outbound clients.
  Optional ServiceNow calls use verified HTTPS and a restricted hostname format.
- The Compose lab is mock-only for ITSM with an internal network, non-root containers, dropped
  capabilities, and read-only root filesystems.

## Boundaries that remain demonstrations

The local machine owner holds all demo credentials and can call the demo restore endpoint directly.
The role model demonstrates authorization logic, not organizational separation of duties. HTTP is
appropriate only for this loopback/internal laboratory. Do not expose these ports on a shared network.

The audit is append-only through the application API, not cryptographically tamper-proof. Anyone
with filesystem/database access can alter it. SQLite data, reports, and `.env` are local files, not a
managed secret store or encrypted evidence vault. Protect them with normal local account permissions.

There is one controller worker, one order process, and one inventory process. An in-memory lock does not provide distributed
coordination; multi-worker mode is unsupported even though the database deduplicates active incidents.
Probe state is sampled sequentially and may change between requests. Conservative matching and
fresh preflight checks reduce stale decisions but do not establish distributed atomicity. Demo fault
comparison and mutation are atomic only within each target's single event loop. Repeated health
samples must have consistent boot identities; approved recovery requires the instances in the plan.

The demo's fault state is intentionally ephemeral. Restarting it clears synthetic pressure and changes
its boot ID. This revokes old plan applicability; repeated healthy samples can close the incident as
external recovery. Controller history persists separately in SQLite.

History reads are paginated and metrics use SQL aggregates. Full trace exports load all events for
one incident. The API has no rate limits, retention policy, SSO, tenant isolation, migrations framework,
or high-availability design. Keep laboratory history modest; these choices need review before
operational deployment. `/health` is controller liveness, while
`nexus_monitor_errors_total` and the audit expose monitor errors. It is not a deep readiness check.

There are no automatic action retries, real infrastructure runbooks, automatic rollback, or claims of
root-cause accuracy beyond the injected fault. An unknown outage stays manual. A failed verification
does not mark recovery successful. A healthy synthetic test does not establish availability under load.

The offline trace checker validates recorded workflow consistency. It cannot detect a coordinated
rewrite of the local database or report, prove that events originated from this application, or
replace an external audit anchor. A valid pending trace does not mean the incident has recovered.

Ticket jobs are durable but do not establish exactly-once external delivery. Never-started pending
jobs may be dispatched after restart; a previously attempted or interrupted request enters review.
Operator retry requires explicit duplicate acknowledgement. Changing adapters or instances cannot
redirect a queued job or recovery note. Legacy REST ticket references without a recorded original
instance are blocked from automatic patching. Existing history is readable; old delivery intents
are not retroactively created. The worker and its in-memory lock are single-process controls.

Existing-ticket reconciliation performs bounded read-only lookup, then requires an operator's
expected ID to agree with a fresh visible match. It does not create a ticket. Missing, conflicting,
or unreadable evidence remains in review. Create retries check lookup first, but ACL visibility,
external edits, and eventual consistency prevent a guarantee of global absence or exactly-once
delivery. Mock record storage is separate from job intent storage and contains no credentials.

## Optional ServiceNow sandbox

`SERVICENOW_SANDBOX_ACK=sandbox-only` is an explicit operator assertion. A hostname cannot prove
that a ServiceNow instance is non-production. Only configure a development/sandbox instance you
control. The adapter is optional and has not been validated against a live instance. Do not supply
production credentials. The automated demo refuses REST mode.

ServiceNow authorization depends on the sandbox token's actual roles/ACLs. No credential provisioning,
token refresh, licensed ITOM feature, or enterprise policy enforcement is included. REST mode can send
the local synthetic evidence to that sandbox; keep future evidence free of customer or production data.

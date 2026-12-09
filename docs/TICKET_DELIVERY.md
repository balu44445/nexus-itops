# Durable ticket delivery

NEXUS stores ticket creation and recovery-note intents alongside the incident/audit event in one
SQLite transaction. Delivery is optional to local recovery: a verified service stays resolved even
if ticket creation is blocked, a recovery note fails, or shutdown interrupts post-recovery delivery.
The queue works in free mock mode and with the optional sandbox REST adapter.

## States and delivery order

```mermaid
stateDiagram-v2
    [*] --> pending: queued create / eligible note
    [*] --> waiting_for_create: note has no confirmed ticket
    waiting_for_create --> pending: create delivery confirmed
    pending --> in_flight: claimed before outbound call
    pending --> needs_review: adapter or target identity blocked
    in_flight --> delivered: adapter response confirmed
    in_flight --> needs_review: error / unknown result / restart interruption
    needs_review --> pending: operator review and explicit acknowledgement
    needs_review --> delivered: fresh match + operator-confirmed reconciliation
    delivered --> [*]
```

Each incident has at most one `create` job and one `recovery_note` job, enforced by a unique database
constraint. Each job retains its original incident snapshot, adapter identity, status, claimed
attempt count, timestamps, and result/error. Public job reads omit the full payload; the incident
and trace APIs expose the incident evidence separately to authenticated readers.

The first attempt runs inline after queuing. A single background worker checks for eligible pending
jobs once per second and dispatches up to two per pass. It does not load the payloads of completed
history. A recovery note with no ticket reference stays in `waiting_for_create` until creation is
confirmed. Delivery results update job metadata rather than overwriting the incident document.

When `NEXUS_MONITOR_ENABLED=false`, background monitoring and the delivery worker are disabled;
inline first attempts and explicit operator flush/retry remain available. Multi-worker or distributed
delivery is unsupported. External request timeouts can add latency to inline operations; no delivery
or detection SLA is promised.

## Restart and uncertainty

A never-started `pending` job can be dispatched after a controller restart. An `in_flight` job is
changed to `needs_review` with `DeliveryInterrupted`: its request may have reached the external
service before the process stopped. Failed attempts also enter review rather than being replayed.

This prevents automatic duplication after ambiguity, but does not make external writes exactly-once.
A timed-out create may already exist. Inspect the sandbox using the incident's `correlation_id`
before deciding whether retry is appropriate. The operator can now preview and attach a single
fresh visible correlation match without another create. Create retries also perform a lookup and
are blocked by visible or conflicting evidence. Missing or unreadable matches do not automatically
authorize another write. See [reconciliation contract](RECONCILIATION.md).

Job identity includes adapter mode and, for REST, the original instance origin. Credentials are not
stored in jobs; rotating a token for the same instance does not change identity. A different mode
or instance is blocked. A recovery note additionally checks the origin recorded by ticket creation.
Legacy REST references with no recorded origin are blocked from automatic patching. Legacy documents
remain readable, but missing historical delivery intents are not retroactively generated.

## API

`GET /api/incidents/{id}/tickets` requires operator or approver credentials and shows statuses,
attempts, results, and exception class names. `POST /api/tickets/flush` is operator-only and dispatches
up to two eligible pending jobs; it cannot replay `needs_review` or delivered jobs.

Errors are exception class names or explicit policy codes, without remote response bodies. An
operator can retry a job awaiting review using `POST /api/incidents/{id}/tickets/retry`:

```json
{"operation": "create", "acknowledge_possible_duplicate": true}
```

Use `recovery_note` for the note job. The acknowledgement defaults to false. Wrong roles, missing
acknowledgement, delivered jobs, and changed adapter identity are rejected. A retry response contains
the resulting job statuses; HTTP 200 does not by itself mean the external delivery succeeded. An
origin mismatch cannot be overridden by the duplicate acknowledgement.

Use `POST /api/incidents/{id}/tickets/reconcile` with `{}` for a preview, then with
`{"dry_run":false,"expected_sys_id":"<previewed ID>"}` to attach after a fresh lookup. It is
operator-only. Reconciliation does not increment create-attempt counts and can unblock a waiting
recovery note. Neither lookup nor preview dispatches a create.

Queue metrics are gauges: `nexus_ticket_jobs_pending`, `nexus_ticket_jobs_in_flight`,
`nexus_ticket_jobs_needs_review`, and `nexus_ticket_jobs_waiting_for_create`.

## Reproducible outage demo

```sh
python scripts/smoke.py --ticket-failure
```

The isolated lab uses fresh temporary credentials/database/ports and injects one mock create failure.
It demonstrates blocked automatic replay, dry-run and approval gates, verified local recovery before
ticket delivery, a waiting recovery note, rejected unacknowledged/wrong-role retries, and a reviewed
create followed by a single note delivery. It retains the checks, audit, job snapshots, and workflow
verification report, then stops its processes. No ServiceNow network calls occur.

`SERVICENOW_MOCK_CREATE_FAILURES` controls 0-5 injected mock create failures. The failure harness sets
one; the normal smoke harness explicitly sets zero. Run the ticket-outage demo separately from the
benchmark. Normal demos confirm the running controller reports mock mode before injecting a fault.

Tests cover atomic rollback, reopen/restart, single delivery, no automatic replay, retry permissions,
waiting-note activation, adapter/legacy-origin protection, background draining, state-preserving
late delivery, and cancellation after verified recovery. Live ServiceNow remains untested.

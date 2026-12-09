# Existing-ticket reconciliation

A create request can save a ticket while its response is lost. Replaying it may create another
ticket. NEXUS v0.4 adds operator-controlled lookup and attachment for a create job in `needs_review`.
It preserves the original adapter-instance binding and never posts a create during reconciliation.

## Preview and attach

1. Call `POST /api/incidents/{id}/tickets/reconcile` with `{}` using the operator credential. Dry-run
   is the default. The adapter reads visible records whose `correlation_id` equals the incident UUID.
2. A single consistent visible match returns its ID, number, and lookup metadata. The create job
   remains in review. No local attachment or outbound create occurs.
3. Confirm the previewed ID and call the same endpoint with:

```json
{"dry_run": false, "expected_sys_id": "<previewed ID>"}
```

The endpoint repeats the lookup. Only an unchanged, single consistent match can be attached. The
create job becomes delivered without increasing its claimed create-attempt count, an operator
`ticket_reconciled` audit event is recorded, and a waiting recovery note becomes eligible. Attachment
and note activation commit together. Eligible notes can subsequently be sent by the delivery worker.

The operation requires an existing create job awaiting review and the original adapter identity.
Missing expected IDs, stale IDs, wrong roles, changed instances, or already delivered jobs are rejected.
Legacy records with no create job are not retroactively attached to an unproven origin.

## Conservative outcomes

- No visible match: `attached:false`, `reason:no_visible_match`; the job stays in review.
- Multiple matches, pagination evidence, or inconsistent counts: `attached:false` with
  `reason:ambiguous_or_incomplete_lookup`; the job stays in review.
- Read/authentication/validation errors: HTTP 502 with a generic error; the original delivery state
  is preserved and only an exception class is audited.
- A single match: preview is non-mutating; attachment requires explicit confirmation after a fresh read.

Create retries also perform a correlation lookup after the existing acknowledgement and identity
gates. Any visible or conflicting evidence blocks another create and points the operator to
reconciliation. An empty visible result still needs the separate explicit duplicate acknowledgement
before retry. There are no automatic retries or automatic attachments after ambiguous delivery.

## REST contract and limits

The sandbox Table API request is `GET /api/now/table/incident`, filtered by a canonical incident UUID,
with `sysparm_limit=2` and fields `sys_id,number,correlation_id`. Every returned correlation ID must
match. IDs and record fields are bounded and validated. `X-Total-Count` and next-page evidence prevent
a partial response from being mistaken for a unique match. NEXUS never follows the next-page URL.
See the official [ServiceNow Table API](https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html).

A visible single match is not a global uniqueness or provenance proof. Instance ACLs, domain
visibility, external edits, and eventual consistency can hide or change records. A missing match is
not proof that no ticket exists. The read and local attachment are not one distributed transaction.
Exactly-once external delivery is not claimed. Live ServiceNow remains untested.

## Reproducible mock acknowledgement-loss demo

```sh
python scripts/smoke.py --ticket-reconciliation
```

The isolated lab saves a mock ticket in its ledger, loses its successful create response, then
recovers the demo service while ticket delivery stays in review. It demonstrates blocked repeat
creation, a non-mutating lookup preview, role and expected-ID gates, attachment of the existing
ticket, and delivery of the waiting note. Create attempts remain one. Reports include the real local
HTTP checks, lookup/attachment snapshots, jobs, incident, audit, and workflow check.

The mock record ledger can persist independently of the delivery queue across controller adapter
restarts. Normal applications put it alongside the controller database; the smoke harness forces
a separate temporary ledger so it does not alter the normal lab's records. Optional
`SERVICENOW_MOCK_RECORDS_PATH` configures its location. No credentials are stored in the ledger.
`SERVICENOW_MOCK_LOST_CREATE_ACKS` injects 0-5 such losses; ordinary smoke runs force zero.

Tests cover single/missing/duplicate matches, incomplete metadata, wrong identity/correlation,
stale previews, role and acknowledgement gates, lookup failures, query injection, concurrent
attachment, atomic note activation, and mock ledger reopen. The REST contract uses an isolated
HTTP transport; it does not establish live instance permissions or behavior.

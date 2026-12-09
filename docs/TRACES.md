# Incident trace contract and workflow checks

`GET /api/incidents/{id}/trace` exports a self-contained JSON envelope:

```json
{
  "schema": "nexus.trace.v1",
  "version": "0.4.0",
  "incident": {"id": "...", "status": "..."},
  "events": [{"seq": 1, "at": "UTC ISO timestamp", "incident_id": "...",
              "actor": "monitor", "event": "incident_detected", "detail": {}}]
}
```

This example abbreviates incident and event details; an actual export includes all typed evidence,
plans, and recovery samples. The endpoint requires an operator or approver credential. Both can
read the trace; neither read operation approves or executes anything.

## Retained events

| Event | Evidence retained |
| --- | --- |
| `incident_detected` / `plan_replaced` | Matching decision, full plan snapshot or no plan, diagnostic observations |
| `plan_approved` | Plan snapshot, plan ID, approver identity, approval time |
| `remediation_started` | Exact plan and approval, execution identity, recorded approval TTL and verification sample policy |
| `recovery_verified` | Recovery kind, required sample count, all verification observations |
| `policy_denied` / `dry_run` | Reason or preview identity; no target mutation |
| `remediation_failed` / `verification_failed` / `execution_interrupted` | Failed or ambiguous outcome; no successful resolution claim |
| `ticket_queued` / `ticket_delivery_started` | Durable job intent and claimed delivery attempt |
| `ticket_sync_failed` / `ticket_retry_authorized` | Review requirement and explicit retry acknowledgement |
| `ticket_reconciliation_preview` / `ticket_reconciled` | Candidate reference and operator-confirmed attachment without another create |

Sequence numbers are global database event positions. A trace's values may have gaps but must
increase. Diagnostic plans remain bound to action, target, fault ID, and order/inventory boot IDs.
Approvals are consumed before the action; a failed attempt needs a new approval. Recovery samples
must be healthy and have stable identities. Approved recovery must match the plan's instances.

## Checker

`GET /api/incidents/{id}/verification` checks the recorded trace. The same checker runs offline:

```sh
python scripts/verify_trace.py path/to/exported-trace.json
# Current demo reports include incident + audit and are also accepted:
python scripts/verify_trace.py reports/demo-<incident-id>.json
```

Exit status is zero for a consistent trace and one for violations or malformed input. The result
contains `valid`, `incident_status`, event/execution/recovery counts, and violations with sequence
positions. It checks:

1. A detection event and increasing sequence numbers for the same incident.
2. A prior matching approval for every recorded execution, with separate approver/operator roles.
3. Approval lifetime, matching action/plan, no reuse, and revocation on plan replacement.
4. Execution evidence before an `approved_remediation` recovery.
5. Required healthy recovery samples, stable instance IDs, and agreement with the execution policy.
6. Agreement between a resolved incident document and its final recovery event.

`valid: true` means these consistency checks pass. An incident still awaiting approval can have
a valid trace with zero executions and zero recoveries. It does not mean that incident is resolved.
External recovery requires healthy evidence but no prior approved execution.

## Compatibility and limits

The original v0.1 incident documents remain readable. They lack dependency and recorded policy
evidence required by the current checker, so it does not certify those legacy traces. Regenerate a
current demo for the full contract. Retained v0.1 evidence remains explicitly labeled as historical.
Version 0.2 service-workflow traces remain checkable; version 0.3 adds ticket-delivery events without
changing the `nexus.trace.v1` envelope. Service-workflow validity does not certify external ticket
delivery or provenance. Inspect the separate durable job statuses for delivery outcomes.
Version 0.4 adds reconciliation events using the same envelope. A reconciliation reference is
evidence of a visible correlation match; it is not global uniqueness or provenance proof.

The checker is a NEXUS component, not a GENESIS integration or a formal verification engine.
No existing GENESIS code or interface was supplied. A future adapter can map this envelope to
GENESIS once that contract is available. The current checker trusts the supplied evidence and has
no cryptographic authenticity or external tamper anchor; it checks consistency, not provenance.

# Validation record — v0.3

Performed December 9, 2026 (America/New_York). Evidence timestamps use UTC. These are measured local
results from controlled synthetic scenarios, not production reliability or performance claims.

## Automated tests and quality checks

- Python 3.13.11, macOS arm64, isolated environment with pinned dependencies.
- Final `python -m pytest -q`: **118 passed, 0 failed, 0 skipped**, in **3.09 seconds** overall.
- `python -m ruff check .`: passed; Python sources were formatted.
- `python -m compileall -q nexus demo_service scripts tests`: passed.
- `python -m pip check`: no broken requirements.

The [retained test summary](evidence/v0.3-tests.json) contains counts and the JUnit suite duration,
which differs slightly from the console's overall duration. One upstream Starlette TestClient
warning remains about the future `httpx2` transition; it does not affect the passing results.

Coverage includes both fault families, overlapping/unknown failures, stale plans and instances,
roles/approval expiry, dry-run, concurrency and duplicate actions, health verification, persistence,
pagination and metrics, trace consistency, ServiceNow request contracts, and durable delivery states.
The queue tests also check atomic rollback, reopen/background draining, interrupted/cancelled calls,
no automatic replay, reviewed retry, note ordering, adapter/legacy-origin protection, and preservation
of verified incident state when later delivery fails.

## Real local HTTP demonstrations

`python scripts/smoke.py --benchmark-trials 3` started its own three-service lab on temporary loopback
ports with temporary credentials/database, ran both normal scenarios, then measured six extra trials.
`python scripts/smoke.py --ticket-failure` independently ran the delivery-outage scenario. Both runners
passed and stopped their owned processes. The ordinary `.env` and database were left unchanged.

The retained records are:

- [Memory-pressure incident](evidence/v0.3-memory.json).
- [Inventory dependency incident](evidence/v0.3-dependency.json).
- [Normal smoke metadata](evidence/v0.3-smoke.json).
- [Mock ticket-outage evidence](evidence/v0.3-ticket-failure.json).
- [Ticket-outage smoke metadata](evidence/v0.3-ticket-failure-smoke.json).

The normal runs verified automatic detection, denied unapproved execution, unchanged dry-run,
approved recovery, three healthy samples from the planned instances, denied duplicate execution,
passing recorded workflow checks, and delivered create/note jobs. Both used mock ITSM and made no
ServiceNow network calls.

## Ticket-outage and reviewed retry

The mock adapter deliberately failed its first create. The HTTP demo observed a job requiring review
with one claimed attempt, then proved a flush did not replay it. The service recovered with its ticket
still undelivered; the note remained `waiting_for_create`. Missing acknowledgement and a wrong role
were rejected. An acknowledged operator retry delivered the create, then a single note; a further
retry of the delivered job was rejected. The incident stayed resolved and its workflow checks passed.

The retained report includes the actual initial/waiting/final job snapshots, audit events, checks,
and incident evidence. This is a simulated mock delivery failure, not an observed live ServiceNow
outage. Restart/cancellation cases are covered by isolated tests, rather than claimed as live
ServiceNow restart experiments.

## Repeated local benchmark

The [full benchmark report](evidence/v0.3-benchmark.json) retains six raw trials and their audit,
verification samples, durable job states, and distributions.

| Scenario | Trials resolved | Correct runbook selections | Median observed detection | Median execution + verification |
| --- | --- | --- | --- | --- |
| Synthetic memory pressure | 3/3 | 3/3 | 3.3508 s | 0.6692 s |
| Injected inventory outage | 3/3 | 3/3 | 3.3449 s | 0.6613 s |

The healthy baseline lasted **6.0328 seconds**, included **23 healthy probe rounds**, and produced
**0 new incidents**. All retained per-trial checks passed. Approval request time is recorded
separately; approval was scripted with separate credentials and contains no human decision delay.

The report includes count, min/median/mean/max and nearest-rank p95. With three trials per scenario,
p95 equals the largest sample. This small local set does not establish general diagnostic accuracy,
a production false-positive rate, MTTR improvement, availability under load, or an SLA. Total recovery
includes the scripted policy checks and dry-run requests documented in the report.

## Workflow and delivery evidence

The HTTP demos checked their recorded service workflows through the verification API. Current demo
reports can also be checked offline:

```sh
python scripts/verify_trace.py docs/evidence/v0.3-ticket-failure.json
```

`valid` describes recorded service-workflow consistency, not proof of external delivery. Job statuses
are checked separately. The checker is not a formal proof, a cryptographic provenance system, or a
live GENESIS integration. See [trace contract](TRACES.md) and [delivery contract](TICKET_DELIVERY.md).

## Configuration and packaging

Compose and CI YAML, local documentation links, generated-credential exclusion, Git whitespace,
and the source archive were checked during packaging. Runtime reports, SQLite data, caches, `.env`,
and virtual environments are excluded from Git/source packaging. Retained synthetic evidence is
included intentionally. The CI workflow now runs both normal and ticket-outage smoke checks and
uploads their reports, but remote CI has not been executed.

## Checks not executed

- Docker build/Compose runtime: the Docker executable target is unavailable here. Parsed YAML is
  not container runtime verification.
- Live ServiceNow: no real instance or credential was used. Authentication, instance ACLs, mandatory
  fields, business rules, and real records remain untested. No ITOM/CMDB or exactly-once claim is made.
- Python 3.11 and remote GitHub Actions: configured, not executed locally/remotely in this session.
- Production/cloud workloads, real memory exhaustion, Kubernetes operations, distributed workers,
  and load/scale testing: outside this validated local scope.

## Earlier checkpoints

The [v0.2 validation record](VALIDATION_V0_2.md) and [v0.1 record](VALIDATION_V0_1.md) retain their
original results. Earlier documents remain readable; v0.1 traces lack the dependency/policy evidence
needed for current full service-workflow checks. Historical missing delivery jobs are not replayed.

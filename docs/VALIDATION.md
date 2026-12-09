# Validation record — v0.4

Performed December 9, 2026 (America/New_York). Evidence timestamps use UTC. All operational results
below describe controlled local scenarios and mock ITSM; live ServiceNow is untested.

## Automated tests

- Python 3.13.11, macOS arm64, pinned dependencies in an isolated environment.
- **142 passed, 0 failures, 0 errors, 0 skipped**. The console test run took 3.91 seconds.
- Ruff code checks and formatting passed; Python sources compiled; `pip check` reported no broken requirements.
- One upstream Starlette TestClient deprecation warning remains about the future `httpx2` transition.

The [test summary](evidence/v0.4-tests.json) retains counts and JUnit duration. Existing service,
policy, verification, persistence, delivery, trace, and metrics cases still pass. New cases cover
single/missing/duplicate matches, inconsistent counts/pagination, wrong mode/correlation/origin,
lookup errors, role and expected-ID gates, stale previews, concurrent attach, atomic note activation,
mock ledger reopen, bounded REST reads, and encoded-query injection prevention.

## Live local HTTP runs

Three isolated runners passed and stopped their owned processes:

- Normal memory-pressure and inventory-outage demonstrations, then six benchmark trials:
  [smoke metadata](evidence/v0.4-smoke.json), [memory evidence](evidence/v0.4-memory.json),
  [dependency evidence](evidence/v0.4-dependency.json).
- A deliberately failed mock create followed by reviewed retry:
  [evidence](evidence/v0.4-ticket-failure.json), [smoke metadata](evidence/v0.4-ticket-failure-smoke.json).
- A saved mock record whose create acknowledgement was deliberately lost, followed by preview and
  existing-ticket attachment: [reconciliation evidence](evidence/v0.4-reconciliation.json),
  [smoke metadata](evidence/v0.4-reconciliation-smoke.json).

Each lab used separate temporary credentials, ports, controller database, and mock-record ledger.
The normal environment/database was left unchanged. The running controller confirmed mock mode
before injection; no ServiceNow network calls occurred.

## Lost-acknowledgement reconciliation

The mock saved one ticket and lost its response. Local service recovery passed while ticket delivery
remained in review and its note waited for a reference. A repeat create was blocked by the existing
visible correlation match. Preview left the job unchanged; wrong-role and wrong-ID attachment were
rejected. The operator attached the fresh expected match and the waiting note was delivered.

The retained final job counts are **one create attempt and one note attempt**. No second create
was dispatched. The report retains the preview/attachment responses, initial/waiting/final jobs,
incident, audit, and successful service-workflow check. This is a controlled mock acknowledgement
loss, not a live ServiceNow outage or an exactly-once guarantee.

## Repeated local benchmark

The [benchmark report](evidence/v0.4-benchmark.json) includes six raw trials and their service and
job evidence, sample counts, timing distributions, and checks.

| Scenario | Resolved / trials | Correct runbook | Median observed detection | Median execution + verification |
| --- | --- | --- | --- | --- |
| Synthetic memory pressure | 3/3 | 3/3 | 3.1517 s | 0.6949 s |
| Injected inventory outage | 3/3 | 3/3 | 3.3790 s | 0.6926 s |

A **6.0662-second** healthy baseline contained **23 probe rounds** and produced **0 new incidents**.
All trial checks passed. Approval time is measured separately and uses scripted role credentials,
with no human decision delay. Three trials per scenario are a small local sample; nearest-rank p95
is the largest observed sample. These results do not establish general diagnostic accuracy, a
production false-positive rate, MTTR improvement, performance under load, or an availability SLA.

## Workflow, configuration, and packaging

The live demos checked recorded service workflows through the API. Reports can also be checked
with `python scripts/verify_trace.py docs/evidence/v0.4-reconciliation.json`. Workflow consistency
is separate from external delivery/provenance; see [trace contract](TRACES.md).

Compose/CI YAML, local documentation links, credential exclusion, source formatting, Git whitespace,
and archive integrity are checked during packaging. Runtime databases, environment secrets, caches,
and report directories are excluded; the selected synthetic evidence is intentionally retained.
The CI workflow now includes the acknowledgement-loss demo but has not been executed remotely.

## Validation limits

- Docker/Compose runtime was not run; the executable was unavailable at the latest local check.
- Live ServiceNow was not used. REST lookup is verified through an isolated mock HTTP transport;
  actual instance ACLs, field permissions, business rules, pagination, and consistency remain untested.
- A single visible correlation match is not global uniqueness/provenance proof. Read visibility,
  external edits, and eventual consistency can hide or change records. See [reconciliation limits](RECONCILIATION.md).
- Python 3.11 and remote GitHub Actions are configured, not executed here.
- Production/cloud infrastructure, distributed workers, formal GENESIS integration, real memory
  exhaustion, and scale/load testing remain outside this local MVP's validated scope.

## Earlier checkpoints

Historical records remain available for [v0.3](VALIDATION_V0_3.md), [v0.2](VALIDATION_V0_2.md), and
[v0.1](VALIDATION_V0_1.md). Old documents remain readable; missing historical delivery intents are
not silently replayed and unknown legacy REST origins are not guessed.

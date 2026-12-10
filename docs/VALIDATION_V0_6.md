# Validation record — v0.6

Performed December 9, 2026 (America/New_York). Operational checks used isolated local services and
mock ITSM. No production infrastructure, paid service, or live ServiceNow instance was used.

## Automated checks

**173 tests passed**, with zero failures, errors, or skips, on Python 3.13.11/macOS arm64.
The latest full run reported 4.94 seconds; the [JUnit-derived summary](evidence/v0.6-tests.json)
retains counts and duration. The upstream Starlette TestClient deprecation warning remains.

Eighteen new cases cover historical/versioned upgrades, preserved incidents/audit/delivery attempts,
transaction rollback, future and incompatible schema refusal, audit-index use, independent memory
stores, competing application/process starts, path aliases, forced process death, restart history,
and cleanup after schema or engine initialization failure. Existing recovery, role, verification,
console, delivery, reconciliation, metrics, and trace cases continue to pass.

## Controlled process crash over real HTTP

The [restart report](evidence/v0.6-restart.json) retains raw before/after incidents, events, jobs,
health metadata, service telemetry, and workflow checks from `python scripts/restart_smoke.py`.
Observed outcomes:

- A competing controller failed startup before changing the approved live incident.
- The runner's controller was forcibly exited after the action restored orders but before any
  verified resolution. Its HTTP execution response was interrupted.
- Restarting on the same database marked the execution failed/interrupted and left approval consumed.
  An explicit execution retry was blocked; no automatic action replay occurred.
- Three new healthy observations later resolved the incident as **external recovery**. The demo
  counter showed **one restore**. Audit retained one execution start and one interruption.
- Create and recovery-note jobs were delivered with **one attempt each**, and the recorded workflow
  passed consistency checks. Both startup health responses reported schema 2 and exclusive ownership.
- All runner-owned services were stopped. The ordinary lab database and `.env` were unchanged.

This is one deliberately controlled local process crash. The fixture stretches verification to two
seconds per sample and disables automatic sampling on restart so intermediate state can be inspected.
It does not establish distributed failover, exactly-once effects, arbitrary crash-window coverage,
production recovery times, or general infrastructure safety.

## Normal local HTTP regression

Both normal recovery scenarios also passed through the isolated smoke runner. Retained evidence:
[memory](evidence/v0.6-memory.json), [inventory](evidence/v0.6-dependency.json), and
[run metadata](evidence/v0.6-smoke.json). Each blocked unapproved and duplicate execution, left faults
active on dry-run, selected the matching runbook, and produced three verified recovery samples.

| Scenario | Observed detection | Execution and verification | Verified samples |
| --- | --- | --- | --- |
| Synthetic memory pressure | 2.8985 s | 0.6526 s | 3 |
| Injected inventory outage | 3.1184 s | 0.6961 s | 3 |

These are individual local runs, not an SLA, a diagnostic accuracy estimate, or an MTTR improvement.
Scripted approval latency does not measure human decision time.

## Boundaries and previous checkpoints

The controller guard uses kernel file locking on a local Linux/macOS filesystem. It does not protect
against external SQLite clients, guard-file replacement, hard-linked aliases, network filesystems,
or multiple hosts. Schema checks do not repair arbitrary corruption or establish provenance.
Back up both stopped-lab databases before upgrading; see [storage instructions](STORAGE.md).

Docker/Compose, live ServiceNow, Python 3.11, and remote GitHub Actions remain unexecuted here. The CI
workflow includes the restart runner but has not been run remotely. Console browser checks were
performed for v0.5; this increment uses API/static-route regression tests and does not claim a new
cross-browser run. Enterprise identity, distributed leases, load tests, and formal GENESIS integration
remain future work.

Historical validation: [v0.5](VALIDATION_V0_5.md), [v0.4](VALIDATION_V0_4.md),
[v0.3](VALIDATION_V0_3.md), [v0.2](VALIDATION_V0_2.md), [v0.1](VALIDATION_V0_1.md).

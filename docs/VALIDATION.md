# Validation record — v0.2

Performed December 8, 2026 (America/New_York). Evidence timestamps use UTC. These are observed
local results, not production availability or performance claims.

## Automated tests and quality checks

- Python 3.13.11, macOS arm64, isolated environment with the pinned dependencies.
- `python -m pytest -q`: **99 passed, 0 failed, 0 skipped**; the final console run took **2.29 seconds**.
- `python -m ruff check .`: passed.
- `python -m ruff format --check .`: 37 files already formatted.
- `python -m compileall -q nexus demo_service scripts tests`: passed.
- `python -m pip check`: no broken requirements.

The retained [test summary](evidence/v0.2-tests.json) includes counts and the JUnit suite duration
(2.282 seconds; the console's overall duration is slightly different). One upstream Starlette
TestClient deprecation warning remains about using `httpx` rather than `httpx2`; the tests pass.
The original workspace environment stalled while importing installed packages, before running tests.
A disposable temporary environment rebuilt from the same pinned requirements completed the checks.

The suite exercises both real FastAPI handler flows, unknown and overlapping failures, stale faults,
instance changes, roles and approval expiry, dry-run, wrong actions, duplicate/concurrent execution,
failed verification, interrupted execution, persistence, pagination bounds, aggregate metrics,
measurement calculations, mocked ServiceNow HTTP contracts, and trace consistency/violation checks.

## Real local HTTP smoke checks

`python scripts/smoke.py` starts inventory, orders, and the controller on available loopback ports
with temporary credentials and a separate temporary database. Both scenarios run against real HTTP;
the background detector opens incidents without manually triggered scans. The runner stops its
owned processes and leaves the normal `.env` and database unchanged.

Both the benchmark smoke run and the final post-pagination smoke run passed. The final smoke
metadata is retained in [v0.2-final-smoke.json](evidence/v0.2-final-smoke.json). It used mock ITSM.

The retained representative evidence is:

- [Memory-pressure incident](evidence/v0.2-memory.json): approved recovery, three healthy samples,
  matching plan/approval/policy snapshots, and passing workflow checks.
- [Inventory-outage incident](evidence/v0.2-dependency.json): the distinct inventory runbook, direct
  dependency evidence, recovered order and stock probes, and passing workflow checks.
- [Benchmark-run smoke metadata](evidence/v0.2-smoke.json).

Each demonstration checked that execution without approval was blocked, dry-run preserved the
outage, the correct runbook was selected, recovery passed three samples, and duplicate execution
was blocked. The final smoke also exercised the paginated reads and aggregate metrics at startup.

## Repeated local benchmark

`python scripts/smoke.py --benchmark-trials 3` ran both demonstration scenarios, a healthy baseline,
and three additional trials per scenario. The full [benchmark report](evidence/v0.2-benchmark.json)
retains the six raw trials, audit/verification samples, counts, and distributions.

| Scenario | Trials resolved | Correct runbook selections | Median observed detection | Median execution + verification |
| --- | --- | --- | --- | --- |
| Synthetic memory pressure | 3/3 | 3/3 | 3.3482 s | 0.6795 s |
| Injected inventory outage | 3/3 | 3/3 | 3.1584 s | 0.6845 s |

The healthy baseline lasted **6.2379 seconds**, contained **24 healthy probe rounds**, and produced
**0 new incidents**. All retained per-trial policy and workflow checks passed. Approval request time
is measured separately; approval is scripted with separate role credentials and has no human delay.

The report also includes min/mean/max and nearest-rank p95 with explicit sample counts. With only
three trials per scenario, p95 is the maximum observed sample. These results do not establish
production diagnostic accuracy, a general false-positive rate, MTTR improvement, or an SLA. Total
recovery durations include scripted dry-run and policy-check requests as documented in the report.

## Offline workflow evidence

`python scripts/verify_trace.py docs/evidence/v0.2-dependency.json` passed with nine events, one
execution, one verified recovery, and zero violations. Tests intentionally remove/alter approvals,
actions, roles, policy, event order, and recovery evidence to check that violations are detected.
Service restarts during execution fail approved recovery; later stable recovery is attributed to
external recovery. See [trace contract](TRACES.md) for checks and limits.

This is recorded workflow consistency, not cryptographic provenance, formal verification, or a live
GENESIS integration. A consistent pending trace may have no execution or recovery.

## Configuration and packaging checks

Compose/CI YAML parsing, documentation links, source archive integrity, and exclusion of generated
credentials/runtime data were checked locally. Source packaging includes retained synthetic evidence
but excludes `.env`, databases, virtual environments, runtime reports, and caches. The history API
uses bounded pagination; complete per-incident traces remain available separately.

## Checks not executed

- Docker build/Compose runtime: the Docker executable target is missing on this machine. YAML
  inspection is not container runtime validation.
- Live ServiceNow: no instance or real credential was used. Only mock mode and isolated REST
  contracts were tested. No licensed ITOM/CMDB feature is claimed.
- Remote GitHub Actions: the workflow now runs unit/quality checks and the isolated smoke demo,
  then uploads evidence, but it has not run on a remote repository.
- Python 3.11: configured in CI, not tested locally. The observed runs used Python 3.13.11.
- Production/cloud workloads, real memory exhaustion, Kubernetes actions, and load/scale testing:
  outside this local MVP's validated scope.

## Historical first increment

The [v0.1 validation record](VALIDATION_V0_1.md) and [original incident evidence](evidence/local-http-run.json)
remain available. Old incident documents remain readable, but do not contain the dependency/policy
snapshots required for the current full trace checks.

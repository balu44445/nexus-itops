# Validation record — v0.7

Performed December 9, 2026 (America/New_York). No production infrastructure, paid service, or live
ServiceNow was used. Docker execution is **blocked**, and remote CI is **not run**.

## Automated checks

**210 tests passed**, zero failures, errors, or skips, on Python 3.13.11/macOS arm64. The latest full
run reported 6.45 seconds; the [JUnit-derived summary](evidence/v0.7-tests.json) retains the counts
and measured duration. Ruff checks/formatting, JavaScript syntax, and dependency consistency passed.
The upstream Starlette TestClient deprecation warning remains.

Thirty-seven new cases cover local Docker target selection, remote/ambiguous endpoint refusal,
loopback binding validation, inherited-setting removal, source-only build contexts, isolated env-file
handling, missing prerequisites, readiness versus runtime reporting, normal API/history contracts,
partial startup, build failure, interruption, cleanup failure, recovery instructions, log redaction,
and bounded command termination. Existing recovery, policy, delivery, storage, and trace cases pass.

Docker command transport is simulated in these tests. Actual in-process FastAPI records are used
for session, console, resolved-history, workflow, and delivery checks. These tests do not establish
image, published-port, network, volume, or container restart behavior.

## Observed container attempts

Both the actual [preflight-only invocation](evidence/v0.7-container-preflight.json) and the actual
[full container invocation](evidence/v0.7-container-blocked.json) reported:

- Overall: **blocked**; reason: **DockerCLIUnavailable**.
- Runtime: **not_run**; cleanup: **not_needed**; process exit code: **2**.
- No container build, startup, container incident run, or container restart took place.

The configured CI container matrix covers normal recovery, ticket failure, and reconciliation after
the Python matrix succeeds. Each full command requires runtime checks and successful owned cleanup.
No Git remote is configured in this repository; no remote workflow was dispatched or inferred as
successful. See [container check contract and commands](CONTAINER_CHECKS.md).

## Live local Python HTTP regression

Both normal scenarios passed in an isolated three-process Python lab. Retained reports:
[memory](evidence/v0.7-memory.json), [inventory](evidence/v0.7-dependency.json), and
[run metadata](evidence/v0.7-smoke.json). Unapproved/duplicate execution was blocked, dry-run left
the service degraded, the matching runbook was selected, and each recovery verified three samples.
The runner stopped its owned processes and left the ordinary lab data unchanged.

| Scenario | Observed detection | Execution and verification | Verified samples |
| --- | --- | --- | --- |
| Synthetic memory pressure | 2.9025 s | 0.6705 s | 3 |
| Injected inventory outage | 3.1294 s | 0.6668 s | 3 |

These are individual local Python runs, not container results, an SLA, diagnostic accuracy, or an
MTTR improvement. Scripted approval does not measure human decision delay.

## Limits and previous checkpoints

Docker/Compose image builds, networking, published ports, container volume permissions, restart
persistence, Python 3.11, and remote GitHub Actions remain unexecuted. The new runner and CI source
make those checks repeatable when a suitable local engine/runner is available; they do not replace
the missing runtime evidence. The optional wheel build was not rerun; source-tree execution is used.

The interactive browser flow was checked in v0.5. This increment adds HTTP/static-asset contract
checks and does not claim new browser automation. Live ServiceNow, enterprise identity, distributed
leases, production workloads, load testing, and formal GENESIS integration remain future work.

Historical validation: [v0.6](VALIDATION_V0_6.md), [v0.5](VALIDATION_V0_5.md),
[v0.4](VALIDATION_V0_4.md), [v0.3](VALIDATION_V0_3.md), [v0.2](VALIDATION_V0_2.md),
[v0.1](VALIDATION_V0_1.md).

# Validation record — public MVP

The public repository is [balu44445/nexus-itops](https://github.com/balu44445/nexus-itops).
The earlier [v0.8 local checkpoint](VALIDATION_V0_8.md) retains the original browser results,
recordings, and the unavailable local Docker preflight. Publication checks are recorded below.
All operational checks use disposable local services and mock ITSM. Live ServiceNow and production
infrastructure were not used.

## Local publication checks

On December 17, 2026, **217 tests passed** on Python 3.13.11 / macOS arm64, with zero failures,
errors, or skips. The console reported 44.91 seconds. The [JUnit-derived summary](evidence/publication-tests.json)
retains the measured duration and tested source commit. Ruff lint and formatting passed.
The upstream Starlette TestClient/httpx deprecation warning remains.

After the Docker restart fix, all **46 container-harness tests passed** locally (5.46 seconds).
The success case exercises a changed controller port, and negative cases reject unsafe or duplicate
bindings after restart. Ruff lint and formatting passed again.

New cases cover current Compose version strings and refusal of legacy/invalid versions or missing
required capabilities. Existing tests cover incident evidence, approval/execution gates, health
verification, durable delivery, reconciliation, migrations, controller ownership, and harness cleanup.

## Public CI

On December 17, 2026, [run 50085963135](https://github.com/balu44445/nexus-itops/actions/runs/50085963135)
completed successfully on source commit `f02ddef47f4c9870e6109c67ef3f68b2d0574eb2`.
All six jobs passed on standard GitHub-hosted Ubuntu 24.04 runners. The
[API/log-derived CI summary](evidence/publication-ci.json) retains job links, timestamps, exact
runtime versions, observed check summaries, and artifact-upload status.

| Check | Observed result |
| --- | --- |
| Python 3.11.18 | 219 tests passed, zero failures/errors/skips; lint, formatting, all three smoke modes, and restart demo passed |
| Python 3.13.18 | Same 219 tests and all smoke/restart checks passed |
| Chromium 145.0.7632.6 / Playwright 1.58.0 | All 9 browser cases passed, zero failures/errors/skips; console reported 89.05 seconds |
| Docker normal | Both fault scenarios, console/API contracts, persisted history after restart, and cleanup passed |
| Docker ticket failure | Reviewed retry, recovery, persisted history after restart, and cleanup passed |
| Docker reconciliation | Existing-ticket attachment, recovery, persisted history after restart, and cleanup passed |

Docker Engine was **28.0.4**, Compose **2.38.2**, and the host-side clients used Python 3.13.18.
Each container job built images, started three real services, verified exact loopback bindings,
ran the demonstration clients, compared traces/jobs after controller restart, and removed its owned
containers, network, and volume. Docker assigned a different controller host port after restart
in **all three jobs**; the checker rediscovered and revalidated that binding before reconnecting.
This does not claim a particular Python patch version inside the floating `python:3.13-slim` image.

The Python jobs independently ran normal recovery, failed-ticket retry, acknowledgement-loss
reconciliation, and forced process-restart smoke demos. The browser suite drove real UI controls at
desktop/narrow widths, checked trace downloads and workflow consistency, and checked cancellation,
access clearing, and browser storage. Native Chromium sandboxing was requested; a binary-specific
AppArmor namespace profile on the disposable runner enabled launch, and its removal step passed.

Earlier runs exposed unsupported Ubuntu/Playwright pairing, an overly narrow Compose version gate,
internal-network port publication, Chromium namespace permission, and ephemeral-port reassignment.
Those failures were corrected and the complete matrix rerun successfully. The project bridge permits
outbound traffic; it is not an egress firewall. Compose remains mock-only for ITSM.

Artifact uploads were **skipped in all six jobs**. Runtime files are not claimed as uploaded or retained
on GitHub; this summary derives from public job logs/API metadata. The selected local UI videos,
screenshots, and event traces remain in the earlier checkpoint. Report uploads are opt-in via
`NEXUS_UPLOAD_ARTIFACTS=true` with one-day retention. No paid service or production infrastructure was used.
Documentation-only commits may follow the tested source commit to publish this evidence.

## Scope

The current laptop still lacks an executable Docker CLI. The actual Docker execution above occurred on disposable Ubuntu CI, not this laptop. Local Chromium
evidence is retained at the earlier checkpoint; the successful browser CI run is a separate execution. Narrow viewport checks do not establish physical-phone or cross-browser
support. All demonstrations use two controlled fault families and mock tickets.

Live ServiceNow, enterprise identity, distributed execution, production load, real host memory
exhaustion, and formal GENESIS integration remain outside validated scope. Neither scripted timings
nor test durations establish production MTTR, diagnostic accuracy, or an SLA.

## Earlier checkpoints

Historical validation: [v0.8](VALIDATION_V0_8.md), [v0.7](VALIDATION_V0_7.md),
[v0.6](VALIDATION_V0_6.md), [v0.5](VALIDATION_V0_5.md), [v0.4](VALIDATION_V0_4.md),
[v0.3](VALIDATION_V0_3.md), [v0.2](VALIDATION_V0_2.md), [v0.1](VALIDATION_V0_1.md).

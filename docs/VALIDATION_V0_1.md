# Validation record

Performed December 8, 2026 (America/New_York) during implementation. Evidence timestamps use UTC.
These are observed local results, not production performance claims.

## Automated tests

- Environment: macOS arm64, Python 3.13.11, isolated virtual environment.
- `python -m pytest -q`: **33 passed**; final run completed in **0.55 seconds**.
- `python -m ruff check .`: **passed**.
- `python -m ruff format --check .`: **23 files already formatted**.
- `python -m compileall -q nexus demo_service scripts tests`: **passed**.
- `python -m pip check`: **no broken requirements**.

The pinned Starlette test client emits one upstream deprecation warning about using `httpx` instead
of `httpx2`. It does not affect the observed passing tests. Runtime requests use `httpx` directly.

The suite covers the real demo and controller handlers through ASGI transport, durable storage,
unknown failures, transient failures, repeated-incident correlation, approval and role gates,
allowlisted actions, dry-run behavior, expiry, stale plans, boot changes, external recovery,
failed actions, failed verification, duplicate/concurrent execution, interrupted execution recovery,
credential exclusion from read APIs, and a mocked ServiceNow HTTP contract.

## Real local HTTP demonstration

Both services were started on loopback using `python scripts/local.py`; the final source was exercised
using `python scripts/demo.py`. The detector ran automatically; the script did not manually trigger
scans. The final-source run produced:

| Observation | Measured result |
| --- | --- |
| Injection to client-observed incident | 2.9136 seconds |
| Execution request to verified response | 0.6609 seconds |
| Healthy verification samples | 3 |
| Execution without approval | HTTP 409; no recovery performed |
| Dry-run | No recovery performed; orders remained HTTP 503 |
| Approved recovery | Incident resolved; orders returned HTTP 200 |
| Duplicate execution | HTTP 409; no repeated recovery |
| ITSM mode | Mock; no ServiceNow calls |

The raw retained evidence is [local-http-run.json](evidence/local-http-run.json). It includes the
original diagnostic observations, exact recovery plan, policy denials, distinct approval/execution
identities, consumed approval snapshot, and three recovery samples. The report was checked for
matching plan IDs and distinct approval/execution principals. Credentials are excluded.

An earlier development run also passed before the final audit snapshot enhancement (3.722 seconds
to observed detection and 0.651 seconds for execution/verification). These are individual trials with
different polling phases. Neither result establishes average latency, diagnostic accuracy, an MTTR
improvement, or an availability SLA. The two loopback services were stopped after validation.

## Configuration inspection

Compose and GitHub Actions YAML parsed successfully, and both expected Compose service definitions
were present. Python sources compiled. `.env`, runtime SQLite files, and generated report directories
were confirmed ignored by Git. Documentation links and the source archive were checked locally.

## Checks not executed

- Docker build and Compose runtime: unavailable here because the Docker executable target was missing.
  YAML parsing is not a substitute for building or running the containers.
- Live ServiceNow: no instance or real credential was used. Only mock mode and the isolated REST
  request contract were tested.
- GitHub Actions: the workflow is provided but was not run on a remote repository.
- Python 3.11: configured in CI, not exercised locally; the observed test run used Python 3.13.11.
- Production workloads, cloud/Kubernetes operations, actual memory exhaustion, and scale testing:
  outside the scope of this local synthetic MVP.

# Container verification

The container verification command and three-scenario GitHub Actions matrix have passed on real
Docker Engine in [public Ubuntu CI](https://github.com/balu44445/nexus-itops/actions/runs/50085963135). The local laptop still lacks Docker; its blocked preflight
is retained separately. See [the validation record](VALIDATION.md) for the tested commit and evidence.

## Run locally when Docker is available

Use the Python environment from the README. Docker Engine must expose a local Unix socket, run Linux
containers, and provide Compose v2 or newer with `up --wait-timeout` and `build --builder` support.

```sh
# Check prerequisites without building or starting a stack:
python scripts/compose_smoke.py --preflight-only

# Build, verify both recovery scenarios, check restart persistence, and clean up:
python scripts/compose_smoke.py

# Run these independently, each with a fresh isolated stack:
python scripts/compose_smoke.py --scenario ticket-failure
python scripts/compose_smoke.py --scenario reconciliation
```

Each command writes a report under `reports/nexus-check-<random-id>/`. No existing running lab or
generated `.env` is required. The script generates its own credentials and project name. It stages
only Dockerfile, requirements, Compose configuration, and runtime source/assets into a temporary
build context. The ordinary `.env`, databases, reports, tests, and other workspace files are excluded.

The runner resolves the selected Docker endpoint, rejects remote/TCP/SSH targets, and pins subsequent
commands to the local socket. It clears inherited Compose project/file/profile settings and remote
builder overrides, selects the default builder explicitly, and forces mock ITSM. Its separate
Compose project uses loopback-only dynamically allocated ports and a fresh project-scoped volume.
The project uses a regular bridge so Docker can publish host loopback ports. An internal-only
bridge did not produce port mappings in the first real Docker check. This bridge permits outbound
connections; no egress-firewall guarantee is claimed. Mock-only ITSM configuration prevents live
ServiceNow calls. Builds may download the public base image and pinned Python packages; no application is published.

## What a full pass requires

1. Valid configuration, a successful image build, and all three services reaching readiness.
2. Exactly one loopback port per service, with no duplicate or privileged bindings.
3. The expected release, schema version, local controller guard, and mock mode on the running API.
   Separate operator/approver sessions, denied unauthenticated access, and available console assets
   with their no-cache/content-security headers must also pass. This is an HTTP contract check,
   not a browser interaction test.
4. Both normal scenarios, or the selected ticket-delivery scenario, pass through the existing
   demonstration clients. Each starts from empty isolated incident history.
5. All expected incidents resolve, their workflows pass consistency checks, and their delivery jobs
   finish. Restarting the controller must preserve the exact per-incident traces and delivery records.
   The runner rediscovers/revalidates all host bindings after restart, since Docker can reassign
   ephemeral host ports, and opens a fresh controller client before comparing persisted history.
6. Owned containers, network, and disposable volume are removed successfully. Failed cleanup makes
   the overall result fail even if the recovery scenarios passed.

Build output, scenario output, and bounded service logs are retained. Generated credential values
are redacted before these logs are written. Incident evidence still contains local identifiers and
ticket references; review artifacts before sharing them. Build images/cache can remain for reuse;
the runner does not prune shared Docker storage or remove other projects.

## Report and exit-code contract

| Overall status | Meaning | Exit code |
| --- | --- | --- |
| `passed` | Full runtime checks and owned cleanup succeeded | 0 |
| `ready` | Preflight-only prerequisites succeeded; runtime is `not_run` | 0 |
| `blocked` | Docker/Compose/target prerequisites were unavailable or refused | 2 |
| `failed` | A build, startup, scenario, evidence, restart, or cleanup check failed/interrupted | 1 |

`runtime` and `cleanup` are reported separately. A preflight-only `ready` result is not a container
validation pass. CI runs the full command, so a blocked prerequisite exits nonzero. Transport and
process errors retain their class or fixed failure category rather than private environment values.

Startup can create resources before failing; cleanup is attempted after every `up` attempt, including
an interrupt. Only the internally generated project is targeted. A hard process/host termination can
prevent cleanup. A credential-free `cleanup.json` and exact local-socket `cleanup_command` argument
list are retained if the runner reached the build stage. Inspect that report and retry its cleanup
command for that project. Never replace its project name with your normal lab's name. A failed build
before `up` does not start or remove application resources.

## CI configuration and current limits

The container job waits for the Python test matrix and runs `normal`, `ticket-failure`, and
`reconciliation` as separate isolated projects. Report uploads are opt-in via `NEXUS_UPLOAD_ARTIFACTS=true`, including on failure,
with one-day retention. They are disabled by default to avoid consuming billed artifact storage.
Local runners retain their full reports, and CI logs remain available. The public repository uses
standard GitHub-hosted Ubuntu 24.04 runners. All three Docker scenarios passed, including image builds,
readiness, loopback publication, runtime demos, persisted history after restart, and owned cleanup.

The current computer has no executable Docker CLI; the actual container command reported
`blocked / DockerCLIUnavailable`, with runtime `not_run`. Unit tests use a simulated Docker command
transport and real in-process FastAPI records to check orchestration, report gating, and cleanup.
Those unit tests do not establish actual Docker behavior. The separate public CI run above provides
real image, port publication, volume persistence, and container restart checks. It does not prove
production security or outbound network isolation.

Automated browser regression has a separate job and [validation record](VALIDATION.md). Production
infrastructure, live ServiceNow, and distributed execution remain outside the validated scope.

The runner follows Docker's documented [context endpoint behavior](https://docs.docker.com/engine/manage-resources/contexts/),
[builder selection](https://docs.docker.com/reference/cli/docker/compose/build/),
[readiness options](https://docs.docker.com/reference/cli/docker/compose/up/), and
[published-port discovery](https://docs.docker.com/compose/how-tos/networking/#inspect-port-mappings).

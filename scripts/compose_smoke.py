"""Verify an isolated local Compose lab; unavailable prerequisites are blocked, never passed."""

import argparse
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

try:
    from common import ROOT
except ModuleNotFoundError:
    from scripts.common import ROOT

from nexus import __version__
from nexus.migrations import CURRENT_VERSION

SCENARIOS = ("normal", "ticket-failure", "reconciliation")


class CheckError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise CheckError(message)


def execute(command, env, timeout=20):
    """Bound client processes and their owned children, including on interruption."""
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        output, _ = process.communicate(timeout=timeout)
        return process.returncode, output
    except BaseException:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=3)
        raise


def local_endpoint(value):
    parsed = urlsplit(value)
    require(
        parsed.scheme == "unix"
        and not parsed.netloc
        and parsed.path.startswith("/")
        and not parsed.query
        and not parsed.fragment,
        "RemoteDockerEndpointRefused",
    )
    return value


def preflight(env):
    docker = shutil.which("docker", path=env.get("PATH"))
    if not docker:
        return {"status": "blocked", "reason": "DockerCLIUnavailable"}, None
    try:
        context = env.get("DOCKER_CONTEXT")
        if env.get("DOCKER_HOST") and not context:
            endpoint = local_endpoint(env["DOCKER_HOST"])
        else:
            code, output = execute(
                [docker, "context", "inspect", *([context] if context else [])], env
            )
            require(code == 0, "DockerContextUnavailable")
            contexts = json.loads(output)
            require(isinstance(contexts, list) and len(contexts) == 1, "InvalidDockerContext")
            endpoint = local_endpoint(contexts[0]["Endpoints"]["docker"]["Host"])
        # Pin all later commands to this local socket. Do not inherit remote builder or
        # Compose project/file/profile settings from the user's shell.
        child_env = clean_environment(env)
        prefix = [docker, "--host", endpoint]
        code, output = execute([*prefix, "info", "--format", "{{.OSType}}"], child_env)
        require(code == 0, "DockerDaemonUnavailable")
        require(output.strip() == "linux", "LinuxContainersRequired")
        code, output = execute([*prefix, "compose", "version", "--short"], child_env)
        match = re.fullmatch(r"v?(\d+)\.\d+\.\d+(?:[-+][\w.-]+)?", output.strip())
        require(
            code == 0 and match is not None and int(match[1]) >= 2,
            "ModernComposeRequired",
        )
        version = output.strip()
        code, output = execute([*prefix, "compose", "up", "--help"], child_env)
        require(code == 0 and "--wait-timeout" in output, "ComposeWaitSupportRequired")
        code, output = execute([*prefix, "compose", "build", "--help"], child_env)
        require(code == 0 and "--builder" in output, "ComposeBuilderSelectionRequired")
        return {"status": "ready", "target": "local-unix", "compose_version": version}, prefix
    except CheckError as exc:
        return {"status": "blocked", "reason": str(exc)}, None
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        return {"status": "blocked", "reason": type(exc).__name__}, None


def clean_environment(env):
    values = {
        key: value
        for key, value in env.items()
        if not key.startswith(("COMPOSE_", "NEXUS_", "SERVICENOW_", "DEMO_", "INVENTORY_"))
        and key
        not in {
            "DOCKER_HOST",
            "DOCKER_CONTEXT",
            "DOCKER_TLS_VERIFY",
            "DOCKER_CERT_PATH",
            "BUILDX_BUILDER",
            "BUILDKIT_HOST",
            "DOCKER_BUILDKIT",
        }
    }
    values["COMPOSE_BAKE"] = "false"
    values["NEXUS_SKIP_ENV_FILE"] = "true"
    return values


def stage_context(destination):
    """Only source/runtime assets enter the build context; never copy the user's .env/data."""
    for name in ["Dockerfile", "requirements.txt", "compose.yaml", ".dockerignore"]:
        shutil.copyfile(ROOT / name, destination / name)
    for package in ["nexus", "demo_service"]:
        for source in (ROOT / package).rglob("*"):
            if (
                source.is_file()
                and "__pycache__" not in source.parts
                and source.suffix in {".py", ".html", ".css", ".js"}
            ):
                relative = source.relative_to(ROOT)
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)


def bound_port(output):
    match = re.fullmatch(r"127\.0\.0\.1:([0-9]+)\s*", output)
    require(match is not None, "UnexpectedPortBinding")
    port = int(match[1])
    require(1024 <= port <= 65535, "UnsafePublishedPort")
    return port


def inspect_console(client, operator, approver):
    health = client.get("/health")
    require(health.status_code == 200, "ControllerNotHealthy")
    metadata = health.json()
    require(
        metadata.get("version") == __version__
        and metadata.get("itsm_mode") == "mock"
        and metadata.get("database_schema") == CURRENT_VERSION
        and metadata.get("controller_guard") == "exclusive-local",
        "UnexpectedController",
    )
    for role, headers in [("operator", operator), ("approver", approver)]:
        response = client.get("/api/session", headers=headers)
        require(
            response.status_code == 200 and response.json().get("role") == role,
            "RoleContractFailed",
        )
    require(client.get("/api/session").status_code == 401, "AuthenticationContractFailed")
    for asset in ["/console", "/console/assets/console.js", "/console/assets/console.css"]:
        response = client.get(asset)
        require(
            response.status_code == 200 and response.headers.get("cache-control") == "no-store",
            "ConsoleAssetContractFailed",
        )
        require(
            "frame-ancestors 'none'" in response.headers.get("content-security-policy", ""),
            "ConsolePolicyContractFailed",
        )
    return metadata


def history_snapshot(client, operator, expected_count):
    response = client.get("/api/incidents?limit=500", headers=operator)
    require(response.status_code == 200, "HistoryUnavailable")
    incidents = response.json()
    require(
        len(incidents) == expected_count and all(i["status"] == "resolved" for i in incidents),
        "ScenarioOutcomesIncomplete",
    )
    snapshots = []
    for incident in incidents:
        path = "/api/incidents/" + incident["id"]
        workflow = client.get(path + "/verification", headers=operator)
        require(
            workflow.status_code == 200 and workflow.json().get("valid") is True,
            "WorkflowCheckFailed",
        )
        trace = client.get(path + "/trace", headers=operator)
        jobs = client.get(path + "/tickets", headers=operator)
        require(trace.status_code == jobs.status_code == 200, "EvidenceUnavailable")
        require(
            len(jobs.json()) == 2 and all(j["status"] == "delivered" for j in jobs.json()),
            "DeliveryIncomplete",
        )
        snapshots.append({"trace": trace.json(), "ticket_jobs": jobs.json()})
    return snapshots


def wait_for_health(client, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if client.get("/health").status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise CheckError("ControllerReadinessTimeout")


def run(scenario="normal", preflight_only=False, directory=None):
    require(scenario in SCENARIOS, "UnknownScenario")
    project = "nexus-check-" + uuid4().hex
    directory = directory or ROOT / "reports" / project
    directory.mkdir(parents=True, exist_ok=False)
    report = {
        "run_at": datetime.now(UTC).isoformat(),
        "version": __version__,
        "project": project,
        "scenario": scenario,
        "scope": "local Compose verification; mock ITSM",
        "preflight_only": preflight_only,
        "status": "blocked",
        "checks": [],
        "runtime": "not_run",
        "cleanup": "not_needed",
    }
    credentials = [secrets.token_urlsafe(32) for _ in range(3)]

    def log(name, output):
        for credential in credentials:
            output = output.replace(credential, "[REDACTED]")
        (directory / (name + ".log")).write_text(output)

    def checked(name, command, env, timeout=30):
        try:
            code, output = execute(command, env, timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            report["checks"].append(
                {"name": name, "status": "failed", "reason": type(exc).__name__}
            )
            raise CheckError(name + "Failed") from None
        log(name, output)
        if code != 0:
            # log() already redacts generated credentials; JSON quoting prevents workflow commands.
            for line in (directory / (name + ".log")).read_text().splitlines()[-30:]:
                print(json.dumps({"failed_step": name, "log": line[:1000]}), flush=True)
        report["checks"].append({"name": name, "status": "passed" if code == 0 else "failed"})
        require(code == 0, name + "Failed")
        return output

    compose = None
    env = clean_environment(os.environ)
    touched = False
    temporary = tempfile.TemporaryDirectory(prefix="nexus-compose-", dir="/tmp")
    try:
        readiness, prefix = preflight(dict(os.environ))
        report["preflight"] = readiness
        if readiness["status"] != "ready":
            return report
        if preflight_only:
            report["status"] = "ready"  # Readiness is never a runtime pass.
            return report
        stage = Path(temporary.name)
        stage_context(stage)
        empty_env = stage / "empty.env"
        empty_env.write_text("")
        env.update(
            {
                "NEXUS_OPERATOR_TOKEN": credentials[0],
                "NEXUS_APPROVER_TOKEN": credentials[1],
                "DEMO_ADMIN_TOKEN": credentials[2],
                "SERVICENOW_MODE": "mock",
                "SERVICENOW_MOCK_CREATE_FAILURES": "1" if scenario == "ticket-failure" else "0",
                "SERVICENOW_MOCK_LOST_CREATE_ACKS": "1" if scenario == "reconciliation" else "0",
                "NEXUS_PROFILE": "demo",
                "NEXUS_EXECUTION_ENABLED": "true",
                "NEXUS_DEMO_CONTROLS_ENABLED": "true",
                "NEXUS_POLL_SECONDS": "2",
                "NEXUS_REPORT_DIR": str(directory),
                "NEXUS_BIND_PORT": "0",
                "DEMO_BIND_PORT": "0",
                "INVENTORY_BIND_PORT": "0",
            }
        )
        compose = [
            *prefix,
            "compose",
            "--project-name",
            project,
            "--project-directory",
            str(stage),
            "--env-file",
            str(empty_env),
            "-f",
            str(stage / "compose.yaml"),
        ]
        # Keep a credential-free recovery configuration if automatic teardown fails.
        recovery = directory / "cleanup.json"
        recovery.write_text(
            json.dumps(
                {
                    "services": {
                        name: {"image": "nexus-cleanup-placeholder"}
                        for name in ["nexus", "demo", "inventory"]
                    },
                    "networks": {"lab": {}},
                    "volumes": {"nexus-data": {}},
                },
                indent=2,
            )
            + "\n"
        )
        report["cleanup_command"] = [
            *prefix,
            "compose",
            "--project-name",
            project,
            "--env-file",
            os.devnull,
            "--project-directory",
            str(directory),
            "-f",
            str(recovery),
            "down",
            "--volumes",
            "--remove-orphans",
            "--timeout",
            "10",
        ]
        # The fresh name is generated internally. Never accept a user-supplied project to remove.
        checked("configuration", [*compose, "config", "--quiet"], env)
        checked("image_build", [*compose, "build", "--builder", "default"], env, 600)
        touched = True  # Even partial up failures can have created owned containers/volumes.
        report["runtime"] = "in_progress"
        report["cleanup"] = "pending"
        checked(
            "startup",
            [*compose, "up", "--no-build", "--detach", "--wait", "--wait-timeout", "90"],
            env,
            120,
        )

        def discover_ports(phase=""):
            ports = {}
            for variable, service, internal in [
                ("NEXUS_PORT", "nexus", 8000),
                ("DEMO_PORT", "demo", 8001),
                ("INVENTORY_PORT", "inventory", 8002),
            ]:
                output = checked(
                    phase + "port_" + service, [*compose, "port", service, str(internal)], env
                )
                ports[variable] = str(bound_port(output))
            require(len(set(ports.values())) == 3, "DuplicatePortBinding")
            return ports

        ports = discover_ports()
        env.update(ports)
        with httpx.Client(
            base_url="http://127.0.0.1:" + ports["NEXUS_PORT"], trust_env=False, timeout=3
        ) as client:
            operator = {"X-Nexus-Token": credentials[0]}
            approver = {"X-Nexus-Token": credentials[1]}
            report["health"] = inspect_console(client, operator, approver)
            initial = client.get("/api/incidents", headers=operator)
            require(initial.status_code == 200 and initial.json() == [], "LabHistoryNotEmpty")
            report["checks"].append({"name": "console_api_contract", "status": "passed"})
            commands = (
                [
                    [sys.executable, "scripts/demo.py", "--scenario", item]
                    for item in ["memory-pressure", "dependency-outage"]
                ]
                if scenario == "normal"
                else [
                    [
                        sys.executable,
                        "scripts/outbox_demo.py",
                        *(["--reconcile"] if scenario == "reconciliation" else []),
                    ]
                ]
            )
            for index, command in enumerate(commands):
                checked("scenario_" + str(index + 1), command, env, 60)
            before = history_snapshot(client, operator, 2 if scenario == "normal" else 1)
            checked("controller_restart", [*compose, "restart", "nexus"], env, 60)
            # Docker can allocate a different ephemeral host port on container restart.
            restarted_ports = discover_ports("restarted_")
            report["controller_port_changed"] = ports["NEXUS_PORT"] != restarted_ports["NEXUS_PORT"]
            with httpx.Client(
                base_url="http://127.0.0.1:" + restarted_ports["NEXUS_PORT"],
                trust_env=False,
                timeout=3,
            ) as restarted:
                wait_for_health(restarted)
                inspect_console(restarted, operator, approver)
                after = history_snapshot(restarted, operator, len(before))
            require(before == after, "HistoryChangedAcrossRestart")
            report["history"] = after
            report["checks"].append({"name": "restart_persistence", "status": "passed"})
        report["runtime"] = "passed"
        report["status"] = "passed"
    except KeyboardInterrupt:
        report["status"] = "failed"
        report["reason"] = "Interrupted"
        if touched:
            report["runtime"] = "failed"
    except Exception as exc:
        report["status"] = "failed"
        report["reason"] = str(exc) if isinstance(exc, CheckError) else type(exc).__name__
        if touched:
            report["runtime"] = "failed"
    finally:
        if touched:
            try:
                code, output = execute([*compose, "logs", "--no-color", "--tail", "200"], env, 30)
                log("services", output)
                if report["status"] == "failed":
                    for line in (directory / "services.log").read_text().splitlines()[-40:]:
                        print(json.dumps({"service_log": line[:1000]}), flush=True)
                report["service_logs"] = "saved" if code == 0 else "unavailable"
            except BaseException as exc:
                report["service_logs"] = "unavailable"
                if isinstance(exc, KeyboardInterrupt):
                    report["status"] = "failed"
                    report["reason"] = "Interrupted"
            try:
                checked(
                    "cleanup",
                    [*compose, "down", "--volumes", "--remove-orphans", "--timeout", "10"],
                    env,
                    60,
                )
                report["cleanup"] = "passed"
            except BaseException:
                report["cleanup"] = "failed"
                report["status"] = "failed"
        temporary.cleanup()
        (directory / "container.json").write_text(json.dumps(report, indent=2) + "\n")
        print(
            json.dumps(
                {
                    key: report[key]
                    for key in [
                        "status",
                        "runtime",
                        "cleanup",
                        "preflight",
                        "reason",
                        "checks",
                        "controller_port_changed",
                    ]
                    if key in report
                }
            ),
            flush=True,
        )
        print(
            f"Compose verification: {report['status']}. Evidence: {directory / 'container.json'}",
            flush=True,
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, default="normal")
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args()

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    result = run(args.scenario, args.preflight_only)
    raise SystemExit(
        0 if result["status"] in {"passed", "ready"} else 2 if result["status"] == "blocked" else 1
    )


if __name__ == "__main__":
    main()

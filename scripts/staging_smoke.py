"""Verify staging defaults, durable pause, reviewed resume, and recovery over local HTTP."""

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
from common import ROOT

from nexus import __version__
from nexus.trace import check_trace


class StagingCheckError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise StagingCheckError(message)


def main():
    directory = ROOT / "reports" / ("staging-" + uuid4().hex)
    directory.mkdir()
    report = {
        "version": __version__,
        "run_at": datetime.now(UTC).isoformat(),
        "scope": "disposable local staging; mock ITSM; no ordinary .env",
        "status": "failed",
        "checks": [],
    }
    child = None
    env = {}

    def stop_child():
        nonlocal child
        if child is not None:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)
                    raise StagingCheckError("Owned launcher required forced cleanup") from None
            require(child.returncode == 0, "Owned launcher did not exit cleanly")
            child = None

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="nexus-staging-", dir="/tmp") as temporary,
            ExitStack() as resources,
        ):
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith(("NEXUS_", "SERVICENOW_", "DEMO_", "INVENTORY_"))
            }
            env.update(
                {
                    "NEXUS_SKIP_ENV_FILE": "true",
                    "NEXUS_PROFILE": "staging",
                    "NEXUS_OPERATOR_TOKEN": secrets.token_urlsafe(32),
                    "NEXUS_APPROVER_TOKEN": secrets.token_urlsafe(32),
                    "DEMO_ADMIN_TOKEN": secrets.token_urlsafe(32),
                    "NEXUS_DB_PATH": str(Path(temporary) / "controller.db"),
                    "SERVICENOW_MOCK_RECORDS_PATH": str(Path(temporary) / "tickets.db"),
                    "SERVICENOW_MODE": "mock",
                    "NEXUS_MONITOR_ENABLED": "true",
                    "NEXUS_POLL_SECONDS": "0.25",
                }
            )
            with ExitStack() as ports:
                for name in ["NEXUS_PORT", "DEMO_PORT", "INVENTORY_PORT"]:
                    sock = ports.enter_context(socket.socket())
                    sock.bind(("127.0.0.1", 0))
                    env[name] = str(sock.getsockname()[1])
            operator = {"X-Nexus-Token": env["NEXUS_OPERATOR_TOKEN"]}
            approver = {"X-Nexus-Token": env["NEXUS_APPROVER_TOKEN"]}
            api = resources.enter_context(
                httpx.Client(
                    base_url="http://127.0.0.1:" + env["NEXUS_PORT"], trust_env=False, timeout=3
                )
            )

            def start(label, overrides=None):
                nonlocal child
                log = resources.enter_context((directory / (label + ".log")).open("w"))
                child = subprocess.Popen(
                    [sys.executable, "scripts/local.py"],
                    cwd=ROOT,
                    env={**env, **(overrides or {})},
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                deadline = time.monotonic() + 45
                while child.poll() is None and time.monotonic() < deadline:
                    try:
                        if api.get("/ready").status_code == 200:
                            return
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                raise StagingCheckError("Staging readiness failed")

            def control(paused, headers, revision=None, expected=200):
                if revision is None:
                    revision = api.get("/api/controls/execution", headers=headers).json()[
                        "revision"
                    ]
                response = api.post(
                    "/api/controls/execution",
                    headers=headers,
                    json={
                        "paused": paused,
                        "expected_revision": revision,
                        "reason": "Isolated staging verification",
                    },
                )
                require(response.status_code == expected, "Unexpected control result")
                return response.json()

            resources.callback(stop_child)
            start("default-disabled")
            require(api.get("/health").json()["mode"] == "local-staging", "Unexpected profile")
            require(api.get("/health").json()["itsm_mode"] == "mock", "Non-mock adapter refused")
            controls = api.get("/api/controls/execution", headers=operator).json()
            require(
                not controls["execution_enabled"] and not controls["demo_controls_enabled"],
                "Unsafe staging defaults",
            )
            require(
                api.post(
                    "/api/demo/incidents", headers=operator, json={"scenario": "memory-pressure"}
                ).status_code
                == 403,
                "Injection was not blocked",
            )
            require(
                api.get("/api/overview", headers=operator).json()["healthy"],
                "Injection changed service",
            )
            paused = control(True, operator)
            control(False, approver, expected=409)
            report["checks"].append("staging_defaults_and_deployment_gate")
            stop_child()

            # Explicit capabilities apply only to this disposable mock lab, not a deployment.
            start(
                "pause-retained",
                {"NEXUS_EXECUTION_ENABLED": "true", "NEXUS_DEMO_CONTROLS_ENABLED": "true"},
            )
            controls = api.get("/api/controls/execution", headers=operator).json()
            require(
                controls["paused"] and controls["revision"] == paused["revision"],
                "Pause lost on restart",
            )
            response = api.post(
                "/api/demo/incidents", headers=operator, json={"scenario": "memory-pressure"}
            )
            require(response.status_code == 200, "Controlled injection failed")
            fault_id = response.json()["fault_id"]
            deadline = time.monotonic() + 15
            incident = None
            while time.monotonic() < deadline:
                incidents = api.get("/api/incidents", headers=operator).json()
                incident = next(
                    (i for i in incidents if i["plan"] and i["plan"]["fault_id"] == fault_id), None
                )
                if incident:
                    break
                time.sleep(0.1)
            require(incident is not None, "Detection failed while paused")
            path = "/api/incidents/" + incident["id"]
            command = {"plan_id": incident["plan"]["id"], "action": incident["plan"]["action"]}
            preview = api.post(path + "/remediate", headers=operator, json=command).json()
            require(preview.get("changed") is False, "Paused dry-run unavailable")
            require(
                api.post(
                    path + "/approve", headers=approver, json={"plan_id": command["plan_id"]}
                ).status_code
                == 200,
                "Plan approval failed",
            )
            require(
                api.post(
                    path + "/remediate", headers=operator, json={**command, "dry_run": False}
                ).status_code
                == 409,
                "Paused recovery was not blocked",
            )
            require(
                api.get(path, headers=operator).json()["approval"] is not None,
                "Blocked action consumed approval",
            )
            require(
                api.get("/ready").status_code == 200, "Target failure changed controller readiness"
            )
            require(
                api.get(path + "/tickets", headers=operator).json()[0]["status"] == "delivered",
                "Paused ticket worker did not deliver",
            )
            control(False, operator, expected=403)
            newer = control(True, operator)
            control(False, approver, revision=paused["revision"], expected=409)
            control(False, approver, revision=newer["revision"])
            result = api.post(
                path + "/remediate", headers=operator, json={**command, "dry_run": False}
            )
            require(
                result.status_code == 200 and result.json()["incident"]["status"] == "resolved",
                "Resumed recovery did not verify",
            )
            trace = api.get(path + "/trace", headers=operator).json()
            require(check_trace(trace)["valid"], "Workflow consistency failed")
            (directory / "trace.json").write_text(json.dumps(trace, indent=2) + "\n")
            report["checks"].extend(
                [
                    "pause_survives_real_process_restart",
                    "paused_dry_run_and_blocked_execution",
                    "detection_and_tickets_continue",
                    "stale_resume_refused",
                    "approver_resume_and_verified_recovery",
                ]
            )
            final_pause = control(True, operator)
            stop_child()

            start("final-paused", {"NEXUS_EXECUTION_ENABLED": "true"})
            final_control = api.get("/api/controls/execution", headers=operator).json()
            require(
                final_control["paused"] and final_control["revision"] == final_pause["revision"],
                "Final pause lost",
            )
            require(
                api.get(path + "/trace", headers=operator).json() == trace,
                "Incident trace changed after restart",
            )
            require(
                not final_control["demo_controls_enabled"],
                "Injection override leaked between starts",
            )
            require(
                api.get("/api/overview", headers=operator).json()["healthy"],
                "Final services unhealthy",
            )
            stop_child()
            report["checks"].append("final_pause_and_trace_retained_after_restart")
            report["status"] = "passed"
    except BaseException as exc:
        report["reason"] = (
            "Interrupted"
            if isinstance(exc, KeyboardInterrupt)
            else str(exc)
            if isinstance(exc, StagingCheckError)
            else type(exc).__name__
        )
    finally:
        try:
            stop_child()
            report["cleanup"] = "passed"
        except BaseException:
            report["cleanup"] = "failed"
            report["status"] = "failed"
        (directory / "staging.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report), flush=True)
        print("Staging evidence: " + str(directory), flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

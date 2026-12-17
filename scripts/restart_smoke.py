"""Kill an owned local controller during verification, restart it, and retain the evidence."""

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from common import ROOT, environment
from demo import expect

from nexus import __version__


def main():
    run_id = str(uuid4())
    directory = ROOT / "reports" / f"restart-{run_id}"
    directory.mkdir(parents=True)
    children = []

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    with tempfile.TemporaryDirectory(prefix="nexus-restart-", dir="/tmp") as temporary:
        env = environment()
        env.update(
            {
                "NEXUS_OPERATOR_TOKEN": secrets.token_urlsafe(32),
                "NEXUS_APPROVER_TOKEN": secrets.token_urlsafe(32),
                "DEMO_ADMIN_TOKEN": secrets.token_urlsafe(32),
                "NEXUS_DB_PATH": os.path.join(temporary, "nexus.db"),
                "NEXUS_PROFILE": "demo",
                "NEXUS_EXECUTION_ENABLED": "true",
                "NEXUS_DEMO_CONTROLS_ENABLED": "true",
                "NEXUS_POLL_SECONDS": "0.2",
                "NEXUS_MONITOR_ENABLED": "true",
                "SERVICENOW_MODE": "mock",
                "SERVICENOW_MOCK_CREATE_FAILURES": "0",
                "SERVICENOW_MOCK_LOST_CREATE_ACKS": "0",
                "SERVICENOW_MOCK_RECORDS_PATH": os.path.join(temporary, "mock-servicenow.db"),
            }
        )
        with ExitStack() as ports:
            selected = []
            for _ in range(4):
                sock = ports.enter_context(socket.socket())
                sock.bind(("127.0.0.1", 0))
                selected.append(sock.getsockname()[1])
        controller_port, orders_port, inventory_port, contender_port = selected
        env["DEMO_URL"] = f"http://127.0.0.1:{orders_port}"
        env["INVENTORY_URL"] = f"http://127.0.0.1:{inventory_port}"
        origin = f"http://127.0.0.1:{controller_port}"
        operator = {"X-Nexus-Token": env["NEXUS_OPERATOR_TOKEN"]}
        approver = {"X-Nexus-Token": env["NEXUS_APPROVER_TOKEN"]}
        demo_headers = {"X-Demo-Token": env["DEMO_ADMIN_TOKEN"]}
        with ExitStack() as resources:

            def start(label, command, overrides=None):
                log = resources.enter_context((directory / f"{label}.log").open("w"))
                child = subprocess.Popen(
                    command,
                    cwd=ROOT,
                    env={**env, **(overrides or {})},
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
                children.append(child)
                return child

            def controller(label, port, monitor=True):
                # Stretch verification in this isolated fixture to make the crash window
                # observable. The normal application defaults remain unchanged.
                code = (
                    "from dataclasses import replace; import uvicorn; "
                    "from nexus.app import create_app; from nexus.config import Settings; "
                    "uvicorn.run(create_app(replace(Settings.from_env(),verification_delay=2)),"
                    f"host='127.0.0.1',port={port})"
                )
                return start(
                    label,
                    [sys.executable, "-c", code],
                    {
                        "NEXUS_MONITOR_ENABLED": "true" if monitor else "false",
                    },
                )

            try:
                with httpx.Client(trust_env=False, timeout=2) as client:

                    def ready(child, url):
                        deadline = time.monotonic() + 30
                        while child.poll() is None and time.monotonic() < deadline:
                            try:
                                response = client.get(url)
                                if response.status_code == 200:
                                    return response
                            except httpx.TransportError:
                                pass
                            time.sleep(0.1)
                        raise RuntimeError(
                            "Owned lab service failed readiness; inspect its local log"
                        )

                    for label, module, port in [
                        ("inventory", "demo_service.inventory:app", inventory_port),
                        ("orders", "demo_service.app:app", orders_port),
                    ]:
                        child = start(
                            label,
                            [
                                sys.executable,
                                "-m",
                                "uvicorn",
                                module,
                                "--host",
                                "127.0.0.1",
                                "--port",
                                str(port),
                            ],
                        )
                        ready(child, f"http://127.0.0.1:{port}/metrics")
                    initial = controller("controller-before", controller_port)
                    health = ready(initial, origin + "/health").json()
                    assert health["itsm_mode"] == "mock"
                    assert health["controller_guard"] == "exclusive-local"
                    fault = expect(
                        client.post(
                            origin + "/api/demo/incidents",
                            headers=operator,
                            json={"scenario": "memory-pressure"},
                        )
                    ).json()
                    deadline = time.monotonic() + 15
                    incident = None
                    while time.monotonic() < deadline:
                        candidates = expect(
                            client.get(origin + "/api/incidents", headers=operator)
                        ).json()
                        incident = next(
                            (
                                i
                                for i in candidates
                                if i["plan"] and i["plan"]["fault_id"] == fault["fault_id"]
                            ),
                            None,
                        )
                        if incident:
                            break
                        time.sleep(0.05)
                    assert incident, "Matching incident was not detected"
                    path = origin + f"/api/incidents/{incident['id']}"
                    command = {
                        "plan_id": incident["plan"]["id"],
                        "action": incident["plan"]["action"],
                    }
                    expect(
                        client.post(
                            path + "/approve",
                            headers=approver,
                            json={"plan_id": command["plan_id"]},
                        )
                    )
                    approved = expect(client.get(path, headers=operator)).json()
                    contender = controller("controller-contender", contender_port)
                    assert contender.wait(timeout=15) != 0
                    assert (
                        "Another NEXUS controller owns this database"
                        in (directory / "controller-contender.log").read_text()
                    )
                    assert expect(client.get(path, headers=operator)).json() == approved
                    print(
                        "Competing controller blocked before touching the active incident.",
                        flush=True,
                    )

                    def execute():
                        try:
                            with httpx.Client(trust_env=False, timeout=15) as execution:
                                response = execution.post(
                                    path + "/remediate",
                                    headers=operator,
                                    json={**command, "dry_run": False},
                                )
                                return {"http_status": response.status_code}
                        except httpx.TransportError as exc:
                            return {"transport_error": type(exc).__name__}

                    with ThreadPoolExecutor(max_workers=1) as executor:
                        result = executor.submit(execute)
                        deadline = time.monotonic() + 10
                        while time.monotonic() < deadline:
                            interrupted = expect(client.get(path, headers=operator)).json()
                            orders = client.get(env["DEMO_URL"] + "/orders")
                            if interrupted["status"] == "remediating" and orders.status_code == 200:
                                break
                            time.sleep(0.02)
                        else:
                            raise RuntimeError("Missed the controlled verification crash window")
                        initial.kill()  # Only this runner's subprocess is terminated.
                        initial.wait(timeout=5)
                        transport = result.result(timeout=5)
                        assert "transport_error" in transport
                    print(
                        "Owned controller killed after action but before verified resolution.",
                        flush=True,
                    )

                    restarted = controller("controller-after", controller_port, monitor=False)
                    restarted_health = ready(restarted, origin + "/health").json()
                    after_restart = expect(client.get(path, headers=operator)).json()
                    assert after_restart["status"] == "failed"
                    assert after_restart["approval"] is None
                    expect(
                        client.post(
                            path + "/remediate",
                            headers=operator,
                            json={**command, "dry_run": False},
                        ),
                        409,
                    )
                    # Explicit repeated observations establish external recovery. They do
                    # not replay an action or attribute the lost execution response as success.
                    for _ in range(3):
                        expect(client.post(origin + "/api/scan", headers=operator))
                    final = expect(client.get(path, headers=operator)).json()
                    assert final["status"] == "resolved"
                    assert final["recovery_kind"] == "external_recovery"
                    telemetry = expect(
                        client.get(env["DEMO_URL"] + "/telemetry", headers=demo_headers)
                    ).json()
                    metrics = expect(client.get(env["DEMO_URL"] + "/metrics")).text
                    assert "demo_restore_total 1" in metrics.splitlines()
                    audit = expect(
                        client.get(
                            origin + "/api/audit",
                            headers=operator,
                            params={"incident_id": incident["id"]},
                        )
                    ).json()
                    assert sum(e["event"] == "remediation_started" for e in audit) == 1
                    assert sum(e["event"] == "execution_interrupted" for e in audit) == 1
                    verification = expect(
                        client.get(path + "/verification", headers=operator)
                    ).json()
                    assert verification["valid"]
                    jobs = expect(client.get(path + "/tickets", headers=operator)).json()
                    assert len(jobs) == 2
                    assert all(j["status"] == "delivered" and j["attempts"] == 1 for j in jobs)
                    report = {
                        "run_at": datetime.now(UTC).isoformat(),
                        "run_id": run_id,
                        "version": __version__,
                        "scope": "isolated real HTTP and owned process crash; mock ITSM",
                        "checks": {
                            "competing_controller_blocked": True,
                            "live_incident_unchanged": True,
                            "crash_after_action_before_verification": True,
                            "restart_marks_execution_failed": True,
                            "consumed_approval_not_reused": True,
                            "no_action_replay": True,
                            "single_demo_restore_observed": True,
                            "later_health_is_external_recovery": True,
                            "one_create_and_one_note_attempt": True,
                            "workflow_consistent": True,
                        },
                        "initial_health": health,
                        "restarted_health": restarted_health,
                        "interrupted_incident": interrupted,
                        "after_restart": after_restart,
                        "incident": final,
                        "audit": audit,
                        "ticket_jobs": jobs,
                        "execution_response": transport,
                        "demo_telemetry": telemetry,
                        "demo_restore_count": 1,
                        "workflow_verification": verification,
                    }
                    (directory / "restart.json").write_text(json.dumps(report, indent=2) + "\n")
                    print(
                        f"Restart checks passed. Evidence: {directory / 'restart.json'}", flush=True
                    )
            finally:
                for child in reversed(children):
                    if child.poll() is None:
                        child.terminate()
                for child in reversed(children):
                    try:
                        child.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=5)


if __name__ == "__main__":
    main()

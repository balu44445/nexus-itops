"""Start an isolated lab, exercise both scenarios over real HTTP, and stop owned processes."""

import argparse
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
from uuid import uuid4

import httpx
from common import ROOT, environment

from nexus import __version__


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--benchmark-trials",
        type=int,
        default=0,
        help="Optional additional trials per scenario (0-20)",
    )
    parser.add_argument(
        "--ticket-failure",
        action="store_true",
        help="Demonstrate recovery while one mock ticket delivery fails",
    )
    parser.add_argument(
        "--ticket-reconciliation",
        action="store_true",
        help="Attach an existing mock ticket after a lost create acknowledgement",
    )
    args = parser.parse_args()
    if not 0 <= args.benchmark_trials <= 20:
        parser.error("Use 0-20 benchmark trials")
    if args.ticket_failure and args.benchmark_trials:
        parser.error("Run the ticket-failure demo separately from the benchmark")
    if args.ticket_reconciliation and (args.ticket_failure or args.benchmark_trials):
        parser.error("Run the reconciliation demo separately from other modes")
    run_id = str(uuid4())
    directory = ROOT / "reports" / f"smoke-{run_id}"
    directory.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="nexus-smoke-") as temporary:
        env = environment()
        env.update(
            {
                "NEXUS_OPERATOR_TOKEN": secrets.token_urlsafe(32),
                "NEXUS_APPROVER_TOKEN": secrets.token_urlsafe(32),
                "DEMO_ADMIN_TOKEN": secrets.token_urlsafe(32),
                "NEXUS_DB_PATH": str(os.path.join(temporary, "nexus.db")),
                "NEXUS_REPORT_DIR": str(directory),
                "NEXUS_PROFILE": "demo",
                "NEXUS_EXECUTION_ENABLED": "true",
                "NEXUS_DEMO_CONTROLS_ENABLED": "true",
                "NEXUS_POLL_SECONDS": "2",
                "NEXUS_MONITOR_ENABLED": "true",
                "SERVICENOW_MODE": "mock",
                "SERVICENOW_MOCK_CREATE_FAILURES": "1" if args.ticket_failure else "0",
                "SERVICENOW_MOCK_LOST_CREATE_ACKS": "1" if args.ticket_reconciliation else "0",
                "SERVICENOW_MOCK_RECORDS_PATH": str(os.path.join(temporary, "mock-servicenow.db")),
            }
        )
        # Reserve distinct ephemeral loopback ports, releasing immediately before startup.
        with ExitStack() as stack:
            for name in ["NEXUS_PORT", "DEMO_PORT", "INVENTORY_PORT"]:
                sock = stack.enter_context(socket.socket())
                sock.bind(("127.0.0.1", 0))
                env[name] = str(sock.getsockname()[1])
        with (directory / "services.log").open("w") as log:
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "scripts/local.py")],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                with httpx.Client(trust_env=False, timeout=1) as client:
                    deadline = time.monotonic() + 50
                    while process.poll() is None and time.monotonic() < deadline:
                        try:
                            response = client.get(f"http://127.0.0.1:{env['NEXUS_PORT']}/health")
                            if response.status_code == 200:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(0.1)
                    else:
                        raise RuntimeError(
                            f"Isolated lab failed to start; see {directory / 'services.log'}"
                        )
                commands = (
                    [[sys.executable, "scripts/outbox_demo.py"]]
                    if args.ticket_failure
                    else [
                        [sys.executable, "scripts/demo.py", "--scenario", scenario]
                        for scenario in ["memory-pressure", "dependency-outage"]
                    ]
                )
                if args.ticket_reconciliation:
                    commands = [[sys.executable, "scripts/outbox_demo.py", "--reconcile"]]
                for command in commands:
                    subprocess.run(
                        command,
                        env=env,
                        cwd=ROOT,
                        check=True,
                        timeout=60,
                    )
                if args.benchmark_trials:
                    subprocess.run(
                        [
                            sys.executable,
                            "scripts/benchmark.py",
                            "--trials",
                            str(args.benchmark_trials),
                        ],
                        env=env,
                        cwd=ROOT,
                        check=True,
                        timeout=60 + args.benchmark_trials * 80,
                    )
                report = {
                    "run_at": datetime.now(UTC).isoformat(),
                    "run_id": run_id,
                    "version": __version__,
                    "scope": "isolated real local HTTP; mock ServiceNow",
                    "scenarios": (
                        ["memory-pressure-with-mock-ticket-failure"]
                        if args.ticket_failure
                        else ["memory-pressure", "dependency-outage"]
                    ),
                    "benchmark_trials_per_scenario": args.benchmark_trials,
                    "status": "passed",
                }
                if args.ticket_reconciliation:
                    report["scenarios"] = ["memory-pressure-with-lost-ticket-acknowledgement"]
                (directory / "smoke.json").write_text(json.dumps(report, indent=2) + "\n")
                print(f"Isolated smoke checks passed. Evidence: {directory}", flush=True)
            finally:
                if process.poll() is None:
                    process.terminate()  # Launcher terminates and waits for its three children.
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()


if __name__ == "__main__":
    main()

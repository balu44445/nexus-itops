"""Disposable loopback-only lab for browser tests, using public fixture credentials."""

import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from scripts.common import ROOT

# Deliberately public fixture values, valid only in this disposable test lab.
# Never use these credentials in the ordinary launcher, a shared lab, or production.
OPERATOR = "nexus-browser-operator-fixture-" + "o" * 32
APPROVER = "nexus-browser-approver-fixture-" + "a" * 32
DEMO = "nexus-browser-demo-fixture-" + "d" * 32


@dataclass
class BrowserLab:
    origin: str
    environment: dict = field(repr=False)

    @property
    def headers(self):
        return {"X-Nexus-Token": OPERATOR}


@contextmanager
def browser_lab(directory: Path, identity_environment=None, nexus_port=None):
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nexus-browser-lab-", dir="/tmp") as temporary:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("NEXUS_", "SERVICENOW_", "DEMO_", "INVENTORY_"))
        }
        env.update(
            {
                "NEXUS_SKIP_ENV_FILE": "true",
                "NEXUS_OPERATOR_TOKEN": OPERATOR,
                "NEXUS_APPROVER_TOKEN": APPROVER,
                "DEMO_ADMIN_TOKEN": DEMO,
                "NEXUS_DB_PATH": str(Path(temporary) / "controller.db"),
                "SERVICENOW_MOCK_RECORDS_PATH": str(Path(temporary) / "tickets.db"),
                "SERVICENOW_MODE": "mock",
                "SERVICENOW_MOCK_CREATE_FAILURES": "0",
                "SERVICENOW_MOCK_LOST_CREATE_ACKS": "0",
                "NEXUS_MONITOR_ENABLED": "true",
                "NEXUS_PROFILE": "demo",
                "NEXUS_EXECUTION_ENABLED": "true",
                "NEXUS_DEMO_CONTROLS_ENABLED": "true",
                "NEXUS_POLL_SECONDS": "0.25",
            }
        )
        with ExitStack() as sockets:
            for name in ["NEXUS_PORT", "DEMO_PORT", "INVENTORY_PORT"]:
                sock = sockets.enter_context(socket.socket())
                sock.bind(("127.0.0.1", nexus_port if name == "NEXUS_PORT" and nexus_port else 0))
                env[name] = str(sock.getsockname()[1])
        if identity_environment:
            env.update(identity_environment)
        origin = "http://127.0.0.1:" + env["NEXUS_PORT"]
        with (directory / "services.log").open("w") as log:
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "scripts/local.py")],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                with httpx.Client(trust_env=False, timeout=1) as client:
                    deadline = time.monotonic() + 45
                    while process.poll() is None and time.monotonic() < deadline:
                        try:
                            health = client.get(origin + "/health")
                            if (
                                health.status_code == 200
                                and health.json().get("itsm_mode") == "mock"
                            ):
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(0.1)
                    else:
                        raise RuntimeError(
                            "Isolated browser lab failed readiness; inspect services.log"
                        )
                yield BrowserLab(origin, env)
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise RuntimeError("Browser lab launcher failed orderly cleanup") from None

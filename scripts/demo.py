"""Run a real HTTP round trip and save measurements from this run only."""

import argparse
import json
import time
from datetime import UTC, datetime

import httpx
from common import ROOT, environment, local_ports

from nexus import __version__


def expect(response: httpx.Response, status: int = 200):
    if response.status_code != status:
        raise RuntimeError(f"Expected HTTP {status}; received {response.status_code}")
    return response


def run_scenario(scenario="memory-pressure", quiet=False):
    if scenario not in {"memory-pressure", "dependency-outage"}:
        raise ValueError("Unknown scenario")

    def log(message):
        if not quiet:
            print(message, flush=True)

    env = environment()
    ports = local_ports(env)
    if env.get("SERVICENOW_MODE", "mock") != "mock":
        raise SystemExit("This automated demonstration requires SERVICENOW_MODE=mock.")
    headers = {"X-Nexus-Token": env["NEXUS_OPERATOR_TOKEN"]}
    approver = {"X-Nexus-Token": env["NEXUS_APPROVER_TOKEN"]}
    demo_headers = {"X-Demo-Token": env["DEMO_ADMIN_TOKEN"]}
    with (
        httpx.Client(
            base_url=f"http://127.0.0.1:{ports['nexus']}",
            headers=headers,
            timeout=15,
            trust_env=False,
        ) as nexus,
        httpx.Client(
            base_url=f"http://127.0.0.1:{ports['demo']}",
            headers=demo_headers,
            timeout=5,
            trust_env=False,
        ) as demo,
        httpx.Client(
            base_url=f"http://127.0.0.1:{ports['inventory']}",
            headers=demo_headers,
            timeout=5,
            trust_env=False,
        ) as inventory,
    ):
        for _ in range(60):
            try:
                if all(c.get("/health").status_code == 200 for c in [nexus, demo, inventory]):
                    break
            except httpx.TransportError:
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError("All three local services must be running and healthy")
        if expect(nexus.get("/health")).json().get("itsm_mode") != "mock":
            raise RuntimeError(
                "The running controller must confirm mock ITSM before fault injection"
            )
        if any(i["status"] != "resolved" for i in expect(nexus.get("/api/incidents")).json()):
            raise RuntimeError("Resolve the existing incident before starting a new demonstration")
        started = time.monotonic()
        target = demo if scenario == "memory-pressure" else inventory
        fault = expect(target.post(f"/faults/{scenario}")).json()
        log(f"Injected {scenario}; waiting for the background detector.")
        incident = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            for candidate in expect(nexus.get("/api/incidents")).json():
                if candidate["plan"] and candidate["plan"]["fault_id"] == fault["fault_id"]:
                    incident = candidate
                    break
            if incident:
                break
            time.sleep(0.2)
        if incident is None:
            raise RuntimeError("Detector did not create a matching incident within 30 seconds")
        detected_seconds = time.monotonic() - started
        if incident["ticket"] is None or incident["ticket"]["mode"] != "mock":
            raise RuntimeError("Expected a mock ITSM ticket")
        expected_action = (
            "restore_demo_memory"
            if scenario == "memory-pressure"
            else "restore_inventory_availability"
        )
        if incident["plan"]["action"] != expected_action:
            raise RuntimeError("The detected fault selected the wrong recovery action")
        path = f"/api/incidents/{incident['id']}"
        command = {"plan_id": incident["plan"]["id"], "action": incident["plan"]["action"]}
        expect(nexus.post(path + "/remediate", json={**command, "dry_run": False}), 409)
        preview = expect(nexus.post(path + "/remediate", json=command)).json()
        if preview["changed"] or demo.get("/orders").status_code != 503:
            raise RuntimeError("Dry-run unexpectedly changed the demo")
        log("Unapproved execution blocked; dry-run left the service unchanged.")
        approval_started = time.monotonic()
        expect(
            nexus.post(path + "/approve", headers=approver, json={"plan_id": command["plan_id"]})
        )
        approval_seconds = time.monotonic() - approval_started
        recovery_started = time.monotonic()
        result = expect(nexus.post(path + "/remediate", json={**command, "dry_run": False})).json()
        recovery_seconds = time.monotonic() - recovery_started
        resolved = result["incident"]
        total_seconds = time.monotonic() - started
        if resolved["status"] != "resolved":
            raise RuntimeError("Remediation did not pass health verification")
        expect(demo.get("/orders"))
        expect(inventory.get("/stock"))
        expect(nexus.post(path + "/remediate", json={**command, "dry_run": False}), 409)
        audit = expect(nexus.get("/api/audit", params={"incident_id": incident["id"]})).json()
        workflow = expect(nexus.get(path + "/verification")).json()
        if workflow["valid"] is not True:
            raise RuntimeError("Recorded workflow did not pass its invariant checks")
        ticket_jobs = expect(nexus.get(path + "/tickets")).json()
        if len(ticket_jobs) != 2 or any(job["status"] != "delivered" for job in ticket_jobs):
            raise RuntimeError("Expected delivered create and recovery-note jobs")
        report = {
            "run_at": datetime.now(UTC).isoformat(),
            "scenario": scenario,
            "version": __version__,
            "scope": "single local synthetic incident, real HTTP, mock ServiceNow",
            "measurements": {
                "injection_to_observed_incident_seconds": round(detected_seconds, 4),
                "execution_request_to_verified_response_seconds": round(recovery_seconds, 4),
                "approval_request_to_response_seconds": round(approval_seconds, 4),
                "injection_to_verified_recovery_seconds": round(total_seconds, 4),
                "verified_samples": len(resolved["verification"]),
            },
            "checks": {
                "unapproved_execution_blocked": True,
                "dry_run_unchanged": True,
                "duplicate_execution_blocked": True,
                "orders_healthy_after_recovery": True,
                "inventory_healthy_after_recovery": True,
                "correct_runbook_selected": True,
                "workflow_invariants_passed": True,
                "durable_ticket_jobs_delivered": True,
            },
            "incident": resolved,
            "audit": audit,
            "workflow_verification": workflow,
            "ticket_jobs": ticket_jobs,
        }
        directory = ROOT / env.get("NEXUS_REPORT_DIR", "reports")
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"demo-{incident['id']}.json"
        path.write_text(json.dumps(report, indent=2) + "\n")
        log(f"Recovered and verified {len(resolved['verification'])} samples.")
        log(json.dumps(report["measurements"], indent=2))
        log(f"Evidence report: {path}")
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario", choices=["memory-pressure", "dependency-outage"], default="memory-pressure"
    )
    run_scenario(parser.parse_args().scenario)


if __name__ == "__main__":
    main()

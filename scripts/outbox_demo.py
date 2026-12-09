"""Prove local recovery survives one explicitly injected mock ITSM delivery failure."""

import argparse
import json
import time
from datetime import UTC, datetime

import httpx
from common import ROOT, environment, local_ports
from demo import expect

from nexus import __version__


def run_demo(reconcile_existing=False):
    env, ports = environment(), local_ports(environment())
    if env.get("SERVICENOW_MODE", "mock") != "mock":
        raise SystemExit("This demo requires mock mode; use scripts/smoke.py --ticket-failure.")
    operator = {"X-Nexus-Token": env["NEXUS_OPERATOR_TOKEN"]}
    approver = {"X-Nexus-Token": env["NEXUS_APPROVER_TOKEN"]}
    with (
        httpx.Client(
            base_url=f"http://127.0.0.1:{ports['nexus']}",
            headers=operator,
            timeout=15,
            trust_env=False,
        ) as nexus,
        httpx.Client(
            base_url=f"http://127.0.0.1:{ports['demo']}",
            headers={"X-Demo-Token": env["DEMO_ADMIN_TOKEN"]},
            timeout=5,
            trust_env=False,
        ) as demo,
    ):
        if expect(nexus.get("/health")).json().get("itsm_mode") != "mock":
            raise RuntimeError("The controller must confirm mock mode before fault injection")
        expect(demo.get("/health"))
        if any(i["status"] != "resolved" for i in expect(nexus.get("/api/incidents")).json()):
            raise RuntimeError("Resolve the existing incident first")
        fault = expect(demo.post("/faults/memory-pressure")).json()
        print(
            "Injected local service fault; "
            + (
                "a mock create acknowledgement will be lost."
                if reconcile_existing
                else "mock ticket delivery will fail once."
            ),
            flush=True,
        )
        deadline, incident = time.monotonic() + 30, None
        while time.monotonic() < deadline:
            for candidate in expect(nexus.get("/api/incidents")).json():
                if candidate["plan"] and candidate["plan"]["fault_id"] == fault["fault_id"]:
                    incident = candidate
                    break
            if incident:
                break
            time.sleep(0.1)
        if incident is None:
            raise RuntimeError("Expected an automatically detected incident")
        path = f"/api/incidents/{incident['id']}"
        initial_jobs = expect(nexus.get(path + "/tickets")).json()
        if (
            len(initial_jobs) != 1
            or initial_jobs[0]["status"] != "needs_review"
            or initial_jobs[0]["error"]
            != ("MockAcknowledgementLost" if reconcile_existing else "MockDeliveryFailure")
        ):
            raise RuntimeError(
                "Expected one explicitly failed mock create; use the isolated harness"
            )
        expect(nexus.post("/api/tickets/flush"))
        after_flush = expect(nexus.get(path + "/tickets")).json()
        if after_flush[0]["attempts"] != 1 or after_flush[0]["status"] != "needs_review":
            raise RuntimeError("An uncertain delivery was automatically replayed")
        command = {"plan_id": incident["plan"]["id"], "action": incident["plan"]["action"]}
        expect(nexus.post(path + "/remediate", json={**command, "dry_run": False}), 409)
        preview = expect(nexus.post(path + "/remediate", json=command)).json()
        if preview["changed"] or demo.get("/orders").status_code != 503:
            raise RuntimeError("Dry-run changed the service")
        expect(
            nexus.post(path + "/approve", headers=approver, json={"plan_id": command["plan_id"]})
        )
        recovered = expect(
            nexus.post(path + "/remediate", json={**command, "dry_run": False})
        ).json()["incident"]
        if recovered["status"] != "resolved" or recovered["ticket"] is not None:
            raise RuntimeError(
                "Expected verified local recovery while ticket creation remains blocked"
            )
        waiting_jobs = expect(nexus.get(path + "/tickets")).json()
        if [j["status"] for j in waiting_jobs] != ["needs_review", "waiting_for_create"]:
            raise RuntimeError("Recovery note must wait for a ticket reference")
        expect(demo.get("/orders"))
        expect(nexus.post(path + "/tickets/retry", json={"operation": "create"}), 409)
        expect(
            nexus.post(
                path + "/tickets/retry",
                headers=approver,
                json={"operation": "create", "acknowledge_possible_duplicate": True},
            ),
            403,
        )
        reconciliation = None
        if reconcile_existing:
            expect(
                nexus.post(
                    path + "/tickets/retry",
                    json={"operation": "create", "acknowledge_possible_duplicate": True},
                ),
                409,
            )
            preview_match = expect(nexus.post(path + "/tickets/reconcile", json={})).json()
            if preview_match["attached"] or not preview_match["dry_run"]:
                raise RuntimeError("Reconciliation preview changed delivery state")
            if expect(nexus.get(path + "/tickets")).json()[0]["status"] != "needs_review":
                raise RuntimeError("Preview must leave the uncertain create in review")
            expected_id = preview_match["candidate"]["sys_id"]
            expect(nexus.post(path + "/tickets/reconcile", headers=approver, json={}), 403)
            expect(
                nexus.post(
                    path + "/tickets/reconcile",
                    json={"dry_run": False, "expected_sys_id": "0" * 32},
                ),
                409,
            )
            attached = expect(
                nexus.post(
                    path + "/tickets/reconcile",
                    json={"dry_run": False, "expected_sys_id": expected_id},
                )
            ).json()
            if not attached["attached"] or attached["ticket"]["sys_id"] != expected_id:
                raise RuntimeError("Expected attachment of the freshly verified existing ticket")
            reconciliation = {"preview": preview_match, "attachment": attached}
        else:
            expect(
                nexus.post(
                    path + "/tickets/retry",
                    json={"operation": "create", "acknowledge_possible_duplicate": True},
                )
            )
        expect(nexus.post("/api/tickets/flush"))
        final_jobs = expect(nexus.get(path + "/tickets")).json()
        if [j["status"] for j in final_jobs] != ["delivered", "delivered"] or [
            j["attempts"] for j in final_jobs
        ] != ([1, 1] if reconcile_existing else [2, 1]):
            raise RuntimeError(
                "Expected reviewed create retry and a single delivered recovery note"
            )
        expect(
            nexus.post(
                path + "/tickets/retry",
                json={"operation": "create", "acknowledge_possible_duplicate": True},
            ),
            409,
        )
        final_incident = expect(nexus.get(path)).json()
        workflow = expect(nexus.get(path + "/verification")).json()
        if final_incident["status"] != "resolved" or workflow["valid"] is not True:
            raise RuntimeError("Ticket reconciliation changed or invalidated verified recovery")
        report = {
            "run_at": datetime.now(UTC).isoformat(),
            "version": __version__,
            "scope": "real local HTTP, simulated service fault and mock ITSM delivery failure",
            "scenario": (
                "memory-pressure-with-lost-ticket-acknowledgement"
                if reconcile_existing
                else "memory-pressure-with-mock-ticket-failure"
            ),
            "checks": {
                "uncertain_delivery_not_replayed": True,
                "unapproved_remediation_blocked": True,
                "dry_run_unchanged": True,
                "recovered_before_ticket_delivery": True,
                "note_waited_for_create": True,
                "retry_acknowledgement_required": True,
                "retry_operator_role_required": True,
                "delivered_job_retry_blocked": True,
                "both_jobs_delivered_after_review": True,
                "workflow_invariants_passed": True,
            },
            "initial_jobs": initial_jobs,
            "waiting_jobs": waiting_jobs,
            "ticket_jobs": final_jobs,
            "incident": final_incident,
            "audit": expect(nexus.get("/api/audit", params={"incident_id": incident["id"]})).json(),
            "workflow_verification": workflow,
        }
        if reconcile_existing:
            report["checks"].update(
                {
                    "existing_ticket_blocks_repeat_create": True,
                    "reconcile_preview_unchanged": True,
                    "expected_ticket_id_required": True,
                    "reconcile_role_required": True,
                    "attached_without_another_create": True,
                }
            )
            report["reconciliation"] = reconciliation
        directory = ROOT / env.get("NEXUS_REPORT_DIR", "reports")
        directory.mkdir(parents=True, exist_ok=True)
        prefix = "ticket-reconciliation" if reconcile_existing else "ticket-failure"
        destination = directory / f"{prefix}-{incident['id']}.json"
        destination.write_text(json.dumps(report, indent=2) + "\n")
        print(
            "Verified local recovery and "
            + (
                "existing-ticket attachment without another create."
                if reconcile_existing
                else "reviewed retry and ordered delivery."
            )
        )
        print(f"Evidence: {destination}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reconcile",
        action="store_true",
        help="Find and attach a mock ticket after losing its create acknowledgement",
    )
    run_demo(parser.parse_args().reconcile)


if __name__ == "__main__":
    main()

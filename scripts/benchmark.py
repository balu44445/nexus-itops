"""Measure repeated local synthetic trials; requires the three services to be running."""

import argparse
import json
import time
from datetime import UTC, datetime

import httpx
from common import ROOT, environment, local_ports
from demo import run_scenario

from nexus import __version__
from nexus.measurements import summarize


def baseline(seconds):
    env = environment()
    ports = local_ports(env)
    with httpx.Client(trust_env=False, timeout=5) as client:
        base = f"http://127.0.0.1:{ports['nexus']}"
        headers = {"X-Nexus-Token": env["NEXUS_OPERATOR_TOKEN"]}
        before = client.get(base + "/api/incidents", headers=headers)
        before.raise_for_status()
        old_ids = {i["id"] for i in before.json()}
        if any(i["status"] != "resolved" for i in before.json()):
            raise RuntimeError("Baseline requires no active incident")
        started = time.monotonic()
        samples = 0
        while time.monotonic() - started < seconds:
            for port, path in [
                (ports["demo"], "/orders"),
                (ports["inventory"], "/stock"),
            ]:
                response = client.get(f"http://127.0.0.1:{port}{path}")
                if response.status_code != 200:
                    raise RuntimeError("Healthy baseline was interrupted; discard this run")
            samples += 1
            time.sleep(0.25)
        after = client.get(base + "/api/incidents", headers=headers)
        after.raise_for_status()
        new_ids = [i["id"] for i in after.json() if i["id"] not in old_ids]
        return {
            "duration_seconds": round(time.monotonic() - started, 4),
            "healthy_probe_rounds": samples,
            "new_incidents": len(new_ids),
            "new_incident_ids": new_ids,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=3, help="Trials per scenario (1-20)")
    parser.add_argument("--baseline-seconds", type=float, default=6, help="Healthy window (4-60s)")
    args = parser.parse_args()
    if not 1 <= args.trials <= 20 or not 4 <= args.baseline_seconds <= 60:
        parser.error("Use 1-20 trials and a 4-60 second healthy baseline")
    reports, failures = [], []
    print("Observing the healthy baseline.", flush=True)
    observed_baseline = baseline(args.baseline_seconds)
    for trial in range(args.trials):
        for scenario in ["memory-pressure", "dependency-outage"]:
            print(f"Trial {trial + 1}/{args.trials}: {scenario}", flush=True)
            try:
                reports.append(run_scenario(scenario, quiet=True))
            except Exception as exc:
                failures.append(
                    {"trial": trial + 1, "scenario": scenario, "error": type(exc).__name__}
                )
                # Do not continue fault injection when an earlier trial may still be active.
                break
        if failures:
            break
    groups = summarize(reports)
    result = {
        "run_at": datetime.now(UTC).isoformat(),
        "version": __version__,
        "scope": "local synthetic trials, automatic detector, scripted separate-role approval",
        "limitations": "Small local sample; not production MTTR, accuracy, or an SLA. "
        "Total recovery includes scripted policy checks; approval has no human delay.",
        "requested_trials_per_scenario": args.trials,
        "baseline": observed_baseline,
        "summary": groups,
        "failures": failures,
        "raw_trials": reports,
    }
    directory = ROOT / environment().get("NEXUS_REPORT_DIR", "reports")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"benchmark-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    print(
        json.dumps(
            {"baseline": observed_baseline, "summary": groups, "failures": failures}, indent=2
        )
    )
    print(f"Retained raw trials and summary: {path}")
    if (
        failures
        or observed_baseline["new_incidents"]
        or any(not g["checks_all_passed"] for g in groups.values())
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

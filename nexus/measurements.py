"""Pure aggregation of retained measurements; no claims beyond supplied local trials."""

import math
import statistics
from collections import Counter

TIMINGS = (
    "injection_to_observed_incident_seconds",
    "approval_request_to_response_seconds",
    "execution_request_to_verified_response_seconds",
    "injection_to_verified_recovery_seconds",
)


def distribution(values: list[float]) -> dict:
    if not values or any(isinstance(v, bool) or not math.isfinite(v) or v < 0 for v in values):
        raise ValueError("A distribution needs finite, nonnegative measurements")
    ordered = sorted(values)
    return {
        "n": len(values),
        "min": min(values),
        "median": statistics.median(values),
        "mean": round(statistics.mean(values), 4),
        "max": max(values),
        "p95_nearest_rank": ordered[math.ceil(0.95 * len(values)) - 1],
    }


def summarize(reports: list[dict]) -> dict:
    groups = {}
    expected_actions = {
        "memory-pressure": "restore_demo_memory",
        "dependency-outage": "restore_inventory_availability",
    }
    for scenario in expected_actions:
        trials = [r for r in reports if r["scenario"] == scenario]
        if not trials:
            continue
        outcomes = Counter(r["incident"]["status"] for r in trials)
        selections = Counter(r["incident"]["plan"]["action"] for r in trials)
        groups[scenario] = {
            "trials": len(trials),
            "outcomes": dict(outcomes),
            "selected_actions": dict(selections),
            "expected_action": expected_actions[scenario],
            "correct_action_selections": selections[expected_actions[scenario]],
            "checks_all_passed": all(all(r["checks"].values()) for r in trials),
            "timings_seconds": {
                key: distribution([r["measurements"][key] for r in trials]) for key in TIMINGS
            },
        }
    if sum(g["trials"] for g in groups.values()) != len(reports):
        raise ValueError("Unsupported scenario in measurements")
    return groups

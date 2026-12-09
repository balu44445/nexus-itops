import math

import pytest

from nexus.measurements import TIMINGS, distribution, summarize
from scripts.common import local_ports


def trial(scenario, action, seconds):
    return {
        "scenario": scenario,
        "incident": {"status": "resolved", "plan": {"action": action}},
        "checks": {"verified": True},
        "measurements": {key: seconds for key in TIMINGS},
    }


def test_distribution_reports_count_and_nearest_rank_percentile():
    result = distribution([9.0, 1.0, 3.0, 2.0])
    assert result == {
        "n": 4,
        "min": 1.0,
        "median": 2.5,
        "mean": 3.75,
        "max": 9.0,
        "p95_nearest_rank": 9.0,
    }
    assert distribution(list(range(1, 101)))["p95_nearest_rank"] == 95


@pytest.mark.parametrize("values", [[], [-1], [math.inf], [math.nan], [True]])
def test_distribution_rejects_invalid_measurements(values):
    with pytest.raises(ValueError):
        distribution(values)


def test_summary_retains_counts_for_each_expected_and_selected_action():
    reports = [
        trial("memory-pressure", "restore_demo_memory", 2.0),
        trial("memory-pressure", "restore_demo_memory", 4.0),
        trial("dependency-outage", "restore_inventory_availability", 3.0),
    ]
    summary = summarize(reports)
    assert summary["memory-pressure"]["trials"] == 2
    assert summary["memory-pressure"]["correct_action_selections"] == 2
    assert summary["memory-pressure"]["timings_seconds"][TIMINGS[0]]["median"] == 3.0
    assert summary["dependency-outage"]["correct_action_selections"] == 1


def test_summary_does_not_hide_wrong_actions_or_failed_checks():
    wrong = trial("dependency-outage", "restore_demo_memory", 1.0)
    wrong["checks"]["verified"] = False
    summary = summarize([wrong])["dependency-outage"]
    assert summary["correct_action_selections"] == 0
    assert summary["checks_all_passed"] is False


def test_summary_rejects_unknown_scenarios():
    with pytest.raises(ValueError):
        summarize([trial("arbitrary", "run_shell", 1.0)])


@pytest.mark.parametrize(
    "ports",
    [
        {"NEXUS_PORT": "8000@evil.test"},
        {"DEMO_PORT": "8000"},
        {"INVENTORY_PORT": "80"},
        {"NEXUS_PORT": "65536"},
    ],
)
def test_local_tools_reject_unsafe_or_overlapping_ports(ports):
    with pytest.raises(ValueError):
        local_ports(ports)

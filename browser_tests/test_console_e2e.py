import json

import httpx
import pytest
from playwright.sync_api import expect

from nexus.trace import check_trace
from scripts.browser_lab import APPROVER, OPERATOR


def connect(page, role):
    if page.get_by_role("button", name="Disconnect", exact=True).is_visible():
        page.get_by_role("button", name="Disconnect", exact=True).click()
    page.get_by_label("Access token", exact=True).fill(OPERATOR if role == "Operator" else APPROVER)
    page.get_by_role("button", name="Connect", exact=True).click()
    expect(page.locator("#role")).to_have_text(role)
    expect(page.get_by_role("button", name="Refresh", exact=True)).to_be_enabled()


def confirm(page, action):
    action.click()
    expect(page.locator("#action-dialog")).to_be_visible()
    page.locator("#dialog-confirm").click()
    expect(page.locator("#action-dialog")).not_to_be_visible()


def runbook(page):
    page.get_by_role("tab", name="Runbook", exact=True).click()


def recover(page):
    runbook(page)
    expect(
        page.get_by_role("button", name="Execute approved recovery", exact=True)
    ).to_be_disabled()
    page.get_by_role("button", name="Preview recovery", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Dry-run complete")
    expect(
        page.get_by_role("button", name="Execute approved recovery", exact=True)
    ).to_be_disabled()
    expect(page.get_by_role("button", name="Approve this plan", exact=True)).to_have_count(0)
    connect(page, "Approver")
    runbook(page)
    expect(page.get_by_role("button", name="Execute approved recovery", exact=True)).to_have_count(
        0
    )
    expect(page.locator("#inject")).to_be_disabled()
    confirm(page, page.get_by_role("button", name="Approve this plan", exact=True))
    expect(page.locator("#message")).to_contain_text("Plan approved")
    connect(page, "Operator")
    runbook(page)
    expect(
        page.get_by_role("button", name="Execute approved recovery", exact=True)
    ).to_be_disabled()
    page.get_by_role("button", name="Preview recovery", exact=True).click()
    execute = page.get_by_role("button", name="Execute approved recovery", exact=True)
    expect(execute).to_be_enabled()
    confirm(page, execute)
    expect(page.locator("#message")).to_contain_text("Recovery verified", timeout=15000)
    page.get_by_role("tab", name="Evidence", exact=True).click()
    expect(
        page.get_by_text("3 samples recorded · Approved remediation", exact=True)
    ).to_be_visible()


def test_pause_and_approver_resume_through_visible_controls(console):
    page, lab = console["page"], console["lab"]
    connect(page, "Operator")
    page.get_by_label("Reason", exact=True).fill("Pause for a staging review")
    confirm(page, page.get_by_role("button", name="Pause execution", exact=True))
    expect(page.locator("#execution-state")).to_have_text("Recovery execution paused")
    expect(page.get_by_role("button", name="Resume execution", exact=True)).to_have_count(0)
    # Pausing recovery does not disable the separate, explicitly enabled demo controls.
    confirm(page, page.locator("#inject"))
    expect(page.locator("#incident-panel")).to_contain_text("Awaiting approval", timeout=20000)
    runbook(page)
    page.get_by_role("button", name="Preview recovery", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Dry-run complete")
    expect(
        page.get_by_role("button", name="Execute approved recovery", exact=True)
    ).to_be_disabled()
    connect(page, "Approver")
    runbook(page)
    confirm(page, page.get_by_role("button", name="Approve this plan", exact=True))
    expect(page.locator("#message")).to_contain_text("Plan approved")
    page.get_by_label("Reason", exact=True).fill("Resume after staging review")
    confirm(page, page.get_by_role("button", name="Resume execution", exact=True))
    expect(page.locator("#execution-state")).to_have_text("Recovery execution available")
    connect(page, "Operator")
    runbook(page)
    expect(
        page.get_by_role("button", name="Execute approved recovery", exact=True)
    ).to_be_disabled()
    page.get_by_role("button", name="Preview recovery", exact=True).click()
    execute = page.get_by_role("button", name="Execute approved recovery", exact=True)
    expect(execute).to_be_enabled()
    confirm(page, execute)
    expect(page.locator("#message")).to_contain_text("Recovery verified", timeout=15000)
    with httpx.Client(base_url=lab.origin, headers=lab.headers, trust_env=False) as api:
        controls = api.get("/api/controls/execution").json()
        assert controls["execution_enabled"] and not controls["paused"]
        events = api.get("/api/audit").json()
        changes = [event for event in events if event["event"] == "execution_control_changed"]
        assert [event["actor"] for event in changes] == ["local-operator", "local-approver"]
        assert [event["detail"]["paused"] for event in changes] == [True, False]
        assert api.get("/ready").status_code == 200
    assert console["errors"] == console["external"] == []


@pytest.mark.parametrize("viewport", ["desktop", "mobile"])
@pytest.mark.parametrize(
    "scenario", ["memory-pressure", "dependency-outage", "ticket-failure", "ticket-reconciliation"]
)
def test_gated_recovery_and_delivery(console, scenario, viewport):
    page, lab = console["page"], console["lab"]
    connect(page, "Operator")
    expect(page.locator("#inject")).to_be_enabled()
    page.locator("#scenario").select_option(scenario)
    confirm(page, page.locator("#inject"))
    expect(page.locator("#incident-panel")).to_contain_text("Awaiting approval", timeout=20000)
    page.locator("#auto-refresh").uncheck()
    expect(page.locator("#inject")).to_be_disabled()
    expected_diagnosis = "inventory" if scenario == "dependency-outage" else "memory pressure"
    expect(page.locator(".diagnosis")).to_contain_text(expected_diagnosis, ignore_case=True)
    console["directory"].joinpath("steps.json").write_text(
        json.dumps(
            {
                "scenario": scenario,
                "viewport": viewport,
                "note": "Assertions cover an isolated local lab with mock ITSM",
            },
            indent=2,
        )
        + "\n"
    )
    page.screenshot(path=str(console["directory"] / "incident.png"), full_page=True)
    recover(page)
    page.get_by_role("tab", name="Delivery", exact=True).click()
    if scenario.startswith("ticket-"):
        expect(page.get_by_text("Needs review", exact=True)).to_be_visible()
        expect(page.get_by_text("Waiting for ticket", exact=True)).to_be_visible()
        page.get_by_role("button", name="Look for existing ticket", exact=True).click()
        if scenario == "ticket-reconciliation":
            attach = page.get_by_role("button", name="Attach existing ticket", exact=True)
            expect(attach).to_be_visible()
            confirm(page, attach)
            expect(page.locator("#message")).to_contain_text("without another create attempt")
        else:
            retry = page.get_by_role("button", name="Retry reviewed delivery", exact=True)
            expect(retry).to_be_disabled()
            page.get_by_label("Acknowledge possible duplicate delivery", exact=True).check()
            expect(retry).to_be_enabled()
            confirm(page, retry)
            expect(page.locator("#message")).to_contain_text("Reviewed retry completed")
        page.get_by_role("button", name="Refresh", exact=True).click()
    page.locator("#auto-refresh").check()
    expect(page.locator(".delivery-job .badge")).to_have_text(
        ["Delivered", "Delivered"], timeout=15000
    )
    page.locator("#auto-refresh").uncheck()
    page.get_by_role("tab", name="Audit", exact=True).click()
    expect(page.locator(".audit-list")).to_contain_text("recovery verified")
    with page.expect_download() as downloaded:
        page.get_by_role("button", name="Export trace", exact=True).click()
    target = console["directory"] / "trace.json"
    downloaded.value.save_as(target)
    trace = json.loads(target.read_text())
    assert check_trace(trace)["valid"]
    assert trace["incident"]["status"] == "resolved"
    action = (
        "restore_inventory_availability"
        if scenario == "dependency-outage"
        else "restore_demo_memory"
    )
    assert trace["incident"]["plan"]["action"] == action
    with httpx.Client(base_url=lab.origin, headers=lab.headers, trust_env=False) as api:
        jobs = api.get(f"/api/incidents/{trace['incident']['id']}/tickets").json()
        assert [job["attempts"] for job in jobs] == (
            [2, 1] if scenario == "ticket-failure" else [1, 1]
        )
        assert api.get("/api/overview").json()["healthy"]
    # Layout and state checks inspect the rendered DOM, without reaching into app module state.
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert console["errors"] == console["external"] == []


def test_cancel_disconnect_reload_and_empty_browser_storage(console):
    page, context = console["page"], console["context"]
    connect(page, "Operator")
    expect(page.locator("#inject")).to_be_enabled()
    page.locator("#inject").click()
    page.get_by_role("button", name="Cancel", exact=True).click()
    expect(page.locator("#action-dialog")).not_to_be_visible()
    expect(page.locator("#incident-list")).to_contain_text("No incidents yet")
    page.locator("#inject").click()
    page.keyboard.press("Escape")
    expect(page.locator("#action-dialog")).not_to_be_visible()
    expect(page.locator("#inject")).to_be_enabled()
    assert context.storage_state() == {"cookies": [], "origins": []}
    assert page.evaluate("sessionStorage.length") == 0
    expect(page.locator("#access-token")).to_have_value("")
    page.get_by_role("button", name="Disconnect", exact=True).click()
    expect(page.locator("#role")).to_have_text("Disconnected")
    expect(page.locator("#incident-list")).to_contain_text("Connect to load")
    connect(page, "Operator")
    page.reload()
    expect(page.locator("#role")).to_have_text("Disconnected")
    expect(page.locator("#access-token")).to_have_value("")
    expect(page.locator("#inject")).to_be_disabled()
    assert context.storage_state() == {"cookies": [], "origins": []}
    assert console["errors"] == console["external"] == []

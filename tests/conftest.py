import asyncio
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from demo_service.app import create_app as demo_app
from demo_service.inventory import create_app as inventory_app
from nexus.app import create_app
from nexus.config import Settings
from nexus.demo_client import DemoClient
from nexus.itsm import MockServiceNow

OPERATOR = "operator-test-" + "o" * 32
APPROVER = "approver-test-" + "a" * 32
DEMO = "demo-test-" + "d" * 32
OP = {"X-Nexus-Token": OPERATOR}
AP = {"X-Nexus-Token": APPROVER}
DM = {"X-Demo-Token": DEMO}


@pytest.fixture
def lab(tmp_path):
    config = Settings(
        operator_token=OPERATOR,
        approver_token=APPROVER,
        demo_token=DEMO,
        db_path=str(tmp_path / "nexus.db"),
        monitor_enabled=False,
        verification_delay=0,
    )
    dependency = inventory_app(DEMO)
    inventory_transport = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=dependency),
        base_url="http://inventory",
    )
    service = demo_app(DEMO, inventory_transport)
    transport = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=service),
        base_url="http://demo",
    )
    gateway = DemoClient(transport, DEMO, inventory_transport)
    api_app = create_app(config, gateway, MockServiceNow())
    with (
        TestClient(dependency) as inventory,
        TestClient(service) as demo,
        TestClient(api_app) as api,
    ):
        yield {
            "api": api,
            "demo": demo,
            "inventory": inventory,
            "engine": api_app.state.engine,
            "gateway": gateway,
            "config": config,
            "replace": replace,
        }
    asyncio.run(transport.aclose())
    asyncio.run(inventory_transport.aclose())


def detect(lab, scenario="memory-pressure"):
    target = lab["demo"] if scenario == "memory-pressure" else lab["inventory"]
    assert target.post(f"/faults/{scenario}", headers=DM).status_code == 200
    api = lab["api"]
    assert api.post("/api/scan", headers=OP).json()["incident"] is None
    return api.post("/api/scan", headers=OP).json()["incident"]


def command(incident, **kwargs):
    return {"plan_id": incident["plan"]["id"], "action": incident["plan"]["action"], **kwargs}


def approve(lab, incident):
    response = lab["api"].post(
        f"/api/incidents/{incident['id']}/approve",
        json={"plan_id": incident["plan"]["id"]},
        headers=AP,
    )
    assert response.status_code == 200, response.text


def execute(lab, incident, **kwargs):
    return lab["api"].post(
        f"/api/incidents/{incident['id']}/remediate",
        json=command(incident, **kwargs),
        headers=OP,
    )

import os
import re
from urllib.parse import urlsplit

import httpx

from nexus.models import Incident


class MockDeliveryFailure(Exception):
    """Explicitly injected mock-only delivery failure; no ServiceNow request was made."""


class MockServiceNow:
    mode = "mock"
    identity = "mock:local"

    def __init__(self, fail_creates: int = 0):
        if type(fail_creates) is not int or not 0 <= fail_creates <= 5:
            raise ValueError("Mock create failures must be an integer from 0 to 5")
        self.fail_creates = fail_creates

    async def create(self, incident: Incident) -> dict:
        if self.fail_creates:
            self.fail_creates -= 1
            raise MockDeliveryFailure("Injected mock delivery outage")
        return {"mode": "mock", "number": f"MOCK-{incident.id[:8]}", "sys_id": incident.id}

    async def recovery_note(self, incident: Incident):
        return None


class ServiceNowREST:
    mode = "rest"

    def __init__(self, url: str, token: str, sandbox_ack: str):
        parsed = urlsplit(url)
        if (
            sandbox_ack != "sandbox-only"
            or parsed.scheme != "https"
            or not re.fullmatch(r"[a-z0-9-]+\.service-now\.com", parsed.hostname or "")
            or parsed.port not in {None, 443}
            or parsed.path not in {"", "/"}
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or not token
        ):
            raise ValueError(
                "REST mode requires a sandbox HTTPS ServiceNow origin and bearer token"
            )
        self.client = httpx.AsyncClient(
            base_url=url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=5,
            follow_redirects=False,
            trust_env=False,
        )
        self.identity = f"rest:https://{parsed.hostname}"

    async def create(self, incident: Incident) -> dict:
        response = await self.client.post(
            "/api/now/table/incident",
            json={
                "short_description": "[NEXUS LOCAL DEMO] demo-orders unavailable",
                "description": incident.diagnosis,
                "correlation_id": incident.id,
                "work_notes": "Local evidence: " + incident.model_dump_json(),
            },
        )
        response.raise_for_status()
        result = response.json()["result"]
        if not re.fullmatch(r"[a-f0-9]{32}", result["sys_id"]):
            raise ValueError("Invalid ServiceNow sys_id")
        return {"mode": "rest", "sys_id": result["sys_id"], "number": result["number"]}

    async def recovery_note(self, incident: Incident):
        sys_id = incident.ticket["sys_id"]
        if not re.fullmatch(r"[a-f0-9]{32}", sys_id):
            raise ValueError("Invalid ServiceNow sys_id")
        response = await self.client.patch(
            f"/api/now/table/incident/{sys_id}",
            json={"work_notes": "NEXUS verified local recovery: " + incident.model_dump_json()},
        )
        response.raise_for_status()

    async def close(self):
        await self.client.aclose()


def adapter_from_env():
    mode = os.getenv("SERVICENOW_MODE", "mock")
    if mode == "mock":
        return MockServiceNow(int(os.getenv("SERVICENOW_MOCK_CREATE_FAILURES", "0")))
    if mode != "rest":
        raise ValueError("SERVICENOW_MODE must be mock or rest")
    return ServiceNowREST(
        os.getenv("SERVICENOW_URL", ""),
        os.getenv("SERVICENOW_TOKEN", ""),
        os.getenv("SERVICENOW_SANDBOX_ACK", ""),
    )

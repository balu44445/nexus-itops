import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx

from nexus.models import Incident, TicketLookup, TicketMatch


class MockDeliveryFailure(Exception):
    """Explicitly injected mock-only delivery failure; no ServiceNow request was made."""


class MockAcknowledgementLost(Exception):
    """The mock record was saved but its successful create acknowledgement was lost."""


def canonical_correlation(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("A canonical incident UUID is required")
    return value


class MockServiceNow:
    mode = "mock"
    identity = "mock:local"

    def __init__(
        self, fail_creates: int = 0, lose_ack_creates: int = 0, records_path: str | None = None
    ):
        if any(
            type(value) is not int or not 0 <= value <= 5
            for value in [fail_creates, lose_ack_creates]
        ):
            raise ValueError("Mock failure counts must be integers from 0 to 5")
        self.fail_creates = fail_creates
        self.lose_ack_creates = lose_ack_creates
        self.records = []
        self.db = None
        if records_path:
            Path(records_path).parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(records_path, check_same_thread=False)
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS mock_records "
                "(sys_id TEXT PRIMARY KEY, number TEXT NOT NULL, correlation_id TEXT NOT NULL)"
            )
            self.db.commit()

    async def create(self, incident: Incident) -> dict:
        if self.fail_creates:
            self.fail_creates -= 1
            raise MockDeliveryFailure("Injected mock delivery outage")
        sys_id = uuid4().hex
        record = TicketMatch(
            mode="mock",
            number=f"MOCK-{sys_id[:8]}",
            sys_id=sys_id,
            correlation_id=canonical_correlation(incident.id),
        )
        if self.db:
            with self.db:
                self.db.execute(
                    "INSERT INTO mock_records VALUES (?,?,?)",
                    (record.sys_id, record.number, record.correlation_id),
                )
        else:
            self.records.append(record)
        if self.lose_ack_creates:
            self.lose_ack_creates -= 1
            raise MockAcknowledgementLost("Mock record exists; create acknowledgement was lost")
        return record.model_dump(exclude={"correlation_id"})

    async def lookup(self, incident_id: str) -> TicketLookup:
        canonical_correlation(incident_id)
        if self.db:
            rows = self.db.execute(
                "SELECT sys_id, number, correlation_id FROM mock_records WHERE correlation_id=? "
                "ORDER BY rowid LIMIT 2",
                (incident_id,),
            ).fetchall()
            total = self.db.execute(
                "SELECT COUNT(*) FROM mock_records WHERE correlation_id=?", (incident_id,)
            ).fetchone()[0]
            matches = [
                TicketMatch(mode="mock", sys_id=r[0], number=r[1], correlation_id=r[2])
                for r in rows
            ]
        else:
            found = [r for r in self.records if r.correlation_id == incident_id]
            total, matches = len(found), found[:2]
        return TicketLookup(matches=matches, total_count=total, has_more=total > 2)

    async def recovery_note(self, incident: Incident):
        return None

    async def close(self):
        if self.db:
            self.db.close()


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

    async def lookup(self, incident_id: str) -> TicketLookup:
        correlation = canonical_correlation(incident_id)
        response = await self.client.get(
            "/api/now/table/incident",
            params={
                "sysparm_query": f"correlation_id={correlation}",
                "sysparm_fields": "sys_id,number,correlation_id",
                "sysparm_limit": "2",
                "sysparm_display_value": "false",
                "sysparm_exclude_reference_link": "true",
            },
        )
        response.raise_for_status()
        records = response.json()["result"]
        if not isinstance(records, list) or len(records) > 2:
            raise ValueError("Invalid bounded ticket lookup response")
        matches = [
            TicketMatch(
                mode="rest",
                sys_id=r["sys_id"],
                number=r["number"],
                correlation_id=r["correlation_id"],
            )
            for r in records
        ]
        if any(match.correlation_id != correlation for match in matches):
            raise ValueError("Ticket lookup did not preserve the correlation filter")
        count = response.headers.get("X-Total-Count")
        if count is not None and not count.isdecimal():
            raise ValueError("Invalid total-count header")
        return TicketLookup(
            matches=matches,
            total_count=int(count) if count is not None else None,
            has_more="next" in response.links,
        )

    async def close(self):
        await self.client.aclose()


def adapter_from_env(mock_records_path: str | None = None):
    mode = os.getenv("SERVICENOW_MODE", "mock")
    if mode == "mock":
        return MockServiceNow(
            int(os.getenv("SERVICENOW_MOCK_CREATE_FAILURES", "0")),
            int(os.getenv("SERVICENOW_MOCK_LOST_CREATE_ACKS", "0")),
            os.getenv("SERVICENOW_MOCK_RECORDS_PATH")
            or mock_records_path
            or "data/mock-servicenow.db",
        )
    if mode != "rest":
        raise ValueError("SERVICENOW_MODE must be mock or rest")
    return ServiceNowREST(
        os.getenv("SERVICENOW_URL", ""),
        os.getenv("SERVICENOW_TOKEN", ""),
        os.getenv("SERVICENOW_SANDBOX_ACK", ""),
    )

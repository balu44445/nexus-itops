from uuid import UUID

import httpx
from pydantic import ValidationError

from nexus.models import (
    ACTION,
    DEPENDENCY_ACTION,
    DependencyObservation,
    InventoryTelemetry,
    Observation,
    Plan,
    Telemetry,
)


class DemoClient:
    def __init__(self, client: httpx.AsyncClient, token: str, inventory_client=None):
        self.client = client
        self.inventory = inventory_client
        self.headers = {"X-Demo-Token": token}

    async def observe_dependency(self) -> DependencyObservation:
        result = DependencyObservation()
        if self.inventory is None:
            result.errors.append("inventory:NotConfigured")
            return result
        for path, field in [("/health", "health_status"), ("/stock", "stock_status")]:
            try:
                response = await self.inventory.get(path)
                setattr(result, field, response.status_code)
            except httpx.HTTPError as exc:
                result.errors.append(f"inventory{path}:{type(exc).__name__}")
        try:
            response = await self.inventory.get("/telemetry", headers=self.headers)
            response.raise_for_status()
            result.telemetry = InventoryTelemetry.model_validate(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            result.errors.append(f"inventory/telemetry:{type(exc).__name__}")
        return result

    async def observe(self) -> Observation:
        statuses = {}
        errors = []
        telemetry = None
        order_error = None
        for name, path in [
            ("health", "/health"),
            ("order", "/orders"),
            ("telemetry", "/telemetry"),
        ]:
            try:
                response = await self.client.get(path, headers=self.headers)
                statuses[name] = response.status_code
                if name == "telemetry":
                    response.raise_for_status()
                    telemetry = Telemetry.model_validate(response.json())
                elif name == "order" and response.status_code == 503:
                    body = response.json()
                    if (
                        isinstance(body, dict)
                        and body.get("error") == "inventory_unavailable"
                        and body.get("dependency") == "demo-inventory"
                    ):
                        order_error = "inventory_unavailable"
            except (httpx.HTTPError, ValueError, ValidationError) as exc:
                # Store class names, not raw request URLs, headers, or remote error bodies.
                errors.append(f"{name}:{type(exc).__name__}")
        return Observation(
            health_status=statuses.get("health"),
            order_status=statuses.get("order"),
            telemetry=telemetry,
            dependency=await self.observe_dependency(),
            order_error=order_error,
            errors=errors,
        )

    async def restore(self, plan: Plan):
        routes = {
            ACTION: (self.client, "/admin/restore-memory", "demo-orders"),
            DEPENDENCY_ACTION: (self.inventory, "/admin/restore-availability", "demo-inventory"),
        }
        route = routes.get(plan.action)
        if route is None or route[0] is None or plan.target != route[2]:
            raise ValueError("Action/target is not configured in the allowlist")
        client, path, _ = route
        response = await client.post(
            path,
            json={"fault_id": plan.fault_id, "boot_id": plan.boot_id},
            headers=self.headers,
        )
        response.raise_for_status()
        if response.json().get("restored") is not True:
            raise ValueError("Invalid restore acknowledgement")

    async def inject_fault(self, scenario: str) -> dict:
        routes = {
            "memory-pressure": (self.client, "/faults/memory-pressure"),
            "dependency-outage": (self.inventory, "/faults/dependency-outage"),
        }
        if scenario not in routes or routes[scenario][0] is None:
            raise ValueError("Demo fault is not allowlisted")
        client, path = routes[scenario]
        response = await client.post(path, headers=self.headers)
        response.raise_for_status()
        data = response.json()
        if data.get("simulated") is not True or str(UUID(data["fault_id"])) != data["fault_id"]:
            raise ValueError("Invalid demo fault acknowledgement")
        return {"fault_id": data["fault_id"], "simulated": True}

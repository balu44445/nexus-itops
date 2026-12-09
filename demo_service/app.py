import os
import secrets
from collections import deque
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse

from demo_service.contracts import RestoreRequest
from nexus.config import local_inventory_url, secret


def create_app(admin_token: str | None = None, inventory_client=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        app.state.token = admin_token or secret("DEMO_ADMIN_TOKEN")
        client = inventory_client or httpx.AsyncClient(
            base_url=local_inventory_url(os.getenv("INVENTORY_URL", "http://127.0.0.1:8002")),
            timeout=1,
            trust_env=False,
            follow_redirects=False,
        )
        app.state.inventory = client
        try:
            yield
        finally:
            if inventory_client is None:
                await client.aclose()

    app = FastAPI(title="NEXUS synthetic order service", lifespan=lifespan)
    app.state.boot_id = str(uuid4())
    app.state.fault_id = None
    app.state.logs = deque(["demo service started"], maxlen=20)
    app.state.restores = 0

    async def authorize(x_demo_token: str = Header(default="")):
        if not secrets.compare_digest(x_demo_token, app.state.token):
            raise HTTPException(401, "Invalid demo token")

    @app.get("/health")
    async def health():
        failed = app.state.fault_id is not None
        if not failed:
            try:
                failed = (await app.state.inventory.get("/health")).status_code != 200
            except httpx.HTTPError:
                failed = True
        return JSONResponse(
            {"service": "demo-orders", "status": "degraded" if failed else "healthy"},
            status_code=503 if failed else 200,
        )

    @app.get("/orders")
    async def orders():
        if app.state.fault_id:
            return JSONResponse({"error": "synthetic capacity guard triggered"}, status_code=503)
        try:
            response = await app.state.inventory.get("/stock")
            response.raise_for_status()
            stock = response.json()
            if not isinstance(stock.get("available"), int) or stock["available"] < 1:
                raise ValueError("Invalid inventory response")
        except (httpx.HTTPError, ValueError, AttributeError):
            return JSONResponse(
                {"error": "inventory_unavailable", "dependency": "demo-inventory"},
                status_code=503,
            )
        return {"orders": [{"id": "demo-001", "status": "ready"}]}

    @app.get("/telemetry", dependencies=[Depends(authorize)])
    async def telemetry():
        return {
            "service": "demo-orders",
            "boot_id": app.state.boot_id,
            "fault_id": app.state.fault_id,
            "fault": "memory_pressure" if app.state.fault_id else None,
            "memory_percent": 96 if app.state.fault_id else 24,
            "logs": list(app.state.logs),
        }

    @app.get("/metrics", response_class=PlainTextResponse)
    async def metrics():
        return (
            "# HELP demo_synthetic_memory_percent Simulated memory, not actual host utilization\n"
            "# TYPE demo_synthetic_memory_percent gauge\n"
            f"demo_synthetic_memory_percent {96 if app.state.fault_id else 24}\n"
            "# TYPE demo_restore_total counter\n"
            f"demo_restore_total {app.state.restores}\n"
        )

    @app.post("/faults/memory-pressure", dependencies=[Depends(authorize)])
    async def inject():
        if app.state.fault_id:
            raise HTTPException(409, "Fault already active")
        app.state.fault_id = str(uuid4())
        app.state.logs.append("allocation_guard: synthetic memory pressure")
        return {"fault_id": app.state.fault_id, "simulated": True}

    @app.post("/admin/restore-memory", dependencies=[Depends(authorize)])
    async def restore(body: RestoreRequest):
        # No await between compare and mutation: atomic in this single-process demo.
        if body.boot_id != app.state.boot_id or body.fault_id != app.state.fault_id:
            raise HTTPException(409, "Stale fault or changed service instance")
        app.state.fault_id = None
        app.state.restores += 1
        app.state.logs.append("recovery: synthetic memory pressure cleared")
        return {"restored": True}

    return app


app = create_app()

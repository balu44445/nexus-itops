"""A real local HTTP dependency with a controlled availability fault, not a killed process."""

import secrets
from collections import deque
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse

from demo_service.contracts import RestoreRequest
from nexus.config import secret


def create_app(admin_token: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        app.state.token = admin_token or secret("DEMO_ADMIN_TOKEN")
        yield

    app = FastAPI(title="NEXUS demo inventory dependency", lifespan=lifespan)
    app.state.boot_id = str(uuid4())
    app.state.fault_id = None
    app.state.logs = deque(["inventory service started"], maxlen=20)
    app.state.restores = 0

    async def authorize(x_demo_token: str = Header(default="")):
        if not secrets.compare_digest(x_demo_token, app.state.token):
            raise HTTPException(401, "Invalid demo token")

    @app.get("/health")
    async def health():
        down = app.state.fault_id is not None
        return JSONResponse(
            {"service": "demo-inventory", "available": not down}, status_code=503 if down else 200
        )

    @app.get("/stock")
    async def stock():
        if app.state.fault_id:
            return JSONResponse({"error": "injected inventory outage"}, status_code=503)
        return {"sku": "demo-item", "available": 10}

    @app.get("/telemetry", dependencies=[Depends(authorize)])
    async def telemetry():
        return {
            "service": "demo-inventory",
            "boot_id": app.state.boot_id,
            "fault_id": app.state.fault_id,
            "fault": "dependency_outage" if app.state.fault_id else None,
            "logs": list(app.state.logs),
        }

    @app.get("/metrics", response_class=PlainTextResponse)
    async def metrics():
        return (
            "# TYPE inventory_available gauge\n"
            f"inventory_available {0 if app.state.fault_id else 1}\n"
            "# TYPE inventory_restore_total counter\n"
            f"inventory_restore_total {app.state.restores}\n"
        )

    @app.post("/faults/dependency-outage", dependencies=[Depends(authorize)])
    async def inject():
        if app.state.fault_id:
            raise HTTPException(409, "Fault already active")
        app.state.fault_id = str(uuid4())
        app.state.logs.append("inventory_guard: injected dependency outage")
        return {"fault_id": app.state.fault_id, "simulated": True}

    @app.post("/admin/restore-availability", dependencies=[Depends(authorize)])
    async def restore(body: RestoreRequest):
        if body.boot_id != app.state.boot_id or body.fault_id != app.state.fault_id:
            raise HTTPException(409, "Stale fault or changed inventory instance")
        app.state.fault_id = None
        app.state.restores += 1
        app.state.logs.append("recovery: inventory availability restored")
        return {"restored": True}

    return app


app = create_app()

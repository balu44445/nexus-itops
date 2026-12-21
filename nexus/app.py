import asyncio
import time
from contextlib import AsyncExitStack, asynccontextmanager, closing, suppress
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from nexus import __version__
from nexus.config import Settings
from nexus.console import install_console
from nexus.controller_lock import ControllerLock
from nexus.demo_client import DemoClient
from nexus.engine import Engine, PolicyError
from nexus.identity import Identity, OAuthStateMiddleware, Principal
from nexus.itsm import adapter_from_env
from nexus.models import (
    ApproveRequest,
    DemoIncidentRequest,
    ExecutionControlRequest,
    RemediateRequest,
    TicketReconcileRequest,
    TicketRetryRequest,
)
from nexus.store import Store
from nexus.trace import check_trace, envelope


def create_app(
    settings: Settings | None = None, demo=None, itsm=None, oidc_transport=None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        config = settings or Settings.from_env()
        with ControllerLock(config.db_path), closing(Store(config.db_path)) as store:
            async with AsyncExitStack() as resources:
                mock_path = (
                    ":memory:"
                    if config.db_path == ":memory:"
                    else str(Path(config.db_path).with_name("mock-servicenow.db"))
                )
                adapter = itsm or adapter_from_env(mock_records_path=mock_path)
                if hasattr(adapter, "close"):
                    resources.push_async_callback(adapter.close)
                client = await resources.enter_async_context(
                    httpx.AsyncClient(
                        base_url=config.demo_url,
                        timeout=2,
                        trust_env=False,
                        follow_redirects=False,
                    )
                )
                inventory_client = await resources.enter_async_context(
                    httpx.AsyncClient(
                        base_url=config.inventory_url,
                        timeout=2,
                        trust_env=False,
                        follow_redirects=False,
                    )
                )
                engine = Engine(
                    config,
                    store,
                    demo or DemoClient(client, config.demo_token, inventory_client),
                    adapter,
                )
                app.state.engine, app.state.settings = engine, config
                app.state.identity = Identity(config, store, oidc_transport)
                app.state.last_monitor_success = None
                app.state.last_delivery_success = None

                async def monitor():
                    while True:
                        try:
                            await engine.scan()
                            app.state.last_monitor_success = time.monotonic()
                        except Exception as exc:
                            engine.monitor_errors += 1
                            store.event(
                                None, "monitor", "monitor_error", {"error": type(exc).__name__}
                            )
                        await asyncio.sleep(config.poll_seconds)

                async def ticket_worker():
                    while True:
                        try:
                            await engine.deliver_tickets()
                            app.state.last_delivery_success = time.monotonic()
                        except Exception as exc:
                            store.event(
                                None, "itsm", "ticket_worker_error", {"error": type(exc).__name__}
                            )
                        await asyncio.sleep(1)

                task = asyncio.create_task(monitor()) if config.monitor_enabled else None
                delivery_task = (
                    asyncio.create_task(ticket_worker()) if config.monitor_enabled else None
                )
                app.state.monitor_task = task
                app.state.delivery_task = delivery_task
                try:
                    yield
                finally:
                    for background in [task, delivery_task]:
                        if background:
                            background.cancel()
                    for background in [task, delivery_task]:
                        if background:
                            with suppress(asyncio.CancelledError):
                                await background

    app = FastAPI(title="NEXUS — Local IT Operations MVP", version=__version__, lifespan=lifespan)
    install_console(app)
    app.add_middleware(OAuthStateMiddleware, owner=app)

    @app.exception_handler(PolicyError)
    async def policy_error(request: Request, exc: PolicyError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    async def principal(request: Request) -> Principal:
        return app.state.identity.authenticate(request)

    def require(role):
        async def check(who: Annotated[Principal, Depends(principal)]):
            if who.role != role.removeprefix("local-"):
                app.state.engine.store.event(
                    None, who.actor, "authorization_denied", {"required": role}
                )
                raise HTTPException(403, f"Requires {role}")
            return who.actor

        return check

    @app.get("/auth/config")
    async def auth_config():
        return {
            "mode": app.state.settings.auth_mode,
            "login": "/auth/login",
            "logout": "/auth/logout",
        }

    @app.get("/auth/login", include_in_schema=False)
    async def login(request: Request):
        return await app.state.identity.login(request)

    @app.get("/auth/callback", include_in_schema=False)
    async def callback(request: Request):
        return await app.state.identity.callback(request)

    @app.post("/auth/logout", include_in_schema=False)
    async def logout(request: Request, who: Annotated[Principal, Depends(principal)]):
        if app.state.settings.auth_mode != "oidc":
            raise HTTPException(404, "SSO is not enabled")
        return app.state.identity.logout(request, who)

    @app.get("/health")
    async def health():
        return {
            "status": "ok",
            "mode": "local-demo" if app.state.settings.profile == "demo" else "local-staging",
            "version": __version__,
            "itsm_mode": app.state.engine.itsm.mode,
            "database_schema": app.state.engine.store.schema_version,
            "controller_guard": "isolated-memory"
            if app.state.settings.db_path == ":memory:"
            else "exclusive-local",
        }

    @app.get("/ready")
    async def ready():
        config = app.state.settings
        stamp = time.monotonic()

        def fresh(task, last, limit):
            return (
                task is not None
                and not task.done()
                and last is not None
                and 0 <= stamp - last <= limit
            )

        try:
            app.state.engine.store.db.execute("SELECT seq FROM audit LIMIT 1").fetchone()
            database = True
        except Exception:
            database = False
        checks = {
            "database": database,
            "monitor": fresh(
                app.state.monitor_task,
                app.state.last_monitor_success,
                max(10, config.poll_seconds * 3),
            ),
            "ticket_worker": fresh(app.state.delivery_task, app.state.last_delivery_success, 10),
        }
        if config.auth_mode == "oidc":
            try:
                app.state.engine.store.db.execute("SELECT id FROM auth_sessions LIMIT 1").fetchone()
                checks["auth_sessions"] = True
            except Exception:
                checks["auth_sessions"] = False
        ok = all(checks.values())
        return JSONResponse(
            {"status": "ready" if ok else "not_ready", "checks": checks},
            status_code=200 if ok else 503,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/metrics", response_class=PlainTextResponse)
    async def metrics():
        engine = app.state.engine
        counts = engine.store.metrics()
        counts["nexus_monitor_errors_total"] = engine.monitor_errors
        counters = "".join(
            f"# TYPE {name} counter\n{name} {value}\n" for name, value in counts.items()
        )
        gauges = "".join(
            f"# TYPE {name} gauge\n{name} {value}\n"
            for name, value in engine.store.ticket_metrics().items()
        )
        gauges += (
            "# TYPE nexus_execution_enabled gauge\n"
            f"nexus_execution_enabled {int(engine.controls()['execution_enabled'])}\n"
        )
        return counters + gauges

    @app.get("/api/session")
    async def session(who: Annotated[Principal, Depends(principal)]):
        result = {
            "actor": who.actor,
            "role": who.role,
            "version": __version__,
            "itsm_mode": app.state.engine.itsm.mode,
            "adapter_identity": app.state.engine.itsm.identity,
            "policy": {
                "approval_ttl_seconds": app.state.settings.approval_ttl_seconds,
                "verification_samples": app.state.settings.verification_samples,
                "execution_enabled": app.state.settings.execution_enabled,
                "demo_controls_enabled": app.state.settings.demo_controls_enabled,
            },
        }
        if who.csrf is not None:
            result["csrf_token"] = who.csrf
        return result

    @app.get("/api/controls/execution", dependencies=[Depends(principal)])
    async def execution_control():
        return app.state.engine.controls()

    @app.post("/api/controls/execution")
    async def update_execution_control(
        body: ExecutionControlRequest, who: Annotated[Principal, Depends(principal)]
    ):
        return app.state.engine.set_execution_control(body, who.actor, who.role)

    @app.get("/api/overview", dependencies=[Depends(principal)])
    async def overview():
        engine = app.state.engine
        sample = await engine.demo.observe()  # Read-only; not a detector sample.
        return {
            "sample": sample,
            "healthy": sample.healthy,
            "counters": engine.store.metrics(),
            "delivery": engine.store.ticket_metrics(),
            "monitor_errors": engine.monitor_errors,
            "controls": engine.controls(),
        }

    @app.post("/api/demo/incidents")
    async def demo_incident(
        body: DemoIncidentRequest, actor: str = Depends(require("local-operator"))
    ):
        return await app.state.engine.inject_demo(body.scenario, actor)

    @app.get("/api/incidents", dependencies=[Depends(principal)])
    async def incidents(
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=2_147_483_647),
    ):
        return app.state.engine.store.list(limit=limit, offset=offset)

    @app.get("/api/incidents/{incident_id}", dependencies=[Depends(principal)])
    async def incident(incident_id: str):
        return app.state.engine.get(incident_id)

    @app.get("/api/audit", dependencies=[Depends(principal)])
    async def audit(
        incident_id: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=2_147_483_647),
    ):
        return app.state.engine.store.audit(incident_id, limit=limit, offset=offset)

    @app.post("/api/scan")
    async def scan(actor: str = Depends(require("local-operator"))):
        return {"incident": await app.state.engine.scan(actor)}

    @app.get("/api/incidents/{incident_id}/trace", dependencies=[Depends(principal)])
    async def trace(incident_id: str):
        engine = app.state.engine
        return envelope(engine.get(incident_id), engine.store.audit(incident_id))

    @app.get("/api/incidents/{incident_id}/verification", dependencies=[Depends(principal)])
    async def verification(incident_id: str):
        engine = app.state.engine
        return check_trace(envelope(engine.get(incident_id), engine.store.audit(incident_id)))

    @app.get("/api/incidents/{incident_id}/tickets", dependencies=[Depends(principal)])
    async def ticket_jobs(incident_id: str):
        app.state.engine.get(incident_id)
        return app.state.engine.store.ticket_jobs(incident_id, include_payload=False)

    @app.post("/api/incidents/{incident_id}/tickets/retry")
    async def retry_ticket(
        incident_id: str, body: TicketRetryRequest, actor: str = Depends(require("local-operator"))
    ):
        return await app.state.engine.retry_ticket(
            incident_id,
            body.operation,
            body.acknowledge_possible_duplicate,
            actor,
        )

    @app.post("/api/incidents/{incident_id}/tickets/reconcile")
    async def reconcile_ticket(
        incident_id: str,
        body: TicketReconcileRequest,
        actor: str = Depends(require("local-operator")),
    ):
        return await app.state.engine.reconcile_ticket(
            incident_id,
            body.dry_run,
            body.expected_sys_id,
            actor,
        )

    @app.post("/api/tickets/flush")
    async def flush_tickets(actor: str = Depends(require("local-operator"))):
        await app.state.engine.deliver_tickets()
        return app.state.engine.store.ticket_metrics()

    @app.post("/api/incidents/{incident_id}/approve")
    async def approve(
        incident_id: str,
        body: ApproveRequest,
        actor: str = Depends(require("local-approver")),
    ):
        return await app.state.engine.approve(incident_id, body.plan_id, actor)

    @app.post("/api/incidents/{incident_id}/remediate")
    async def remediate(
        incident_id: str,
        body: RemediateRequest,
        actor: str = Depends(require("local-operator")),
    ):
        return await app.state.engine.remediate(
            incident_id,
            body.plan_id,
            body.action,
            body.dry_run,
            actor,
        )

    return app


app = create_app()

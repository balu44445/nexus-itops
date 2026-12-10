import select
import sqlite3
import subprocess
import sys
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from nexus.app import create_app
from nexus.controller_lock import ControllerAlreadyRunning, ControllerLock
from nexus.itsm import MockServiceNow
from nexus.migrations import SchemaError
from nexus.models import Incident
from tests.conftest import OP, detect


def test_competing_controller_cannot_mark_live_execution_interrupted(lab):
    incident = detect(lab)
    active = lab["engine"].get(incident["id"])
    active.status = "remediating"
    lab["engine"].store.save(active, "local-operator", "remediation_started")
    events = lab["engine"].store.audit()
    second = create_app(lab["config"], lab["gateway"], MockServiceNow())
    with pytest.raises(ControllerAlreadyRunning), TestClient(second):
        pytest.fail("A second controller must not start")
    assert lab["engine"].get(active.id).status == "remediating"
    assert lab["engine"].store.audit() == events
    assert lab["api"].get("/health").status_code == 200


def test_lock_covers_separate_process_and_releases_after_close(tmp_path):
    database = str(tmp_path / "owned.db")
    probe = """
import sys
from nexus.controller_lock import ControllerLock, ControllerAlreadyRunning
try:
    with ControllerLock(sys.argv[1]):
        print('acquired')
except ControllerAlreadyRunning:
    print('blocked')
"""
    with ControllerLock(database):
        response = subprocess.run(
            [sys.executable, "-c", probe, database],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        assert response.stdout.strip() == "blocked"
    response = subprocess.run(
        [sys.executable, "-c", probe, database],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert response.stdout.strip() == "acquired"


def test_crash_releases_kernel_lock_without_deleting_guard_file(tmp_path):
    database = str(tmp_path / "crash.db")
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from nexus.controller_lock import ControllerLock; "
            "guard=ControllerLock(sys.argv[1]); guard.__enter__(); "
            "print('ready',flush=True); sys.stdin.readline()",
            database,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert select.select([holder.stdout], [], [], 10)[0], "Holder failed to start"
        assert holder.stdout.readline().strip() == "ready"
        with pytest.raises(ControllerAlreadyRunning), ControllerLock(database):
            pytest.fail("Crash fixture must own the guard")
        holder.kill()
        holder.wait(timeout=5)
        with ControllerLock(database) as new_owner:
            assert new_owner.path.exists()
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=5)
        for stream in [holder.stdin, holder.stdout, holder.stderr]:
            stream.close()


def test_canonical_path_aliases_cannot_bypass_guard(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    with ControllerLock(str(real / "nexus.db")):
        with pytest.raises(ControllerAlreadyRunning), ControllerLock(str(alias / "nexus.db")):
            pytest.fail("Aliases must refer to the same guard")


def test_failed_startup_releases_guard_and_adapter(lab, tmp_path, monkeypatch):
    config = replace(lab["config"], db_path=str(tmp_path / "startup.db"))
    adapter = MockServiceNow()
    closed = []
    original_close = adapter.close

    async def close():
        closed.append(True)
        await original_close()

    monkeypatch.setattr(adapter, "close", close)
    original_engine = __import__("nexus.app", fromlist=["Engine"]).Engine

    def broken_engine(*args):
        raise RuntimeError("Controlled startup failure")

    monkeypatch.setattr("nexus.app.Engine", broken_engine)
    with (
        pytest.raises(RuntimeError, match="Controlled startup failure"),
        TestClient(create_app(config, lab["gateway"], adapter)),
    ):
        pytest.fail("Startup must fail")
    assert closed == [True]
    with ControllerLock(config.db_path):
        pass
    monkeypatch.setattr("nexus.app.Engine", original_engine)
    with TestClient(create_app(config, lab["gateway"], MockServiceNow())) as api:
        assert api.get("/health").json()["controller_guard"] == "exclusive-local"


def test_controller_restarts_on_same_database_with_preserved_history(lab, tmp_path):
    config = replace(lab["config"], db_path=str(tmp_path / "restart.db"))
    application = create_app(config, lab["gateway"], MockServiceNow())
    with TestClient(application):
        item = Incident(status="manual_review", diagnosis="Persistent fixture", evidence=[])
        application.state.engine.store.save(item, "monitor", "incident_detected")
    with TestClient(create_app(config, lab["gateway"], MockServiceNow())) as api:
        assert api.get(f"/api/incidents/{item.id}", headers=OP).json()["id"] == item.id


def test_isolated_memory_controllers_can_run_independently(lab):
    config = replace(lab["config"], db_path=":memory:")
    with (
        TestClient(create_app(config, lab["gateway"], MockServiceNow())) as first,
        TestClient(create_app(config, lab["gateway"], MockServiceNow())) as second,
    ):
        for api in [first, second]:
            assert api.get("/health").json()["controller_guard"] == "isolated-memory"


def test_schema_failure_does_not_leave_a_controller_guard_held(lab, tmp_path):
    config = replace(lab["config"], db_path=str(tmp_path / "future.db"))
    with sqlite3.connect(config.db_path) as db:
        db.execute("PRAGMA user_version=999")
    with (
        pytest.raises(SchemaError),
        TestClient(create_app(config, lab["gateway"], MockServiceNow())),
    ):
        pytest.fail("Unknown future schema must stop startup")
    with ControllerLock(config.db_path):
        pass

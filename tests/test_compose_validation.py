import json
import os
import subprocess
import sys
from contextlib import nullcontext

import pytest

from nexus.models import Incident
from scripts import common
from scripts import compose_smoke as check
from tests.conftest import AP, APPROVER, DEMO, OP, OPERATOR, approve, detect, execute


@pytest.mark.parametrize("endpoint", ["unix:///var/run/docker.sock", "unix:///tmp/local.sock"])
def test_accepts_only_local_unix_docker_endpoints(endpoint):
    assert check.local_endpoint(endpoint) == endpoint


@pytest.mark.parametrize(
    "endpoint",
    [
        "tcp://127.0.0.1:2375",
        "tcp://production.invalid:2376",
        "ssh://host",
        "https://host",
        "unix://host/tmp/docker.sock",
        "unix:relative.sock",
        "unix:///tmp/x?remote=1",
        "unix:///tmp/x#fragment",
        "",
    ],
)
def test_remote_or_ambiguous_docker_targets_are_refused(endpoint):
    with pytest.raises(check.CheckError, match="RemoteDockerEndpointRefused"):
        check.local_endpoint(endpoint)


@pytest.mark.parametrize(
    "binding",
    [
        "0.0.0.0:48123",
        "[::]:48123",
        "localhost:48123",
        "127.0.0.1:0",
        "127.0.0.1:80",
        "127.0.0.1:65536",
        "127.0.0.1:48123\n0.0.0.0:48123",
        "127.0.0.1:123@host",
    ],
)
def test_unexpected_or_unsafe_published_bindings_are_refused(binding):
    with pytest.raises(check.CheckError):
        check.bound_port(binding)


def test_loopback_binding_parses_one_port():
    assert check.bound_port("127.0.0.1:48123\n") == 48123


def test_inherited_project_adapter_and_builder_settings_are_removed():
    env = check.clean_environment(
        {
            "PATH": "/tools",
            "DOCKER_CONFIG": "/local/config",
            "DOCKER_HOST": "ssh://host",
            "DOCKER_CONTEXT": "remote",
            "COMPOSE_FILE": "other.yaml",
            "COMPOSE_PROJECT_NAME": "live",
            "COMPOSE_BAKE": "true",
            "BUILDX_BUILDER": "remote",
            "BUILDKIT_HOST": "tcp://host",
            "SERVICENOW_MODE": "rest",
            "NEXUS_OPERATOR_TOKEN": "private",
            "DEMO_PORT": "8000",
        }
    )
    assert env == {
        "PATH": "/tools",
        "DOCKER_CONFIG": "/local/config",
        "COMPOSE_BAKE": "false",
        "NEXUS_SKIP_ENV_FILE": "true",
    }


def test_build_context_excludes_env_history_and_non_runtime_files(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    for file in ["Dockerfile", "requirements.txt", "compose.yaml", ".dockerignore", ".env"]:
        (root / file).write_text("fixture")
    for package in ["nexus", "demo_service"]:
        (root / package).mkdir()
        (root / package / "app.py").write_text("# source")
        (root / package / "secret.pem").write_text("private")
        (root / package / "__pycache__").mkdir()
        (root / package / "__pycache__/cached.py").write_text("# ignored")
    (root / "data").mkdir()
    (root / "data/nexus.db").write_text("history")
    (root / "nexus/web").mkdir()
    (root / "nexus/web/index.html").write_text("console")
    destination = tmp_path / "context"
    destination.mkdir()
    monkeypatch.setattr(check, "ROOT", root)
    check.stage_context(destination)
    files = {p.relative_to(destination).as_posix() for p in destination.rglob("*") if p.is_file()}
    assert files == {
        "Dockerfile",
        "requirements.txt",
        "compose.yaml",
        ".dockerignore",
        "nexus/app.py",
        "demo_service/app.py",
        "nexus/web/index.html",
    }


def test_missing_docker_is_blocked_without_any_runtime_command(tmp_path, monkeypatch):
    monkeypatch.setattr(check.shutil, "which", lambda *a, **k: None)
    monkeypatch.setattr(check, "execute", lambda *a, **k: pytest.fail("No runtime command allowed"))
    report = check.run(directory=tmp_path / "report")
    assert report["status"] == "blocked"
    assert report["preflight"]["reason"] == "DockerCLIUnavailable"
    assert report["runtime"] == "not_run" and report["cleanup"] == "not_needed"


def test_remote_docker_is_blocked_before_contacting_daemon(monkeypatch):
    monkeypatch.setattr(check.shutil, "which", lambda *a, **k: "/tools/docker")
    monkeypatch.setattr(check, "execute", lambda *a, **k: pytest.fail("Remote daemon must not run"))
    readiness, prefix = check.preflight({"DOCKER_HOST": "ssh://production.invalid"})
    assert readiness == {"status": "blocked", "reason": "RemoteDockerEndpointRefused"}
    assert prefix is None


@pytest.mark.parametrize("version", ["2.40.0", "v2.40.0", "5.1.2", "v5.1.2+desktop.1"])
def test_preflight_pins_local_context_and_checks_required_capabilities(monkeypatch, version):
    commands = []
    monkeypatch.setattr(check.shutil, "which", lambda *a, **k: "/tools/docker")

    def cli(command, env, timeout=20):
        commands.append(command)
        if "inspect" in command:
            assert command[-1] == "desktop-local"
            return 0, json.dumps([{"Endpoints": {"docker": {"Host": "unix:///tmp/local.sock"}}}])
        assert command[:3] == ["/tools/docker", "--host", "unix:///tmp/local.sock"]
        assert "DOCKER_CONTEXT" not in env and "DOCKER_HOST" not in env
        if "info" in command:
            return 0, "linux\n"
        if "version" in command:
            return 0, version + "\n"
        return 0, "--wait-timeout" if "up" in command else "--builder"

    monkeypatch.setattr(check, "execute", cli)
    readiness, prefix = check.preflight(
        {"DOCKER_CONTEXT": "desktop-local", "DOCKER_HOST": "ssh://ignored-host"}
    )
    assert readiness["status"] == "ready" and readiness["compose_version"] == version
    assert prefix[-1] == "unix:///tmp/local.sock" and len(commands) == 5


@pytest.mark.parametrize(
    "version,up_help,build_help,reason",
    [
        ("1.29.2", "--wait-timeout", "--builder", "ModernComposeRequired"),
        ("garbled", "--wait-timeout", "--builder", "ModernComposeRequired"),
        ("5.1.2", "--wait", "--builder", "ComposeWaitSupportRequired"),
        ("5.1.2", "--wait-timeout", "", "ComposeBuilderSelectionRequired"),
    ],
)
def test_preflight_refuses_legacy_or_missing_capabilities(
    monkeypatch, version, up_help, build_help, reason
):
    monkeypatch.setattr(check.shutil, "which", lambda *a, **k: "/tools/docker")

    def cli(command, env, timeout=20):
        if "info" in command:
            return 0, "linux"
        if "version" in command:
            return 0, version
        return 0, up_help if "up" in command else build_help

    monkeypatch.setattr(check, "execute", cli)
    readiness, prefix = check.preflight({"DOCKER_HOST": "unix:///tmp/local.sock"})
    assert readiness == {"status": "blocked", "reason": reason}
    assert prefix is None


def fake_lab(lab, monkeypatch, failure=None):
    calls = []
    credentials = iter([OPERATOR, APPROVER, DEMO])
    monkeypatch.setattr(check.secrets, "token_urlsafe", lambda size: next(credentials))
    prefix = ["/tools/docker", "--host", "unix:///tmp/local.sock"]
    monkeypatch.setattr(check, "preflight", lambda env: ({"status": "ready"}, prefix))
    monkeypatch.setattr(check, "stage_context", lambda destination: None)
    monkeypatch.setattr(check.httpx, "Client", lambda **kwargs: nullcontext(lab["api"]))

    def cli(command, env, timeout=20):
        calls.append(command)
        if "up" in command and failure == "interrupt":
            raise KeyboardInterrupt
        if "logs" in command and failure == "logs-interrupt":
            raise KeyboardInterrupt
        if failure and failure in command:
            return 1, "error containing " + env["NEXUS_OPERATOR_TOKEN"]
        if "port" in command:
            if failure == "binding":
                return 0, "0.0.0.0:48123"
            restarted = any("restart" in c for c in calls)
            if restarted and failure == "restart-binding":
                return 0, "0.0.0.0:48126"
            if restarted and failure == "restart-duplicate":
                return 0, "127.0.0.1:48126"
            return 0, {
                "nexus": "127.0.0.1:48126" if restarted else "127.0.0.1:48123",
                "demo": "127.0.0.1:48124",
                "inventory": "127.0.0.1:48125",
            }[command[-2]]
        if "scripts/demo.py" in command:
            incident = detect(lab, command[-1])
            approve(lab, incident)
            assert execute(lab, incident, dry_run=False).json()["incident"]["status"] == "resolved"
        return 0, "ok containing " + env["NEXUS_OPERATOR_TOKEN"]

    monkeypatch.setattr(check, "execute", cli)
    return calls


def test_success_requires_contract_scenarios_restart_and_cleanup(lab, tmp_path, monkeypatch):
    calls = fake_lab(lab, monkeypatch)
    urls = []

    def client(**kwargs):
        urls.append(kwargs["base_url"])
        return nullcontext(lab["api"])

    monkeypatch.setattr(check.httpx, "Client", client)
    report = check.run(directory=tmp_path / "report")
    assert urls == ["http://127.0.0.1:48123", "http://127.0.0.1:48126"]
    assert sum("port" in command for command in calls) == 6
    assert report["status"] == report["runtime"] == report["cleanup"] == "passed"
    assert len(report["history"]) == 2
    assert calls[-1][-5:] == ["down", "--volumes", "--remove-orphans", "--timeout", "10"]
    assert any("restart" in command for command in calls)
    assert all(report["project"] in c for c in calls if c[0] == "/tools/docker")
    assert (
        "nexus-check-" in report["project"]
        and "[REDACTED]" in (tmp_path / "report/image_build.log").read_text()
    )
    recovery = json.loads((tmp_path / "report/cleanup.json").read_text())
    assert set(recovery["services"]) == {"nexus", "demo", "inventory"}
    assert report["cleanup_command"][:3] == ["/tools/docker", "--host", "unix:///tmp/local.sock"]


@pytest.mark.parametrize("failure", ["up", "interrupt", "binding"])
def test_partial_start_or_interrupt_attempts_owned_cleanup(lab, tmp_path, monkeypatch, failure):
    calls = fake_lab(lab, monkeypatch, failure)
    report = check.run(directory=tmp_path / "report")
    assert report["status"] == "failed" and report["runtime"] == "failed"
    assert report["cleanup"] == "passed" and "down" in calls[-1]
    assert (tmp_path / "report/cleanup.json").exists()


@pytest.mark.parametrize("failure", ["restart-binding", "restart-duplicate"])
def test_restart_revalidates_bindings_and_cleans_up(lab, tmp_path, monkeypatch, failure):
    calls = fake_lab(lab, monkeypatch, failure)
    report = check.run(directory=tmp_path / "report")
    assert report["status"] == report["runtime"] == "failed"
    assert report["reason"] in {"UnexpectedPortBinding", "DuplicatePortBinding"}
    assert report["cleanup"] == "passed" and "down" in calls[-1]


def test_failed_cleanup_cannot_be_reported_as_a_pass(lab, tmp_path, monkeypatch):
    fake_lab(lab, monkeypatch, "down")
    report = check.run(directory=tmp_path / "report")
    assert report["runtime"] == "passed" and report["cleanup"] == "failed"
    assert report["status"] == "failed"
    assert json.loads((tmp_path / "report/container.json").read_text())["status"] == "failed"


def test_preflight_readiness_is_not_a_runtime_pass(lab, tmp_path, monkeypatch):
    calls = fake_lab(lab, monkeypatch)
    report = check.run(preflight_only=True, directory=tmp_path / "report")
    assert report["status"] == "ready" and report["runtime"] == "not_run"
    assert not calls


def test_interrupt_while_collecting_logs_still_attempts_cleanup(lab, tmp_path, monkeypatch):
    calls = fake_lab(lab, monkeypatch, "logs-interrupt")
    report = check.run(directory=tmp_path / "report")
    assert report["runtime"] == "passed" and report["status"] == "failed"
    assert report["reason"] == "Interrupted" and report["cleanup"] == "passed"
    assert "down" in calls[-1]


def test_build_failure_does_not_start_or_remove_application_resources(lab, tmp_path, monkeypatch):
    calls = fake_lab(lab, monkeypatch, "build")
    report = check.run(directory=tmp_path / "report")
    assert report["status"] == "failed" and report["cleanup"] == "not_needed"
    assert not any("up" in command or "down" in command for command in calls)


def test_console_contract_and_history_use_real_api_records(lab):
    metadata = check.inspect_console(lab["api"], OP, AP)
    assert metadata["database_schema"] == check.CURRENT_VERSION
    item = Incident(status="manual_review", diagnosis="Unresolved fixture", evidence=[])
    lab["engine"].store.save(item, "monitor", "incident_detected")
    with pytest.raises(check.CheckError, match="ScenarioOutcomesIncomplete"):
        check.history_snapshot(lab["api"], OP, 1)


def test_command_timeout_stops_its_owned_process(tmp_path):
    pidfile = tmp_path / "pid"
    code = "import os,time,sys; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(10)"
    with pytest.raises(subprocess.TimeoutExpired):
        check.execute([sys.executable, "-c", code, str(pidfile)], dict(os.environ), timeout=1)
    assert pidfile.exists()
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text()), 0)


def test_isolated_clients_skip_the_ordinary_env_file(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT", tmp_path)
    # This would raise while parsing if an isolated client read the ordinary file.
    (tmp_path / ".env").write_text("must not be parsed")
    monkeypatch.setenv("NEXUS_SKIP_ENV_FILE", "true")
    monkeypatch.setenv("NEXUS_OPERATOR_TOKEN", "isolated-fixture")
    assert common.environment()["NEXUS_OPERATOR_TOKEN"] == "isolated-fixture"


def test_normal_launcher_still_reads_env_and_respects_shell_overrides(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.delenv("NEXUS_SKIP_ENV_FILE", raising=False)
    (tmp_path / ".env").write_text("NEXUS_OPERATOR_TOKEN=file-fixture\nNEXUS_PORT=8123\n")
    monkeypatch.setenv("NEXUS_OPERATOR_TOKEN", "shell-fixture")
    monkeypatch.delenv("NEXUS_PORT", raising=False)
    values = common.environment()
    assert values["NEXUS_OPERATOR_TOKEN"] == "shell-fixture" and values["NEXUS_PORT"] == "8123"

import json
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient
from joserfc.jwk import RSAKey

from nexus.app import create_app
from nexus.config import OIDCSettings
from nexus.identity import actor_id, digest
from nexus.itsm import MockServiceNow
from nexus.migrations import CURRENT_VERSION
from nexus.store import Store
from tests.conftest import AP, DM, OP, command
from tests.oidc_provider import Provider


@pytest.fixture(scope="module")
def oidc_key():
    return RSAKey.generate_key(2048, {"kid": "fixture"})


@pytest.fixture
def sso(lab, tmp_path, oidc_key):
    provider = Provider(key=oidc_key)
    identity = OIDCSettings(
        issuer=provider.issuer,
        client_id="nexus",
        client_secret="client-" + "c" * 32,
        session_secret="session-" + "s" * 32,
        public_origin="https://nexus.example",
    )
    config = replace(
        lab["config"],
        profile="staging",
        auth_mode="oidc",
        oidc=identity,
        db_path=str(tmp_path / "sso.db"),
    )
    app = create_app(config, lab["gateway"], MockServiceNow(), httpx.MockTransport(provider.handle))
    with TestClient(app, base_url=identity.public_origin, follow_redirects=False) as api:
        yield {
            **lab,
            "api": api,
            "app": app,
            "config": config,
            "engine": app.state.engine,
            "provider": provider,
        }


def sign_in(sso, role="operator", **overrides):
    api = sso["api"]
    start = api.get("/auth/login")
    assert start.status_code == 302, start.text
    params = sso["provider"].authorize(start.headers["location"], role, **overrides)
    response = api.get("/auth/callback", params=params)
    return response


def headers(sso):
    session = sso["api"].get("/api/session").json()
    return {"Origin": sso["config"].oidc.public_origin, "X-Nexus-CSRF": session["csrf_token"]}


@pytest.mark.parametrize("role", ["operator", "approver"])
def test_real_client_code_pkce_verified_identity_and_private_cookies(sso, role):
    response = sign_in(sso, role)
    assert response.status_code == 303, response.text
    cookie = response.headers["set-cookie"]
    assert "__Host-nexus_session=" in cookie
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie
    session = sso["api"].get("/api/session")
    assert session.status_code == 200
    assert session.json()["role"] == role
    assert session.json()["actor"] == actor_id(sso["provider"].issuer, role + "-subject")
    assert session.headers["cache-control"] == "no-store"
    rows = [dict(r) for r in sso["engine"].store.db.execute("SELECT * FROM auth_sessions")]
    serialized = json.dumps(rows) + json.dumps(sso["engine"].store.audit())
    assert "fixture-access" not in serialized and "fixture-refresh" not in serialized
    assert sso["api"].cookies.get("__Host-nexus_session") not in serialized
    assert rows[0]["id"] != sso["api"].cookies.get("__Host-nexus_session")
    assert sso["api"].cookies.get("__Host-nexus_oidc") is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"nonce": "different-nonce"},
        {"iss": "https://other.example"},
        {"aud": "another-client"},
        {"exp": 1},
        {"nexus_roles": []},
        {"nexus_roles": ["nexus-operator", "nexus-approver"]},
        {"nexus_roles": "nexus-operator"},
        {"sub": ""},
    ],
)
def test_invalid_identity_claims_fail_closed(sso, overrides):
    response = sign_in(sso, **overrides)
    assert response.status_code == 401
    assert sso["api"].get("/api/session").status_code == 401
    assert sso["engine"].store.db.execute("SELECT count(*) FROM auth_sessions").fetchone()[0] == 0
    assert response.json()["detail"] == "Sign-in failed; start a new sign-in"


def test_state_is_required_and_callback_cannot_be_reused(sso):
    api = sso["api"]
    start = api.get("/auth/login")
    params = sso["provider"].authorize(start.headers["location"])
    assert api.get("/auth/callback", params={**params, "state": "wrong"}).status_code == 401
    assert sso["provider"].exchanges == 0
    assert api.get("/auth/callback", params=params).status_code == 401
    assert sign_in(sso).status_code == 303
    assert api.get("/auth/callback", params=params).status_code == 401


@pytest.mark.parametrize(
    "metadata",
    [
        {"issuer": "https://other.example"},
        {"token_endpoint": "https://other.example/token"},
        {"jwks_uri": "http://127.0.0.1/certs"},
        {"id_token_signing_alg_values_supported": ["HS256"]},
    ],
)
def test_discovery_endpoints_match_explicit_provider(sso, metadata):
    sso["provider"].metadata_overrides = metadata
    assert sso["api"].get("/auth/login").status_code == 503


@pytest.mark.parametrize("credential", [OP, AP, {"X-Nexus-Token": "unrecognized"}])
def test_oidc_never_falls_back_to_local_tokens(sso, credential):
    assert sso["api"].get("/api/session", headers=credential).status_code == 401


def test_cookie_mutations_need_csrf_and_exact_origin_and_logout_revokes(sso):
    api = sso["api"]
    assert sign_in(sso).status_code == 303
    confirmation = headers(sso)
    for supplied in [
        {},
        {
            "Origin": "https://evil.example",
            **{k: v for k, v in confirmation.items() if k != "Origin"},
        },
        {"Origin": "https://nexus.example"},
    ]:
        assert api.post("/api/scan", headers=supplied).status_code == 403
    assert api.post("/api/scan", headers=confirmation).status_code == 200
    old = api.cookies.get("__Host-nexus_session")
    assert api.post("/auth/logout", headers=confirmation).status_code == 303
    assert api.get("/api/session").status_code == 401
    api.cookies.set("__Host-nexus_session", old)
    assert api.get("/api/session").status_code == 401
    assert any(e["event"] == "session_ended" for e in sso["engine"].store.audit())


def test_session_rotation_expiry_and_policy_change(sso):
    assert sign_in(sso).status_code == 303
    first = sso["api"].cookies.get("__Host-nexus_session")
    assert sign_in(sso, "approver").status_code == 303
    store = sso["engine"].store
    assert store.db.execute("SELECT count(*) FROM auth_sessions").fetchone()[0] == 1
    assert sso["api"].cookies.get("__Host-nexus_session") != first
    identity = sso["app"].state.identity
    original = identity.config
    identity.config = replace(original, session_secret="rotated-" + "r" * 32)
    assert sso["api"].get("/api/session").status_code == 401
    identity.config = original
    assert sso["api"].get("/api/session").status_code == 200
    with store.db:
        store.db.execute("UPDATE auth_sessions SET expires_at=1")
    assert sso["api"].get("/api/session").status_code == 401


def incident(sso):
    assert sso["demo"].post("/faults/memory-pressure", headers=DM).status_code == 200
    assert sign_in(sso, "operator").status_code == 303
    api = sso["api"]
    assert api.post("/api/scan", headers=headers(sso)).json()["incident"] is None
    return api.post("/api/scan", headers=headers(sso)).json()["incident"]


def test_oidc_operator_approver_end_to_end_recovery_and_trace(sso):
    item = incident(sso)
    api = sso["api"]
    path = f"/api/incidents/{item['id']}"
    approval = {"plan_id": item["plan"]["id"]}
    assert api.post(path + "/approve", json=approval, headers=headers(sso)).status_code == 403
    assert sign_in(sso, "approver").status_code == 303
    assert api.post(path + "/approve", json=approval, headers=headers(sso)).status_code == 200
    assert (
        api.post(
            path + "/remediate", json=command(item, dry_run=False), headers=headers(sso)
        ).status_code
        == 403
    )
    assert sign_in(sso, "operator").status_code == 303
    assert api.post(path + "/remediate", json=command(item), headers=headers(sso)).json()["dry_run"]
    result = api.post(path + "/remediate", json=command(item, dry_run=False), headers=headers(sso))
    assert result.status_code == 200, result.text
    assert api.get(path).json()["status"] == "resolved"
    trace = api.get(path + "/verification").json()
    assert trace["valid"], trace
    assert trace["executions_checked"] == 1


def test_same_subject_cannot_self_approve_after_role_change(sso):
    item = incident(sso)
    api = sso["api"]
    path = f"/api/incidents/{item['id']}"
    assert sign_in(sso, "approver", subject="same-person").status_code == 303
    assert (
        api.post(
            path + "/approve", json={"plan_id": item["plan"]["id"]}, headers=headers(sso)
        ).status_code
        == 200
    )
    assert sign_in(sso, "operator", subject="same-person").status_code == 303
    result = api.post(path + "/remediate", json=command(item, dry_run=False), headers=headers(sso))
    assert result.status_code == 409
    assert "different principals" in result.text


def test_old_approval_requires_renewal_under_new_identity_policy(sso):
    item = incident(sso)
    engine = sso["engine"]
    from nexus.models import Approval

    stored = engine.store.get(item["id"])
    stored.approval = Approval(actor="local-approver", plan_id=stored.plan.id)
    stored.status = "approved"
    engine.store.save(stored, "fixture", "legacy_approval_fixture")
    response = sso["api"].post(
        f"/api/incidents/{item['id']}/remediate",
        json=command(item, dry_run=False),
        headers=headers(sso),
    )
    assert response.status_code == 409
    assert "Identity policy changed" in response.text


def test_session_persists_in_store_without_raw_cookie(sso):
    assert sign_in(sso).status_code == 303
    key = digest(sso["api"].cookies.get("__Host-nexus_session"))
    store = Store(sso["config"].db_path)
    try:
        assert store.schema_version == CURRENT_VERSION
        assert store.auth_session(key, sso["config"].oidc.session_binding, 0)["role"] == "operator"
    finally:
        store.close()


@pytest.mark.parametrize(
    "value",
    [
        "http://identity.example",
        "https://user:pass@identity.example",
        "https://id.example?x=1",
        "",
    ],
)
def test_config_rejects_unsafe_identity_urls(sso, value):
    with pytest.raises(ValueError):
        replace(sso["config"].oidc, issuer=value)


def test_local_mode_has_no_cookie_flow(lab):
    assert lab["api"].get("/auth/config").json()["mode"] == "local"
    assert lab["api"].get("/auth/login").status_code == 404


def test_public_config_never_exposes_credentials(sso):
    result = sso["api"].get("/auth/config")
    assert result.json() == {"mode": "oidc", "login": "/auth/login", "logout": "/auth/logout"}
    assert result.headers["referrer-policy"] == "no-referrer"


def test_signed_in_role_controls_execution_pause_and_resume(sso):
    api = sso["api"]
    assert sign_in(sso).status_code == 303
    change = {"paused": True, "expected_revision": 0, "reason": "Pause before identity review"}
    paused = api.post("/api/controls/execution", json=change, headers=headers(sso))
    assert paused.status_code == 200
    resume = {**change, "paused": False, "expected_revision": paused.json()["revision"]}
    assert api.post("/api/controls/execution", json=resume, headers=headers(sso)).status_code == 403
    assert sign_in(sso, "approver").status_code == 303
    assert api.post("/api/controls/execution", json=resume, headers=headers(sso)).status_code == 200


def test_failed_login_audit_cannot_leave_an_unaudited_session(sso, monkeypatch):
    store = sso["engine"].store
    original = store._event

    def fail_login(incident, actor, event, detail):
        if event == "session_started":
            raise RuntimeError("Fixture append failure")
        original(incident, actor, event, detail)

    monkeypatch.setattr(store, "_event", fail_login)
    assert sign_in(sso).status_code == 401
    assert store.db.execute("SELECT count(*) FROM auth_sessions").fetchone()[0] == 0


def test_http_is_explicit_and_loopback_only(sso):
    config = sso["config"].oidc
    with pytest.raises(ValueError):
        replace(config, public_origin="http://127.0.0.1:8200")
    assert replace(config, public_origin="http://127.0.0.1:8200", allow_http_loopback=True)
    with pytest.raises(ValueError):
        replace(config, public_origin="http://nexus.example", allow_http_loopback=True)


def test_secret_values_are_not_in_settings_representation(sso):
    config = sso["config"].oidc
    assert config.client_secret not in repr(config)
    assert config.session_secret not in repr(config)

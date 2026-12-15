"""One-click sign-in from Operations to Daybreak: synthetic accounts only.

Requests go through the real FastAPI app, its session middleware and its
public-path list, so the checks tested are the ones production runs.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core import dashboard_auth_vps as auth
from features import daybreak_sso

ADMIN = "operations_admin"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_USERNAME", ADMIN)
    monkeypatch.setenv("DASHBOARD_PASSWORD", "admin-password")
    monkeypatch.setenv("DASHBOARD_AUTH_SECRET", "session-secret")
    monkeypatch.setenv("DASHBOARD_COOKIE_SECURE", "false")
    monkeypatch.setenv("DAYBREAK_SITE_URL", "https://daybreak.example.test")
    monkeypatch.setattr(auth, "_refresh_dashboard_env_from_file", lambda: None)
    monkeypatch.setattr(auth, "_load_admin_credentials_override", lambda: None)
    audit = tmp_path / "sso_audit.jsonl"
    monkeypatch.setenv("DAYBREAK_SSO_AUDIT_FILE", str(audit))
    daybreak_sso._reset_for_tests()
    import main

    test_client = TestClient(main.app)
    test_client.audit = audit
    yield test_client
    daybreak_sso._reset_for_tests()


def as_admin(client):
    client.cookies.clear()
    client.cookies.set(auth.SESSION_COOKIE, auth.create_session_token(ADMIN, role="admin"))
    return client


def as_handler(client):
    client.cookies.clear()
    client.cookies.set(auth.SESSION_COOKIE, auth.create_session_token(
        "handler-one", role="handler", reference="Handler One", account_id="handler:handler-one"))
    return client


def start(client):
    return client.post("/api/integrations/daybreak/sso/start")


def redeem(client, code):
    client.cookies.clear()
    return client.post("/api/integrations/daybreak/sso/redeem", json={"code": code})


def audit_events(client):
    if not client.audit.exists():
        return []
    return [json.loads(line) for line in client.audit.read_text(encoding="utf-8").splitlines()]


def test_the_administrator_gets_a_code_daybreak_can_redeem_once(client):
    issued = start(as_admin(client))
    assert issued.status_code == 200
    payload = issued.json()
    assert payload["action"] == "https://daybreak.example.test/sso/operations"
    assert payload["expires_in"] == 60 and len(payload["code"]) >= 40
    first = redeem(client, payload["code"])
    assert first.status_code == 200
    assert first.json() == {"status": "ok", "aud": "daybreak", "subject": ADMIN, "role": "admin"}
    # One use: the same code again, from anyone, is refused.
    assert redeem(client, payload["code"]).status_code == 403


def test_redeem_needs_no_operations_session_but_start_does(client):
    client.cookies.clear()
    assert start(client).status_code == 401
    # The redeem path is public; an unknown code is simply refused, not a 401.
    assert redeem(client, "x" * 43).status_code == 403


def test_a_handler_cannot_start_a_daybreak_sign_in(client):
    response = start(as_handler(client))
    assert response.status_code == 403
    assert daybreak_sso._pending == {}
    assert audit_events(client) == []


@pytest.mark.parametrize("code", [None, "", "short", "x" * 300, 12345, ["list"]])
def test_malformed_codes_are_refused(client, code):
    client.cookies.clear()
    assert client.post("/api/integrations/daybreak/sso/redeem", json={"code": code}).status_code == 403


def test_a_code_expires_after_sixty_seconds(client, monkeypatch):
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(daybreak_sso.time, "time", lambda: clock["now"])
    code = start(as_admin(client)).json()["code"]
    clock["now"] += 61
    assert redeem(client, code).status_code == 403
    last = audit_events(client)[-1]
    assert last["event"] == "REFUSED" and last["reason"] == "expired"


def test_a_code_inside_its_minute_still_works(client, monkeypatch):
    clock = {"now": 2_000_000.0}
    monkeypatch.setattr(daybreak_sso.time, "time", lambda: clock["now"])
    code = start(as_admin(client)).json()["code"]
    clock["now"] += 59
    assert redeem(client, code).status_code == 200


def test_the_audit_records_who_and_when_and_never_the_code(client):
    code = start(as_admin(client)).json()["code"]
    assert redeem(client, code).status_code == 200
    assert redeem(client, code).status_code == 403
    events = audit_events(client)
    assert [e["event"] for e in events] == ["ISSUED", "REDEEMED", "REFUSED"]
    assert events[0]["actor"] == ADMIN and events[1]["actor"] == ADMIN
    assert code not in client.audit.read_text(encoding="utf-8")
    assert daybreak_sso._digest(code) not in client.audit.read_text(encoding="utf-8")


def test_no_code_is_issued_when_the_audit_cannot_be_written(client, monkeypatch):
    def refuse(event):
        raise OSError("disk full")

    monkeypatch.setattr(daybreak_sso, "_audit", refuse)
    assert start(as_admin(client)).status_code == 503
    assert daybreak_sso._pending == {}


def test_codes_are_kept_only_as_digests(client):
    code = start(as_admin(client)).json()["code"]
    assert code not in daybreak_sso._pending
    assert daybreak_sso._digest(code) in daybreak_sso._pending


def test_codes_are_bounded(client):
    as_admin(client)
    codes = [start(client).json()["code"] for _ in range(daybreak_sso._MAX_PENDING + 5)]
    assert len(daybreak_sso._pending) == daybreak_sso._MAX_PENDING
    # The newest still works; the oldest were dropped.
    assert redeem(client, codes[-1]).status_code == 200
    assert redeem(client, codes[0]).status_code == 403

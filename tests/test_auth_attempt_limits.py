"""Guessing a password is stopped by the server (11 Dec 2026).

Fifteen wrong sign-ins in a row against production each got a plain 401 in
about a second: nothing in the app or in nginx counted them. The self-service
password reset -- username plus the referrer's name, neither a secret -- was
just as open, and told a stranger which usernames exist. The admin re-check
answered anyone, with no username needed. Through the real routes:

    - sign-in: five wrong passwords for one account from one address, twenty
      from one address, thirty for one account from anywhere, per fifteen
      minutes; then 429 with Retry-After, and the password is not even tested;
    - a correct password still works below the limit, and clears its count;
    - the address is the one nginx saw (X-Real-IP), believed only when the
      request comes from the proxy, never from the open internet;
    - reset: five tries an hour per address and per account, and one message
      for an unknown username and a wrong referrer;
    - the admin re-check needs a signed-in session and is limited too.

Names and passwords are invented.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import dashboard_auth as auth
from core import dashboard_auth_vps as vps
from core.attempt_limiter import AUTH_LIMITER, AttemptLimiter, client_ip
from core.dashboard_auth_api import install_dashboard_auth

CHECKED = []


@pytest.fixture(autouse=True)
def signed_in_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "correct horse battery")
    monkeypatch.setenv("DASHBOARD_AUTH_SECRET", "test-secret-for-sessions")
    monkeypatch.setenv("OPERATIONS_DATA_DIR", str(tmp_path))

    def resolve(username, password):
        CHECKED.append(username)
        if (username, password) == ("handler1", "right-password"):
            return {"username": "handler1", "role": "handler", "reference": "Referrer One"}
        return None

    monkeypatch.setattr(auth, "resolve_operator_login", resolve)
    CHECKED.clear()
    AUTH_LIMITER.reset_all()
    yield
    AUTH_LIMITER.reset_all()


def client(peer="203.0.113.9"):
    app = FastAPI()
    install_dashboard_auth(app)
    return TestClient(app, client=(peer, 50000))


def login(c, username="handler1", password="wrong", **headers):
    return c.post("/auth/login", json={"username": username, "password": password}, headers=headers)


def test_five_wrong_passwords_then_429_without_testing_the_password():
    c = client()
    for _ in range(5):
        assert login(c).status_code == 401
    CHECKED.clear()
    blocked = login(c, password="right-password")
    assert blocked.status_code == 429
    assert 0 < int(blocked.headers["Retry-After"]) <= 900
    assert "Too many sign-in attempts" in blocked.json()["detail"]
    assert CHECKED == []


def test_a_correct_password_below_the_limit_signs_in_and_clears_the_count():
    c = client()
    for _ in range(4):
        login(c)
    ok = login(c, password="right-password")
    assert ok.status_code == 200 and auth.SESSION_COOKIE in ok.cookies
    for _ in range(4):
        assert login(c).status_code == 401


def test_other_accounts_from_the_same_address_stop_at_twenty():
    c = client()
    for n in range(20):
        assert login(c, username=f"guess{n}").status_code == 401
    assert login(c, username="handler1", password="right-password").status_code == 429


def test_one_account_from_many_addresses_stops_at_thirty():
    for n in range(30):
        assert login(client(f"198.51.100.{n + 1}")).status_code == 401
    assert login(client("198.51.100.250"), password="right-password").status_code == 429


def test_the_proxy_address_is_believed_only_from_the_proxy():
    behind_proxy = client("172.17.0.1")
    for _ in range(5):
        login(behind_proxy, **{"X-Real-IP": "203.0.113.50"})
    # Same client, different real address: not blocked by the first one's count.
    assert login(behind_proxy, password="right-password", **{"X-Real-IP": "203.0.113.51"}).status_code == 200
    # From the internet the header is ignored, so it cannot be used to dodge the count.
    direct = client("203.0.113.77")
    for n in range(5):
        login(direct, **{"X-Real-IP": f"10.0.0.{n}"})
    assert login(direct, password="right-password", **{"X-Real-IP": "10.0.0.99"}).status_code == 429


def test_client_ip_rules():
    class Req:
        def __init__(self, peer, headers):
            self.client = type("C", (), {"host": peer})()
            self.headers = headers

    assert client_ip(Req("203.0.113.1", {"x-real-ip": "192.0.2.4"})) == "203.0.113.1"
    assert client_ip(Req("127.0.0.1", {"x-real-ip": "198.51.100.7"})) == "198.51.100.7"
    assert client_ip(Req("172.18.0.1", {"x-forwarded-for": "192.0.2.66, 198.51.100.8"})) == "198.51.100.8"
    assert client_ip(Req("127.0.0.1", {})) == ""


def test_the_window_slides():
    now = [1000.0]
    limiter = AttemptLimiter({"k": (2, 60)}, clock=lambda: now[0])
    limiter.record([("k", "a")])
    limiter.record([("k", "a")])
    assert limiter.retry_after([("k", "a")]) == 60
    now[0] += 59
    assert limiter.retry_after([("k", "a")]) == 1
    now[0] += 1
    assert limiter.retry_after([("k", "a")]) == 0


def reset(c, username="handler1", reference="Wrong Person"):
    return c.post("/auth/reset-password", json={"username": username, "reference": reference,
                                                "new_password": "a-new-password"})


def test_reset_password_allows_five_tries_an_hour(monkeypatch):
    monkeypatch.setattr(auth, "handler_self_reset_password", lambda u, r, p: vps.RESET_NO_MATCH)
    c = client()
    for _ in range(5):
        assert reset(c).status_code == 400
    blocked = reset(c, reference="Referrer One")
    assert blocked.status_code == 429 and "Too many password reset attempts" in blocked.json()["detail"]


def test_reset_password_gives_one_answer_for_unknown_user_and_wrong_referrer(monkeypatch):
    monkeypatch.setattr(vps, "_handler_accounts", lambda: {
        "handler1": {"username": "handler1", "reference": "Referrer One", "password": "x"}})
    changed = []
    monkeypatch.setattr(vps, "admin_set_handler_password", lambda u, p: changed.append(u))
    unknown = vps.handler_self_reset_password("nobody", "Referrer One", "a-new-password")
    wrong = vps.handler_self_reset_password("handler1", "Someone Else", "a-new-password")
    assert unknown == wrong == vps.RESET_NO_MATCH and changed == []
    assert vps.handler_self_reset_password("handler1", "Referrer One", "a-new-password") is None
    assert changed == ["handler1"]


def test_admin_recheck_needs_a_session_and_is_limited():
    c = client()
    assert c.post("/auth/verify-admin", json={"password": "correct horse battery"}).status_code == 401
    c.cookies.set(auth.SESSION_COOKIE, auth.create_session_token("handler1", role="handler"))
    for _ in range(10):
        assert c.post("/auth/verify-admin", json={"password": "nope"}).status_code == 401
    assert c.post("/auth/verify-admin", json={"password": "correct horse battery"}).status_code == 429


def test_admin_recheck_still_verifies_the_right_password():
    c = client()
    c.cookies.set(auth.SESSION_COOKIE, auth.create_session_token("admin", role="admin"))
    assert c.post("/auth/verify-admin", json={"password": "correct horse battery"}).json() == {
        "status": "ok", "verified": True}

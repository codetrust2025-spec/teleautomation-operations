"""Every response carries the security headers (11 Dec 2026).

Production sent none: no HSTS, nosniff, framing rule or referrer policy. The
nginx template names some of them, the running proxy did not send them, so the
app sets them itself. Checked on the real application object, so a 401 from
the auth gate, a 404 and a public route all count, and a header a route sets
itself is left alone.
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from core.security_headers import ENFORCED_CSP, REPORT_ONLY_CSP, SecurityHeadersMiddleware

EXPECTED = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "strict-origin-when-cross-origin",
    "content-security-policy": ENFORCED_CSP,
    "content-security-policy-report-only": REPORT_ONLY_CSP,
}


def small_app(peer="127.0.0.1"):
    app = FastAPI()

    @app.get("/plain")
    def plain():
        return {"ok": True}

    @app.get("/own-policy")
    def own_policy():
        return HTMLResponse("<p>x</p>", headers={"Referrer-Policy": "no-referrer"})

    app.add_middleware(SecurityHeadersMiddleware)
    return TestClient(app, client=(peer, 50000))


def assert_headers(response):
    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, name
    assert "camera=()" in response.headers["permissions-policy"]


def test_ordinary_responses_and_404s_carry_them():
    c = small_app()
    assert_headers(c.get("/plain"))
    assert_headers(c.get("/missing"))


def test_a_header_the_route_sets_is_kept():
    response = small_app().get("/own-policy")
    assert response.headers.get_list("referrer-policy") == ["no-referrer"]


def test_hsts_only_over_https_from_the_proxy():
    behind = small_app("127.0.0.1")
    assert behind.get("/plain", headers={"X-Forwarded-Proto": "https"}).headers["strict-transport-security"] == "max-age=31536000"
    assert "strict-transport-security" not in behind.get("/plain").headers
    spoofed = small_app("203.0.113.5")
    assert "strict-transport-security" not in spoofed.get("/plain", headers={"X-Forwarded-Proto": "https"}).headers


def test_the_enforced_policy_cannot_block_the_pages_own_resources():
    """Only framing, plugins and <base> are enforced; the rest reports."""
    assert ENFORCED_CSP == "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
    assert "script-src 'self'" in REPORT_ONLY_CSP


def test_the_real_app_sends_them_even_on_the_auth_gates_401(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "correct horse battery")
    monkeypatch.setenv("OPERATIONS_DATA_DIR", str(tmp_path))
    import main

    c = TestClient(main.app)
    refused = c.get("/candidates/stats")
    assert refused.status_code == 401
    assert_headers(refused)
    assert_headers(c.get("/public/slots/does-not-exist"))
    # Outermost: added after compression, so it wraps everything.
    assert main.app.user_middleware[0].cls is SecurityHeadersMiddleware

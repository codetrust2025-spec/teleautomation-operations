"""Security headers on every response the app sends.

Production served none (11 Dec 2026): no HSTS, no nosniff, no framing rule,
no referrer policy. The nginx template in the Marketing repository names some
of them for this host, but the running proxy did not send them, so they are
set here, where every deploy carries them whatever the proxy does. A header a
route sets itself (the Gmail reconnect page's `Referrer-Policy: no-referrer`)
is left as it is.

The content policy is in two parts. What is enforced cannot break a page: no
framing, no plugins, no <base> rewriting. The full policy -- scripts, styles,
images, connections, workers only from this site -- is sent as Report-Only, so
a browser that would block something says so in its console and blocks
nothing; it can be enforced once production has shown it silent.
"""

from __future__ import annotations

from core.attempt_limiter import _trusted_proxy

ENFORCED_CSP = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"

REPORT_ONLY_CSP = "; ".join((
    "default-src 'self'",
    "script-src 'self'",
    # React sets style attributes, and server pages carry a <style> block.
    "style-src 'self' 'unsafe-inline'",
    # Previews of uploaded screenshots and PDFs are blob: and data: URLs.
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "worker-src 'self' blob:",
    "frame-src 'self' blob:",
    "media-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))

HSTS = "max-age=31536000"

_BASE_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    # Nothing frames these pages; the apex vhost already sends DENY.
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    # Uploads use the file picker, which these do not affect.
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
    (b"content-security-policy", ENFORCED_CSP.encode()),
    (b"content-security-policy-report-only", REPORT_ONLY_CSP.encode()),
)


def _arrived_over_https(scope) -> bool:
    if scope.get("scheme") == "https":
        return True
    peer = (scope.get("client") or ("",))[0] or ""
    if not _trusted_proxy(peer):
        return False
    for name, value in scope.get("headers") or ():
        if name == b"x-forwarded-proto":
            return value.decode("latin-1").split(",")[-1].strip().lower() == "https"
    return False


class SecurityHeadersMiddleware:
    """Pure ASGI, so streamed and server-sent responses pass through unchanged."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        extra = list(_BASE_HEADERS)
        # Only over HTTPS: a browser ignores it on plain HTTP anyway, and a
        # local http:// run must never be told to insist on HTTPS.
        if _arrived_over_https(scope):
            extra.append((b"strict-transport-security", HSTS.encode()))

        async def send_with_headers(message):
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {name.lower() for name, _ in headers}
                headers.extend((name, value) for name, value in extra if name not in present)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)

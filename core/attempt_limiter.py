"""Counting failed attempts, so a guessing loop is stopped by the server.

Production had no limit anywhere on the way to a password check: fifteen wrong
sign-ins in a row from one address each got an ordinary 401 (11 Dec 2026), and
nginx adds none. The limits live here, in the app, so they hold whatever the
proxy in front does.

Counts are kept in memory. The API runs as one uvicorn worker (Dockerfile), so
every attempt passes through this process; a restart clears the counts, which
only ever lets someone try again sooner, never locks anyone out for longer.
"""

from __future__ import annotations

import ipaddress
import math
import threading
import time
from collections import OrderedDict, deque
from typing import Iterable

# Keys kept at most. The oldest are dropped first; a flood of new addresses
# cannot grow the process without bound.
_MAX_KEYS = 20000


class AttemptLimiter:
    """Sliding-window failure counts per key.

    `rules` maps a key's kind (its first element) to (limit, window_seconds):
    once a key holds `limit` failures inside the window it is blocked until the
    oldest of them leaves the window.
    """

    def __init__(self, rules: dict[str, tuple[int, int]], *, clock=time.monotonic) -> None:
        self._rules = dict(rules)
        self._clock = clock
        self._hits: OrderedDict[tuple, deque] = OrderedDict()
        self._lock = threading.Lock()

    def _rule(self, key: tuple) -> tuple[int, int]:
        return self._rules[key[0]]

    def _live(self, key: tuple, now: float) -> deque | None:
        hits = self._hits.get(key)
        if hits is None:
            return None
        _limit, window = self._rule(key)
        while hits and hits[0] <= now - window:
            hits.popleft()
        if not hits:
            del self._hits[key]
            return None
        return hits

    def retry_after(self, keys: Iterable[tuple]) -> int:
        """Seconds until every key is allowed again; 0 when none is blocked."""
        now = self._clock()
        wait = 0.0
        with self._lock:
            for key in keys:
                if key is None:
                    continue
                hits = self._live(key, now)
                limit, window = self._rule(key)
                if hits is not None and len(hits) >= limit:
                    wait = max(wait, hits[len(hits) - limit] + window - now)
        return int(math.ceil(wait)) if wait > 0 else 0

    def record(self, keys: Iterable[tuple]) -> None:
        now = self._clock()
        with self._lock:
            for key in keys:
                if key is None:
                    continue
                self._rule(key)  # an unknown kind is a programming error
                hits = self._live(key, now)
                if hits is None:
                    hits = self._hits[key] = deque()
                hits.append(now)
                self._hits.move_to_end(key)
            while len(self._hits) > _MAX_KEYS:
                self._hits.popitem(last=False)

    def clear(self, keys: Iterable[tuple]) -> None:
        with self._lock:
            for key in keys:
                if key is not None:
                    self._hits.pop(key, None)

    def reset_all(self) -> None:
        """Tests only."""
        with self._lock:
            self._hits.clear()


# Where nginx and Docker reach the app from. Listed rather than `is_private`,
# which also counts documentation and other reserved ranges as private.
_PROXY_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7",
))


def _trusted_proxy(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return any(addr in net for net in _PROXY_NETWORKS)


def client_ip(request) -> str:
    """The address the request came from, as the proxy in front saw it.

    nginx reaches the container from the host (127.0.0.1:8210 into Docker), so
    every request arrives from a private address. Only then is the proxy's own
    word trusted: X-Real-IP, which nginx sets, or else the last
    X-Forwarded-For hop, which nginx appends. A request that reaches the app
    directly from a public address is keyed by that address, whatever headers
    it sends. "" when no address can be told apart from the proxy's.
    """
    peer = getattr(getattr(request, "client", None), "host", "") or ""
    if peer and not _trusted_proxy(peer):
        return peer
    headers = request.headers
    real = (headers.get("x-real-ip") or "").strip()
    if real:
        return real
    forwarded = [part.strip() for part in (headers.get("x-forwarded-for") or "").split(",") if part.strip()]
    if forwarded:
        return forwarded[-1]
    # Straight to the container with no proxy headers (a health check, a test
    # client): no address to key by. Address limits are skipped, never shared.
    return ""


def minutes_text(seconds: int) -> str:
    minutes = max(1, int(math.ceil(seconds / 60)))
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


# Sign-in: five wrong passwords for one account from one address, twenty from
# one address across accounts, thirty for one account from anywhere -- each in
# fifteen minutes. A correct password clears the address+account count.
# Password reset: five tries an hour per address and per account, counted
# whether or not they succeed. Admin re-check: ten wrong per signed-in user or
# address in fifteen minutes. Booking phone check: ten wrong per address and
# per candidate in fifteen minutes.
AUTH_LIMITER = AttemptLimiter({
    "login-ip-user": (5, 900),
    "login-ip": (20, 900),
    "login-user": (30, 900),
    "reset-ip": (5, 3600),
    "reset-user": (5, 3600),
    "admin-check": (10, 900),
    "phone-ip": (10, 900),
    "phone-candidate": (10, 900),
})

"""One-click sign-in from Operations to Daybreak for the Operations administrator.

The administrator already signed in to Operations. "Open Daybreak" asks this
module for a one-time code and posts it, in the browser, to Daybreak's
`/sso/operations`. Daybreak sends the code back here, server to server, to
`/api/integrations/daybreak/sso/redeem`; only an answer from this service
signs anyone in to Daybreak, and only as Daybreak's administrator.

What keeps it safe:
  - Only the payroll administrator (the Operations role "admin") can ask for
    a code. Handlers keep signing in to Daybreak on their own, if at all.
  - A code is 256 random bits, kept here only as its SHA-256, good for 60
    seconds and for one use: redeeming it removes it, whatever the outcome.
  - No new secret exists anywhere. Daybreak trusts this service's own HTTPS
    answer, from the one address its code names.
  - Daybreak's password sign-in is untouched; this is a second way in.
  - Every code issued and every redemption, refused or not, is appended to an
    audit log. A code is never written there, only who and when.

Codes live in this process. Operations runs one uvicorn worker, so the process
that issued a code is the one that redeems it; a restart forgets them, which
costs at most a second click.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any

from core.config import DATA_DIR

CODE_TTL_SECONDS = 60
AUDIENCE = "daybreak"
_MAX_PENDING = 50
_CODE_BYTES = 32

_lock = threading.Lock()
_pending: dict[str, dict[str, Any]] = {}


class SsoUnavailable(RuntimeError):
    """The audit log could not be written, so no code was issued."""


def _audit_path() -> str:
    return os.environ.get("DAYBREAK_SSO_AUDIT_FILE", os.path.join(DATA_DIR, "daybreak", "sso_audit.jsonl"))


def _audit(event: dict[str, Any]) -> None:
    entry = {"at": datetime.now(timezone.utc).isoformat(), **event}
    path = _audit_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _prune(now: float) -> None:
    for key in [key for key, row in _pending.items() if row["expires"] <= now]:
        _pending.pop(key, None)


def issue_code(username: str, *, now: float | None = None) -> dict[str, Any]:
    """A fresh one-time code for this administrator. The caller has checked the role."""
    user = str(username or "").strip()
    if not user:
        raise ValueError("A signed-in administrator is required.")
    moment = time.time() if now is None else now
    code = secrets.token_urlsafe(_CODE_BYTES)
    try:
        _audit({"event": "ISSUED", "actor": user, "expires_in": CODE_TTL_SECONDS})
    except OSError as exc:
        raise SsoUnavailable("The sign-in could not be recorded, so it was not started. Try again.") from exc
    with _lock:
        _prune(moment)
        if len(_pending) >= _MAX_PENDING:
            oldest = min(_pending, key=lambda key: _pending[key]["expires"])
            _pending.pop(oldest, None)
        _pending[_digest(code)] = {"subject": user, "expires": moment + CODE_TTL_SECONDS}
    return {"code": code, "expires_in": CODE_TTL_SECONDS}


def redeem_code(code: Any, *, now: float | None = None) -> dict[str, Any] | None:
    """The administrator a code was issued to, once; None for anything else."""
    text = str(code or "").strip()
    moment = time.time() if now is None else now
    row = None
    if 20 <= len(text) <= 128:
        with _lock:
            row = _pending.pop(_digest(text), None)
            _prune(moment)
    if row is None or row["expires"] <= moment:
        reason = "unknown or used" if row is None else "expired"
        try:
            _audit({"event": "REFUSED", "reason": reason})
        except OSError:
            pass
        return None
    try:
        _audit({"event": "REDEEMED", "actor": row["subject"]})
    except OSError:
        # Refuse rather than sign someone in without a record of it.
        return None
    return {"aud": AUDIENCE, "subject": row["subject"], "role": "admin"}


def _reset_for_tests() -> None:
    with _lock:
        _pending.clear()

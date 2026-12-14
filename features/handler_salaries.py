"""Read fixed monthly handler salaries from protected runtime configuration.

The salary store lives under ``DATA_DIR`` and is operational data, not source.
Every write -- an edit, a removal, or the ``end_salary`` correction -- is
backed up and audited first; see ``_apply_change``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from core.config import DATA_DIR


_FILE = os.path.join(DATA_DIR, "handler_salaries.json")
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def _month_index(value: object) -> int | None:
    """Return a sortable month index for ``YYYY-MM``, or ``None``."""
    match = _MONTH_RE.fullmatch(str(value or "").strip())
    if not match:
        return None
    year, month = (int(part) for part in match.groups())
    if not 1 <= month <= 12:
        return None
    return year * 12 + month - 1


def _coerce_salary(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _generic_admin_reference_keys() -> set[str]:
    """Names/usernames for non-employee Operations administrator accounts."""
    try:
        from core import dashboard_auth_vps as auth

        return {
            str(value).strip().casefold()
            for row in auth.audit_operator_accounts().get("users", [])
            if str(row.get("role") or "").casefold() == "admin"
            for value in (row.get("name"), row.get("username"))
            if str(value or "").strip()
        }
    except Exception:
        # The standard Operations admin identity must still fail closed if the
        # credential inventory is temporarily unavailable.
        return {"operations admin", "operations_admin"}


def _load_records() -> list[tuple[str, dict]]:
    """Load supported salary-store shapes and fail closed on invalid data."""
    try:
        with open(_FILE, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []

    salaries = payload.get("salaries", {}) if isinstance(payload, dict) else {}
    if isinstance(salaries, dict):
        return [
            (str(key or "").strip(), record)
            for key, record in salaries.items()
            if isinstance(record, dict)
        ]
    if isinstance(salaries, list):
        return [
            (str(record.get("reference") or "").strip(), record)
            for record in salaries
            if isinstance(record, dict)
        ]
    return []


def store_available() -> bool:
    """Is the salary store actually readable?

    `_load_records()` returns an empty list for both "nobody is on a salary"
    and "the configuration file is missing". Those mean opposite things to a
    payable balance, so accounting callers must distinguish them here.
    """
    try:
        with open(_FILE, encoding="utf-8") as handle:
            return isinstance(json.load(handle), dict)
    except (OSError, json.JSONDecodeError):
        return False


def salary_owed_by_handler(month: str | None = None) -> dict[str, dict]:
    """Return fixed salary owed per handler for one month or all active months.

    ``month`` accepts ``YYYY-MM``. When omitted, the result covers every active
    month through the current UTC month (or the configured end month). Invalid
    records are ignored so malformed runtime configuration cannot create a
    financial obligation.
    """
    requested_index: int | None = None
    if month and month != "all":
        requested_index = _month_index(month)
        if requested_index is None:
            return {}

    current_index = _month_index(datetime.now(timezone.utc).strftime("%Y-%m"))
    if current_index is None:  # pragma: no cover - defensive only
        return {}

    result: dict[str, dict] = {}
    admin_references = _generic_admin_reference_keys()
    for store_key, record in _load_records():
        reference = str(record.get("reference") or store_key).strip()
        key = reference.lower()
        monthly_salary = _coerce_salary(record.get("monthly_salary"))
        active_from = str(record.get("active_from") or "").strip()
        active_until = str(record.get("active_until") or "").strip()
        start_index = _month_index(active_from)
        end_index = _month_index(active_until) if active_until else None

        if not key or key.casefold() in admin_references or not monthly_salary or start_index is None:
            continue
        if end_index is not None and end_index < start_index:
            continue

        if requested_index is not None:
            months_owed = int(
                requested_index >= start_index
                and (end_index is None or requested_index <= end_index)
            )
        else:
            effective_end = min(end_index, current_index) if end_index is not None else current_index
            months_owed = max(0, effective_end - start_index + 1)

        if not months_owed:
            continue
        result[key] = {
            "name": reference,
            "reference": reference,
            "monthly_salary": monthly_salary,
            "months_owed": months_owed,
            "owed": monthly_salary * months_owed,
            "active_from": active_from,
            "active_until": active_until or None,
        }
    return result


def list_salaries() -> list[dict]:
    return [dict(record, reference=record.get("reference") or key) for key, record in _load_records()]


def total_salary_owed(month: str | None = None) -> int:
    return sum(int(row.get("owed") or 0) for row in salary_owed_by_handler(month).values())


# ── Writes: one at a time, backed up, audited ───────────────────────────────
#
# Every change to the salary store goes through ``_apply_change``:
#
#   1. under a lock held across threads and processes, the store must be
#      readable -- a missing or damaged store is never overwritten, because a
#      write would replace every record with only the one being changed;
#   2. the whole store is copied to a private, timestamped backup;
#   3. an audit entry -- before, after, who, why, the backup and its sha256 --
#      is appended and fsynced. Entries form a hash chain: each carries the
#      sha256 of the line before it, so a removed or edited line shows;
#   4. only then is the store rewritten (atomically), read back and compared
#      with the audited ``after``;
#   5. an outcome entry records APPLIED, or NOT_APPLIED with the store
#      restored from the backup.
#
# If the backup or the audit cannot be written, nothing is changed.
# ``verify_salary_audit`` checks the chain, every backup, every outcome, and
# that each audited record still matches its last applied change.

_THREAD_LOCK = threading.Lock()
MIN_REASON_LENGTH = 10
_GENESIS = "0" * 64


class SalaryCorrectionError(ValueError):
    """A change that cannot be applied as asked; the message says why."""


class SalaryAuditUnavailable(RuntimeError):
    """The store, backup or audit could not be used, so nothing was changed."""


def _audit_file() -> str:
    return os.environ.get(
        "HANDLER_SALARY_AUDIT_FILE",
        os.path.join(os.path.dirname(_FILE), "handler_salary_audit.jsonl"),
    )


def _backup_dir() -> str:
    return os.environ.get(
        "HANDLER_SALARY_BACKUP_DIR",
        os.path.join(os.path.dirname(_FILE), "handler_salary_backups"),
    )


@contextmanager
def _store_transaction():
    """One writer at a time, across threads and processes."""
    directory = os.path.dirname(_FILE) or "."
    os.makedirs(directory, exist_ok=True)
    with _THREAD_LOCK, open(_FILE + ".lock", "a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            if not lock.read(1):
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def _sha256_file(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def _line_sha256(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _write_private(path: str, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically, readable by the owner only."""
    temporary = f"{path}.{secrets.token_hex(4)}.tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def _save_records(rows: list[dict]) -> None:
    payload = {
        "salaries": {
            str(row.get("reference") or "").strip().lower(): row
            for row in rows
            if str(row.get("reference") or "").strip()
        }
    }
    _write_private(_FILE, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))


def _public(record: dict | None) -> dict | None:
    if record is None:
        return None
    return {
        "reference": str(record.get("reference") or ""),
        "monthly_salary": _coerce_salary(record.get("monthly_salary")),
        "active_from": str(record.get("active_from") or ""),
        "active_until": str(record.get("active_until") or ""),
    }


def public_salaries() -> list[dict]:
    """Salary records without their change history (that is in the audit)."""
    return [_public(row) for row in list_salaries()]


def _find(rows: list[dict], reference: str) -> dict | None:
    wanted = str(reference or "").strip().casefold()
    return next((row for row in rows if str(row.get("reference") or "").strip().casefold() == wanted), None)


def _month_from_index(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _audit_lines() -> list[str]:
    """Raw audit lines; a missing log is empty, an unreadable one raises."""
    try:
        with open(_audit_file(), encoding="utf-8") as handle:
            return [line.rstrip("\n") for line in handle if line.strip()]
    except FileNotFoundError:
        return []


def _append_audit(entry: dict) -> dict:
    lines = _audit_lines()
    chained = {**entry, "prev_sha256": _line_sha256(lines[-1]) if lines else _GENESIS}
    line = json.dumps(chained, ensure_ascii=False, sort_keys=True)
    os.makedirs(os.path.dirname(_audit_file()) or ".", mode=0o700, exist_ok=True)
    fd = os.open(_audit_file(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return chained


def _require_writable_store() -> None:
    """A store that exists must parse; a damaged one is never overwritten."""
    if os.path.exists(_FILE) and not store_available():
        raise SalaryAuditUnavailable("The salary store cannot be read; nothing was changed.")


def _apply_change(
    *,
    action: str,
    reference: str,
    actor: str,
    reason: str,
    before: dict | None,
    after: dict | None,
    rows_after: list[dict],
    now: datetime | None = None,
    extra: dict | None = None,
    audit_id: str | None = None,
) -> dict:
    """Back up, audit, write, verify, record the outcome. Caller holds the lock."""
    moment = now or datetime.now(timezone.utc)
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    audit_id = audit_id or _new_audit_id(moment)
    try:
        backup_name = backup_sha256 = None
        if os.path.exists(_FILE):
            os.makedirs(_backup_dir(), mode=0o700, exist_ok=True)
            backup_name = f"handler_salaries.{stamp}.{audit_id}.json"
            with open(_FILE, "rb") as handle:
                original = handle.read()
            _write_private(os.path.join(_backup_dir(), backup_name), original)
            backup_sha256 = _sha256_file(os.path.join(_backup_dir(), backup_name))
            if backup_sha256 != hashlib.sha256(original).hexdigest():
                raise OSError("backup does not match the store")
        entry = _append_audit({
            "id": audit_id,
            "at": moment.isoformat(),
            "action": action,
            "actor": str(actor or "").strip()[:120] or "admin",
            "reference": str(reference or "").strip(),
            "reason": " ".join(str(reason or "").split())[:500],
            "before": before,
            "after": after,
            "backup_file": backup_name,
            "backup_sha256": backup_sha256,
            "records_changed": ["handler_salaries"],
            "payouts_or_ledger_changed": False,
            **(extra or {}),
        })
    except OSError as exc:
        raise SalaryAuditUnavailable("The backup or audit could not be written; nothing was changed.") from exc

    applied = False
    try:
        _save_records(rows_after)
        applied = _public(_find(list_salaries(), reference)) == after
    except OSError:
        applied = False
    if not applied and backup_name:
        try:  # put back exactly what was there
            with open(os.path.join(_backup_dir(), backup_name), "rb") as handle:
                _write_private(_FILE, handle.read())
        except OSError:
            pass
    store_sha256 = _sha256_file(_FILE) if os.path.exists(_FILE) else None
    try:
        _append_audit({
            "id": f"{audit_id}.outcome",
            "of": audit_id,
            "at": datetime.now(timezone.utc).isoformat(),
            "action": "APPLIED" if applied else "NOT_APPLIED",
            "reference": entry["reference"],
            "store_sha256_after": store_sha256,
        })
    except OSError:
        # The change itself is audited; verify_salary_audit reports the
        # missing outcome and checks the record against ``after``.
        pass
    if not applied:
        raise SalaryAuditUnavailable("The salary store could not be written; nothing was changed.")
    return {**entry, "outcome": "APPLIED", "store_sha256_after": store_sha256}


def _new_audit_id(moment: datetime) -> str:
    return f"salary_{moment.strftime('%Y%m%dT%H%M%SZ')}_{secrets.token_hex(4)}"


def _corrected_end(record: dict | None) -> tuple[str, str] | None:
    """The end month and audit id of the record's latest audited END_SALARY."""
    for item in reversed(list((record or {}).get("history") or [])):
        if isinstance(item, dict) and item.get("change") == "END_SALARY":
            return str(item.get("after_active_until") or record.get("active_until") or ""), str(item.get("audit_id") or "")
    return None


def set_salary(
    reference: str,
    monthly_salary: int,
    active_from: str,
    active_until: str = "",
    *,
    actor: str = "admin",
    reason: str = "",
    now: datetime | None = None,
) -> dict:
    name = str(reference or "").strip()
    salary = _coerce_salary(monthly_salary)
    if name.casefold() in _generic_admin_reference_keys():
        raise ValueError("Generic Operations admin accounts are not eligible for handler salary")
    if not name or not salary or _month_index(active_from) is None:
        raise ValueError("Reference, positive monthly salary, and valid active_from month are required")
    if active_until and _month_index(active_until) is None:
        raise ValueError("active_until must be YYYY-MM")
    with _store_transaction():
        _require_writable_store()
        rows = list_salaries()
        existing = _find(rows, name)
        corrected = _corrected_end(existing)
        if corrected:
            end, audit_id = corrected
            new_end = _month_index(active_until) if active_until else None
            if new_end is None or new_end > (_month_index(end) or -1):
                raise SalaryCorrectionError(
                    f"This salary was ended at {end} by audited correction {audit_id}; "
                    "an edit cannot reopen it or move its end later."
                )
        record = {
            "reference": name,
            "monthly_salary": salary,
            "active_from": active_from,
            "active_until": active_until or "",
        }
        # A correction's history stays with the record through later edits.
        if existing and existing.get("history"):
            record["history"] = list(existing["history"])
        _apply_change(
            action="SET_SALARY", reference=name, actor=actor,
            reason=reason or ("Salary updated" if existing else "Salary added"),
            before=_public(existing), after=_public(record),
            rows_after=[row for row in rows if row is not existing] + [record], now=now,
        )
        return record


def delete_salary(reference: str, *, actor: str = "admin", reason: str = "", now: datetime | None = None) -> bool:
    with _store_transaction():
        _require_writable_store()
        rows = list_salaries()
        existing = _find(rows, reference)
        if existing is None:
            return False
        _apply_change(
            action="DELETE_SALARY", reference=existing.get("reference") or reference, actor=actor,
            reason=reason or "Salary removed", before=_public(existing), after=None,
            rows_after=[row for row in rows if row is not existing], now=now,
        )
        return True


def salary_audit_events(reference: str | None = None, limit: int = 200) -> list[dict]:
    """Changes newest first, each with its recorded ``outcome`` (or ``None``)."""
    try:
        lines = _audit_lines()
    except OSError:
        return []
    changes: list[dict] = []
    outcomes: dict[str, str] = {}
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("of"):
            outcomes[str(entry["of"])] = str(entry.get("action") or "")
        else:
            changes.append(entry)
    wanted = str(reference or "").strip().casefold()
    events = [
        {**entry, "outcome": outcomes.get(str(entry.get("id")))}
        for entry in reversed(changes)
        if not wanted or str(entry.get("reference") or "").casefold() == wanted
    ]
    return events[:limit]


def verify_salary_audit() -> dict:
    """Check the audit chain, every backup, every outcome, and the records.

    Read-only. ``ok`` is true only when every line chains to the one before,
    every change has an outcome, every backup is present with its recorded
    sha256, and every audited record still matches its last applied change.
    """
    problems: list[str] = []
    try:
        lines = _audit_lines()
    except OSError:
        return {"ok": False, "changes": 0, "problems": ["The audit log cannot be read."], "references_checked": []}
    previous = _GENESIS
    changes: list[dict] = []
    outcomes: dict[str, dict] = {}
    for number, line in enumerate(lines, 1):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            entry = None
        if not isinstance(entry, dict):
            problems.append(f"Line {number} is not an audit entry.")
        elif entry.get("prev_sha256") != previous:
            problems.append(f"Line {number} does not follow the line before it: the log was edited or truncated.")
        previous = _line_sha256(line)
        if isinstance(entry, dict) and entry.get("of"):
            outcomes[str(entry["of"])] = entry
        elif isinstance(entry, dict):
            changes.append(entry)

    last_applied: dict[str, tuple[str, str, dict | None]] = {}
    for change in changes:
        change_id = str(change.get("id") or "")
        outcome = outcomes.get(change_id)
        if outcome is None:
            problems.append(f"{change_id} has no recorded outcome.")
        backup = change.get("backup_file")
        if backup:
            path = os.path.join(_backup_dir(), os.path.basename(str(backup)))
            if not os.path.exists(path):
                problems.append(f"{change_id}: backup {os.path.basename(str(backup))} is missing.")
            elif _sha256_file(path) != change.get("backup_sha256"):
                problems.append(f"{change_id}: backup {os.path.basename(str(backup))} no longer matches its sha256.")
        if outcome is None or outcome.get("action") == "APPLIED":
            reference = str(change.get("reference") or "")
            last_applied[reference.casefold()] = (change_id, reference, change.get("after"))

    current = {str(row.get("reference") or "").casefold(): _public(row) for row in list_salaries()}
    for key, (change_id, _reference, after) in sorted(last_applied.items()):
        if current.get(key) != after:
            problems.append(f"{change_id}: the current record differs from its last audited change.")
    return {
        "ok": not problems,
        "changes": len(changes),
        "problems": problems,
        "references_checked": sorted(reference for _id, reference, _after in last_applied.values()),
    }


# ── Audited end of a salary ─────────────────────────────────────────────────
#
# The correction for a salary that kept accruing after it should have ended.
# It moves the end month earlier and nothing else: no record is deleted, no
# amount is edited, and no month at or before the new end month changes. It
# requires the record to be exactly what the person reviewed (``expected``),
# so it cannot land on a record that changed underneath it.

def end_salary(
    reference: str,
    *,
    active_until: str,
    reason: str,
    actor: str,
    expected: dict,
    now: datetime | None = None,
) -> dict:
    """End a salary at ``active_until``: months after it are no longer counted.

    Returns the audit entry. Refuses anything that is not a pure shortening
    of an existing salary.
    """
    name = str(reference or "").strip()
    new_end = str(active_until or "").strip()
    why = " ".join(str(reason or "").split())
    if len(why) < MIN_REASON_LENGTH:
        raise SalaryCorrectionError(f"A reason of at least {MIN_REASON_LENGTH} characters is required.")
    new_end_index = _month_index(new_end)
    if new_end_index is None:
        raise SalaryCorrectionError("The new end month must be YYYY-MM.")
    moment = now or datetime.now(timezone.utc)
    current_index = _month_index(moment.strftime("%Y-%m"))

    with _store_transaction():
        if not store_available():
            raise SalaryAuditUnavailable("The salary store cannot be read; nothing was changed.")
        rows = list_salaries()
        record = _find(rows, name)
        if record is None:
            raise SalaryCorrectionError("No salary record for that reference.")
        before = _public(record)
        if before != _public({**dict(expected or {}), "reference": before["reference"]}):
            raise SalaryCorrectionError(
                "The salary record is not the one reviewed; nothing was changed. "
                f"Current record: {json.dumps(before, sort_keys=True)}"
            )
        start_index = _month_index(before["active_from"])
        old_end_index = _month_index(before["active_until"]) if before["active_until"] else None
        if start_index is None or not before["monthly_salary"]:
            raise SalaryCorrectionError("That salary record is not active, so there is nothing to end.")
        if new_end_index < start_index:
            raise SalaryCorrectionError(
                f"The end month cannot be before the salary starts ({before['active_from']}): "
                "that would remove months this record already counts as worked."
            )
        if old_end_index is not None and new_end_index >= old_end_index:
            raise SalaryCorrectionError("This correction only ends a salary earlier; it cannot extend one.")

        # Months the record counted up to now that it will no longer count.
        last_counted = min(old_end_index, current_index) if old_end_index is not None else current_index
        removed = [_month_from_index(i) for i in range(new_end_index + 1, last_counted + 1)]
        after = {**before, "active_until": new_end}

        audit_id = _new_audit_id(moment)
        updated = dict(record, active_until=new_end)
        updated["history"] = list(record.get("history") or []) + [{
            "at": moment.isoformat(), "by": str(actor or "").strip()[:120] or "admin",
            "audit_id": audit_id, "change": "END_SALARY", "before": before,
            "after_active_until": new_end, "reason": why[:500],
        }]
        entry = _apply_change(
            action="END_SALARY", reference=before["reference"], actor=actor, reason=why,
            before=before, after=after,
            rows_after=[updated if row is record else row for row in rows], now=moment,
            extra={
                "months_no_longer_counted": removed,
                "amount_no_longer_counted": before["monthly_salary"] * len(removed),
            },
            audit_id=audit_id,
        )
        return entry

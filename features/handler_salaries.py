"""Read fixed monthly handler salaries from protected runtime configuration.

The salary store lives under ``DATA_DIR`` and is operational data, not source.
Salary configuration is managed outside an application release; the one
correction made here is ``end_salary``, which is audited and backed up.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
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


def _save_records(rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(_FILE), exist_ok=True)
    payload = {
        "salaries": {
            str(row.get("reference") or "").strip().lower(): row
            for row in rows
            if str(row.get("reference") or "").strip()
        }
    }
    temporary = _FILE + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, _FILE)


def set_salary(reference: str, monthly_salary: int, active_from: str, active_until: str = "") -> dict:
    name = str(reference or "").strip()
    salary = _coerce_salary(monthly_salary)
    if name.casefold() in _generic_admin_reference_keys():
        raise ValueError("Generic Operations admin accounts are not eligible for handler salary")
    if not name or not salary or _month_index(active_from) is None:
        raise ValueError("Reference, positive monthly salary, and valid active_from month are required")
    if active_until and _month_index(active_until) is None:
        raise ValueError("active_until must be YYYY-MM")
    existing = [row for row in list_salaries() if str(row.get("reference") or "").casefold() == name.casefold()]
    rows = [row for row in list_salaries() if str(row.get("reference") or "").casefold() != name.casefold()]
    record = {
        "reference": name,
        "monthly_salary": salary,
        "active_from": active_from,
        "active_until": active_until or "",
    }
    # A correction's history stays with the record through later edits.
    if existing and existing[0].get("history"):
        record["history"] = list(existing[0]["history"])
    rows.append(record)
    _save_records(rows)
    return record


def delete_salary(reference: str) -> bool:
    name = str(reference or "").strip().casefold()
    rows = list_salaries()
    filtered = [row for row in rows if str(row.get("reference") or "").casefold() != name]
    if len(filtered) == len(rows):
        return False
    _save_records(filtered)
    return True


# ── Audited end of a salary ─────────────────────────────────────────────────
#
# The only correction this module makes to a salary record. It moves the end
# month earlier and nothing else: no record is deleted, no amount is edited,
# and no month at or before the new end month changes. Every correction:
#
#   1. checks the record is exactly what the person reviewed (``expected``),
#      so a correction cannot land on a record that changed underneath it;
#   2. copies the whole store to a timestamped backup on the data volume;
#   3. appends an audit entry -- before, after, the months and amount no
#      longer counted, who, why, and the backup -- and fsyncs it;
#   4. only then rewrites the record, keeping the original on it under
#      ``history``.
#
# If the backup or the audit cannot be written, nothing is changed.

_CORRECTION_LOCK = threading.Lock()
MIN_REASON_LENGTH = 10


class SalaryCorrectionError(ValueError):
    """A correction that cannot be applied as asked; the message says why."""


class SalaryAuditUnavailable(RuntimeError):
    """The backup or audit could not be written, so nothing was changed."""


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


def _month_from_index(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _public(record: dict) -> dict:
    return {
        "reference": str(record.get("reference") or ""),
        "monthly_salary": _coerce_salary(record.get("monthly_salary")),
        "active_from": str(record.get("active_from") or ""),
        "active_until": str(record.get("active_until") or ""),
    }


def salary_audit_events(reference: str | None = None, limit: int = 200) -> list[dict]:
    """Newest first."""
    try:
        with open(_audit_file(), encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return []
    events: list[dict] = []
    wanted = str(reference or "").strip().casefold()
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if wanted and str(entry.get("reference") or "").casefold() != wanted:
            continue
        events.append(entry)
        if len(events) >= limit:
            break
    return events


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

    with _CORRECTION_LOCK:
        if not store_available():
            raise SalaryAuditUnavailable("The salary store cannot be read; nothing was changed.")
        rows = list_salaries()
        record = next((row for row in rows if str(row.get("reference") or "").casefold() == name.casefold()), None)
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

        stamp = moment.strftime("%Y%m%dT%H%M%SZ")
        audit_id = f"salary_{stamp}_{secrets.token_hex(4)}"
        try:
            os.makedirs(_backup_dir(), exist_ok=True)
            backup = os.path.join(_backup_dir(), f"handler_salaries.{stamp}.{audit_id}.json")
            shutil.copy2(_FILE, backup)
            with open(backup, "rb") as handle:
                backup_sha256 = hashlib.sha256(handle.read()).hexdigest()
            entry = {
                "id": audit_id,
                "at": moment.isoformat(),
                "action": "END_SALARY",
                "actor": str(actor or "").strip()[:120] or "admin",
                "reference": before["reference"],
                "reason": why[:500],
                "before": before,
                "after": after,
                "months_no_longer_counted": removed,
                "amount_no_longer_counted": before["monthly_salary"] * len(removed),
                "backup_file": backup,
                "backup_sha256": backup_sha256,
                "records_changed": ["handler_salaries"],
                "payouts_or_ledger_changed": False,
            }
            os.makedirs(os.path.dirname(_audit_file()), exist_ok=True)
            with open(_audit_file(), "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise SalaryAuditUnavailable("The backup or audit could not be written; nothing was changed.") from exc

        updated = dict(record)
        updated["active_until"] = new_end
        history = list(record.get("history") or [])
        history.append({
            "at": entry["at"], "by": entry["actor"], "audit_id": audit_id,
            "change": "END_SALARY", "before": before, "reason": entry["reason"],
        })
        updated["history"] = history
        _save_records([updated if row is record else row for row in rows])
        return entry

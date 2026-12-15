"""Team management: who is on the team now, who has left, and what is still owed.

Nothing here is a new identity store. A team member is the referrer registry
row (``features/referrer_registry.py``) -- the name earnings are bucketed by,
with its month-granular lifecycle and audit history -- joined with what
already hangs off that name:

  sign-in    the handler login whose reference resolves to the member
             (``core/dashboard_auth_vps.py``), on or off;
  salary     the fixed monthly salary record (``features/handler_salaries.py``);
  balance    the payable balance the Earnings page already computes.

Four things that used to be read as one are kept apart on purpose:

  employment status   registry lifecycle: ACTIVE, or INACTIVE from a month;
  sign-in access      a login switched off (never deleted) when a member leaves;
  attendance          follows sign-in: only enabled handler logins are listed,
                      and the global/individual shutdown controls are separate
                      and untouched here;
  financial records   never edited here. Offboarding changes no candidate,
                      payment, expense, salary or ledger record, and recomputes
                      nothing; a former member's history and outstanding
                      balance stay visible.

Every change is validated first, then written to an append-only audit log,
then applied. Nothing is ever deleted.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any

from core.config import DATA_DIR

TEAM_FILTERS = ("active", "former", "all")
OFFBOARD_MAX_DAYS_AHEAD = 62
MIN_PASSWORD_LENGTH = 8

_AUDIT_LOCK = threading.Lock()


class TeamError(ValueError):
    """A request that cannot be applied as asked; the message says why."""


class TeamNotFound(TeamError):
    pass


class AuditUnavailable(RuntimeError):
    """The audit log could not be written, so the change was not made."""


# ── Audit ───────────────────────────────────────────────────────────────────

def _audit_path() -> str:
    return os.environ.get(
        "TEAM_MEMBERSHIP_AUDIT_FILE",
        os.path.join(DATA_DIR, "team", "team_membership_audit.jsonl"),
    )


def _record(event: dict[str, Any]) -> dict[str, Any]:
    """Append one event. Raises AuditUnavailable rather than lose it."""
    entry = {
        "id": f"team_{secrets.token_hex(8)}",
        "at": datetime.now(timezone.utc).isoformat(),
        **event,
    }
    path = _audit_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str)
        with _AUDIT_LOCK, open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        raise AuditUnavailable("The team audit log could not be written; nothing was changed.") from exc
    return entry


def audit_events(member_id: str | None = None, *, limit: int = 200) -> list[dict[str, Any]]:
    """Newest first. Never carries a password: none is ever written to it."""
    try:
        with open(_audit_path(), encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return []
    events: list[dict[str, Any]] = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict):
            continue
        if member_id and entry.get("member_id") != member_id:
            continue
        events.append(entry)
        if len(events) >= limit:
            break
    return events


# ── Reading the stores ──────────────────────────────────────────────────────

def _current_month() -> str:
    from features import referrer_registry

    return referrer_registry._current_month()


def _today() -> date:
    from core.ist_time import ist_now

    return ist_now().date()


def _next_month(day: date) -> str:
    return (day.replace(day=28) + timedelta(days=4)).strftime("%Y-%m")


def _month_index(month: str) -> int | None:
    try:
        year, number = (int(part) for part in str(month)[:7].split("-"))
    except (TypeError, ValueError):
        return None
    return year * 12 + number - 1 if 1 <= number <= 12 else None


def _month_label(month: str) -> str:
    try:
        return datetime.strptime(str(month)[:7], "%Y-%m").strftime("%b %Y")
    except ValueError:
        return str(month or "")


def _handler_logins() -> list[dict[str, Any]]:
    from core import dashboard_auth_vps as auth

    return auth.handler_login_rows()


def _salary_records() -> list[dict[str, Any]]:
    try:
        from features import handler_salaries

        return [row for row in handler_salaries.list_salaries() if isinstance(row, dict)]
    except Exception:
        return []


def _public_login(row: dict[str, Any]) -> dict[str, Any]:
    from core import dashboard_auth_vps as auth

    return {
        "username": row.get("username"),
        "account_id": row.get("account_id"),
        "reference": row.get("reference"),
        "sign_in_enabled": not auth.handler_login_disabled(row),
        "disabled_at": row.get("disabled_at") or None,
        "disabled_by": row.get("disabled_by") or None,
    }


def _salary_after_leaving(salary: dict[str, Any], effective_month: str, current_month: str) -> dict[str, Any] | None:
    """Months of fixed salary the existing rule still counts from the leaving month on.

    Informational only. The salary rule is unchanged; this says how much of
    what it produces falls after the member's recorded leaving month, so a
    person can decide whether the salary's end month is right.
    """
    monthly = int(salary.get("monthly_salary") or 0)
    start = _month_index(str(salary.get("active_from") or ""))
    leaving = _month_index(effective_month)
    now = _month_index(current_month)
    if not monthly or start is None or leaving is None or now is None:
        return None
    until_raw = str(salary.get("active_until") or "").strip()
    until = _month_index(until_raw) if until_raw else None
    last = min(until, now) if until is not None else now
    first = max(start, leaving)
    months = last - first + 1
    if months <= 0:
        return None
    return {
        "months": months,
        "monthly_salary": monthly,
        "amount": monthly * months,
        "from_month": f"{first // 12:04d}-{first % 12 + 1:02d}",
        "through_month": f"{last // 12:04d}-{last % 12 + 1:02d}",
        "salary_end_month": until_raw or None,
    }


def _member_from_registry(row: dict[str, Any]) -> dict[str, Any]:
    status = "active" if row.get("active_now", row.get("is_active", True)) else "former"
    lifecycle = str(row.get("lifecycle_status") or "ACTIVE").upper()
    effective = str(row.get("inactive_effective_month") or "")
    return {
        "id": str(row.get("id") or ""),
        "name": str(row.get("name") or ""),
        "aliases": list(row.get("aliases") or []),
        "status": status,
        "lifecycle_status": lifecycle,
        "inactive_effective_month": effective or None,
        # Recorded as leaving from a month that has not started yet.
        "leaving_month": effective if lifecycle == "INACTIVE" and status == "active" else None,
        "last_working_date": row.get("last_working_date") or None,
        "lifecycle_history": list(row.get("lifecycle_history") or []),
        "in_registry": True,
        "logins": [],
        "salary": None,
        "warnings": [],
    }


def _key(name: Any) -> str:
    return " ".join(str(name or "").strip().casefold().split())


def team_members(*, balances: dict[str, dict] | None = None) -> list[dict[str, Any]]:
    """Every member, active and former, with sign-in, salary and balance joined."""
    from features import referrer_registry

    current_month = _current_month()
    members: dict[str, dict[str, Any]] = {}
    by_name: dict[str, str] = {}
    for row in referrer_registry.list_referrers(include_inactive=True):
        member = _member_from_registry(row)
        if not member["id"]:
            continue
        members[member["id"]] = member
        for label in [member["name"], *member["aliases"]]:
            if _key(label):
                by_name[_key(label)] = member["id"]

    for login in _handler_logins():
        member_id = by_name.get(_key(login.get("reference")))
        if member_id is None:
            resolved = referrer_registry.resolve_referrer(login.get("reference"))
            member_id = str((resolved or {}).get("id") or "") or None
        if member_id is None or member_id not in members:
            # A sign-in whose reference names nobody in the registry. Listed on
            # its own so it is visible; its status follows its sign-in.
            public = _public_login(login)
            member_id = f"login:{login.get('account_id')}"
            members[member_id] = {
                "id": member_id,
                "name": str(login.get("reference") or login.get("username") or ""),
                "aliases": [],
                "status": "active" if public["sign_in_enabled"] else "former",
                "lifecycle_status": None,
                "inactive_effective_month": None,
                "leaving_month": None,
                "last_working_date": None,
                "lifecycle_history": [],
                "in_registry": False,
                "logins": [],
                "salary": None,
                "warnings": [],
            }
        members[member_id]["logins"].append(_public_login(login))

    for salary in _salary_records():
        member_id = by_name.get(_key(salary.get("reference")))
        if member_id and member_id in members:
            members[member_id]["salary"] = {
                "monthly_salary": int(salary.get("monthly_salary") or 0),
                "active_from": salary.get("active_from") or None,
                "active_until": salary.get("active_until") or None,
            }

    for member in members.values():
        member["role"] = "Handler" if member["logins"] else "Referrer (no sign-in)"
        member["sign_in"] = (
            "none" if not member["logins"]
            else "enabled" if any(login["sign_in_enabled"] for login in member["logins"])
            else "disabled"
        )
        if len(member["logins"]) > 1:
            member["warnings"].append({
                "code": "duplicate_sign_in",
                "message": f"{len(member['logins'])} sign-in accounts point at this member.",
            })
        if member["status"] == "former" and member["sign_in"] == "enabled":
            member["warnings"].append({
                "code": "former_with_sign_in",
                "message": "Has left the team but can still sign in.",
            })
        effective = member.get("inactive_effective_month")
        if member["lifecycle_status"] == "INACTIVE" and effective and member["salary"]:
            after = _salary_after_leaving(member["salary"], effective, current_month)
            if after:
                member["salary"]["after_leaving"] = after
                member["warnings"].append({
                    "code": "salary_after_leaving",
                    "message": (
                        f"Salary is still counted for {after['months']} month(s) from "
                        f"{_month_label(after['from_month'])} (leaving month) through "
                        f"{_month_label(after['through_month'])}: the salary record "
                        + (f"ends {_month_label(after['salary_end_month'])}."
                           if after["salary_end_month"] else "has no end month.")
                        + " Review it in Earnings; nothing here changes it."
                    ),
                })
        member["balance"] = None
        if balances is not None:
            member["balance"] = balances.get(_key(member["name"]))
            if member["balance"] is None:
                for alias in member["aliases"]:
                    member["balance"] = balances.get(_key(alias))
                    if member["balance"] is not None:
                        break

    return sorted(members.values(), key=lambda m: (m["status"] != "active", _key(m["name"])))


def current_balances(month: str | None = None) -> dict[str, dict]:
    """Payable balances as the Earnings page computes them for the month. Read-only."""
    from features import candidate_store

    target = month or _current_month()
    stats = candidate_store.stats(month=target)
    out: dict[str, dict] = {}
    for row in stats.get("top_performers") or []:
        out[_key(row.get("name"))] = {
            "month": target,
            "net_payable": int(row.get("net_payable") or 0),
            "cash_payout": int(row.get("cash_payout") or 0),
            "carry_forward_receivable": int(row.get("carry_forward_receivable") or 0),
            "prior_balance": int(row.get("prior_balance") or 0),
            "salary_total": int(row.get("salary_total") or 0),
            "paid_out_total": int(row.get("paid_out_total") or 0),
        }
    return out


def overview(status_filter: str = "active", *, balances: dict[str, dict] | None = None) -> dict[str, Any]:
    status_key = str(status_filter or "active").strip().lower()
    if status_key not in TEAM_FILTERS:
        raise TeamError("Filter must be active, former or all.")
    members = team_members(balances=balances)
    counts = {
        "active": sum(1 for m in members if m["status"] == "active"),
        "former": sum(1 for m in members if m["status"] == "former"),
        "all": len(members),
        "with_sign_in": sum(1 for m in members if m["sign_in"] == "enabled"),
    }
    listed = members if status_key == "all" else [m for m in members if m["status"] == status_key]
    return {
        "filter": status_key,
        "current_month": _current_month(),
        "counts": counts,
        "members": listed,
    }


def find_member(member_id: str) -> dict[str, Any]:
    wanted = str(member_id or "").strip()
    for member in team_members():
        if member["id"] == wanted:
            return member
    raise TeamNotFound("Team member not found.")


# ── Changes ─────────────────────────────────────────────────────────────────

def _check_confirmation(member: dict[str, Any], confirm_name: str) -> None:
    if _key(confirm_name) != _key(member["name"]):
        raise TeamError(f"Type the member's name, {member['name']}, to confirm.")


def _check_new_login(username: str, password: str) -> tuple[str, str]:
    from core import dashboard_auth_vps as auth

    user = str(username or "").strip()
    pwd = str(password or "")
    if not user:
        raise TeamError("A username is required for a sign-in.")
    if len(user) > 80 or any(ch.isspace() for ch in user):
        raise TeamError("A username has no spaces and at most 80 characters.")
    if len(pwd.strip()) < MIN_PASSWORD_LENGTH:
        raise TeamError(f"A password of at least {MIN_PASSWORD_LENGTH} characters is required.")
    admin_username, _ = auth.get_credentials()
    if user.casefold() == str(admin_username or "").casefold():
        raise TeamError("That username belongs to the administrator.")
    if any(str(row.get("username") or "").casefold() == user.casefold() for row in _handler_logins()):
        raise TeamError(f"The username {user} is already taken.")
    return user, pwd


def _create_login(username: str, password: str, reference: str) -> None:
    from features import data_room_credentials_store as creds

    _, err = creds.create_handler_login({"username": username, "password": password, "reference": reference})
    if err:
        raise TeamError(err)


def _set_sign_in(login: dict[str, Any], *, enabled: bool, actor: str, reason: str = "") -> None:
    from core import dashboard_auth_vps as auth
    from features import data_room_credentials_store as creds

    err = auth.admin_set_handler_access(login["username"], enabled=enabled, actor=actor, reason=reason)
    if err:
        raise TeamError(err)
    try:
        creds.set_handler_access_mirror(login["username"], auth.handler_access_fields(login["username"]))
    except Exception:
        # The auth store decides sign-in; the mirror only matters for a
        # recovery, and the audit entry already records the change.
        pass


def add_member(body: dict[str, Any], *, actor: str) -> dict[str, Any]:
    """Add a member, and optionally their sign-in. Refuses duplicates."""
    from features import referrer_registry

    name = " ".join(str(body.get("name") or "").split())
    if not name:
        raise TeamError("A name is required.")
    if referrer_registry.resolve_referrer(name) is not None:
        # add_referrer refuses too; checked first so nothing is audited.
        existing = referrer_registry.resolve_referrer(name)
        raise TeamError(
            f"'{name}' matches {existing.get('name')}, who is already in the team list "
            f"({'former' if existing.get('lifecycle_status') == 'INACTIVE' else 'active'}). "
            "Reactivate or edit that member instead of adding a duplicate."
        )
    login = None
    if str(body.get("username") or "").strip():
        login = _check_new_login(body.get("username"), body.get("password"))
    _record({
        "action": "ADD", "actor": actor, "member_name": name,
        "member_id": referrer_registry.referrer_id_for_name(name),
        "sign_in_username": login[0] if login else None,
    })
    row = referrer_registry.add_referrer(name, actor=actor)
    if login:
        _create_login(login[0], login[1], row["name"])
    return find_member(row["id"])


def update_member(member_id: str, body: dict[str, Any], *, actor: str) -> dict[str, Any]:
    """Edit a member's sign-in: rename it, reset its password, or create one.

    The member's name is not editable: it is the key their earnings are
    recorded under, and renaming it would split their history.
    """
    from features import data_room_credentials_store as creds

    member = find_member(member_id)
    if "name" in body and _key(body.get("name")) != _key(member["name"]):
        raise TeamError("A member's name is their earnings identity and cannot be changed here.")
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    logins = member["logins"]
    if len(logins) > 1:
        raise TeamError("This member has more than one sign-in; resolve the duplicate in Data Room first.")
    changes: dict[str, Any] = {}
    if not logins:
        if not username:
            raise TeamError("Nothing to change.")
        if member["status"] != "active":
            raise TeamError("A former member gets no new sign-in. Reactivate them first.")
        user, pwd = _check_new_login(username, password)
        changes["created_sign_in"] = user
        _record({"action": "EDIT", "actor": actor, "member_id": member["id"],
                 "member_name": member["name"], "changes": changes})
        _create_login(user, pwd, member["name"])
        return find_member(member["id"])

    current = logins[0]
    if username and username.casefold() != str(current["username"]).casefold():
        if any(str(row.get("username") or "").casefold() == username.casefold() for row in _handler_logins()):
            raise TeamError(f"The username {username} is already taken.")
        if len(username) > 80 or any(ch.isspace() for ch in username):
            raise TeamError("A username has no spaces and at most 80 characters.")
        changes["renamed_sign_in"] = {"from": current["username"], "to": username}
    if password:
        if len(password.strip()) < MIN_PASSWORD_LENGTH:
            raise TeamError(f"A password of at least {MIN_PASSWORD_LENGTH} characters is required.")
        changes["password_reset"] = True
    if not changes:
        raise TeamError("Nothing to change.")
    _record({"action": "EDIT", "actor": actor, "member_id": member["id"],
             "member_name": member["name"], "changes": changes})
    target_username = current["username"]
    if "renamed_sign_in" in changes:
        _, err = creds.rename_handler_login(current["username"], username)
        if err:
            raise TeamError(err)
        target_username = username
    if password:
        _, err = creds.update_handler_login(target_username, {"password": password})
        if err:
            raise TeamError(err)
    return find_member(member["id"])


def offboard_member(member_id: str, body: dict[str, Any], *, actor: str, today: date | None = None) -> dict[str, Any]:
    """Record that a member has left, from a confirmed last working day.

    The registry lifecycle becomes INACTIVE from the month after the last
    working day, so every month they worked in keeps their records in every
    view. Sign-in is switched off (not deleted) unless asked to keep it.
    Nothing financial is touched.
    """
    from features import referrer_registry

    member = find_member(member_id)
    _check_confirmation(member, body.get("confirm_name"))
    if member["lifecycle_status"] == "INACTIVE":
        raise TeamError(
            f"{member['name']} is already recorded as leaving from "
            f"{_month_label(member['inactive_effective_month'])}. Reactivate first to record a different date."
        )
    raw_day = str(body.get("last_working_date") or "").strip()
    try:
        last_day = date.fromisoformat(raw_day)
    except ValueError as exc:
        raise TeamError("A confirmed last working day (YYYY-MM-DD) is required.") from exc
    now = today or _today()
    if last_day > now + timedelta(days=OFFBOARD_MAX_DAYS_AHEAD):
        raise TeamError(f"The last working day can be at most {OFFBOARD_MAX_DAYS_AHEAD} days ahead.")
    if last_day.year < 2000:
        raise TeamError("That last working day is not a real date for this team.")
    effective_month = _next_month(last_day)
    end_sign_in = bool(body.get("end_sign_in", True))
    note = str(body.get("note") or "").strip()[:500]
    _record({
        "action": "OFFBOARD", "actor": actor, "member_id": member["id"], "member_name": member["name"],
        "last_working_date": last_day.isoformat(), "inactive_effective_month": effective_month,
        "end_sign_in": end_sign_in,
        "sign_ins": [login["username"] for login in member["logins"]],
        "note": note,
        "financial_records_changed": False,
    })
    if not member["in_registry"]:
        referrer_registry.add_referrer(member["name"], actor=actor)
        member_id = referrer_registry.resolve_referrer(member["name"])["id"]
    referrer_registry.set_referrer_lifecycle(
        member_id if member["in_registry"] else member["name"],
        status="INACTIVE",
        effective_month=effective_month,
        actor=actor,
        note=note or f"Offboarded from Team management; last working day {last_day.isoformat()}",
        last_working_date=last_day.isoformat(),
    )
    if end_sign_in:
        for login in member["logins"]:
            if login["sign_in_enabled"]:
                _set_sign_in(login, enabled=False, actor=actor,
                             reason=f"Left the team; last working day {last_day.isoformat()}")
    return find_member(referrer_registry.resolve_referrer(member["name"])["id"])


def reactivate_member(member_id: str, body: dict[str, Any], *, actor: str) -> dict[str, Any]:
    """Bring a former member back. Sign-in is restored only when asked."""
    from features import referrer_registry

    member = find_member(member_id)
    _check_confirmation(member, body.get("confirm_name"))
    restore_sign_in = bool(body.get("restore_sign_in", False))
    if member["lifecycle_status"] != "INACTIVE" and not (
        restore_sign_in and member["sign_in"] == "disabled"
    ):
        raise TeamError(f"{member['name']} is already an active member.")
    note = str(body.get("note") or "").strip()[:500]
    _record({
        "action": "REACTIVATE", "actor": actor, "member_id": member["id"], "member_name": member["name"],
        "restore_sign_in": restore_sign_in,
        "sign_ins": [login["username"] for login in member["logins"]],
        "note": note,
        "financial_records_changed": False,
    })
    if member["lifecycle_status"] == "INACTIVE":
        referrer_registry.set_referrer_lifecycle(
            member["id"], status="ACTIVE", actor=actor,
            note=note or "Reactivated from Team management",
        )
    if restore_sign_in:
        for login in member["logins"]:
            if not login["sign_in_enabled"]:
                _set_sign_in(login, enabled=True, actor=actor)
    return find_member(member["id"])


def switch_off_login(username: str, *, actor: str, reason: str = "", source: str = "data_room") -> dict[str, Any]:
    """Switch one sign-in off, audited, in place of deleting it.

    Data Room used to delete a handler's login outright, unaudited, which made
    a former member's attendance history unreachable. A login is now only ever
    switched off: the row, its stable account_id and its history stay, and
    Attendance -> Team management can switch it back on. The audit entry is
    written first; if it cannot be, nothing changes.
    """
    wanted = str(username or "").strip().casefold()
    if not wanted:
        raise TeamError("Username required")
    owner, login = None, None
    for member in team_members():
        for row in member["logins"]:
            if str(row.get("username") or "").strip().casefold() == wanted:
                owner, login = member, row
                break
        if login is not None:
            break
    if login is None:
        raise TeamNotFound("Handler not found")
    if not login["sign_in_enabled"]:
        return login
    note = str(reason or "").strip()[:500]
    _record({
        "action": "SIGN_IN_OFF", "actor": actor, "source": source,
        "member_id": owner["id"], "member_name": owner["name"],
        "sign_ins": [login["username"]],
        "note": note,
        "financial_records_changed": False,
    })
    _set_sign_in(login, enabled=False, actor=actor, reason=note)
    for row in _handler_logins():
        if str(row.get("username") or "").strip().casefold() == wanted:
            return _public_login(row)
    return login


def assignment_block_reason(reference: Any) -> str | None:
    """Why a new candidate cannot be assigned to this reference, or None.

    Unknown names are allowed, as they always were: this only refuses a
    member an admin has recorded as having left.
    """
    from features import referrer_registry

    if not str(reference or "").strip():
        return None
    row = referrer_registry.resolve_referrer(reference)
    if row is None or referrer_registry.is_referrer_active_for_month(row, None):
        return None
    return (
        f"{row.get('name')} left the team (from {_month_label(row.get('inactive_effective_month'))}), "
        "so new work cannot be assigned to them. Reactivate them in Attendance → Team management first."
    )

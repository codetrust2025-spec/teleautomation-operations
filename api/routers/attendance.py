"""Operations attendance, holiday, eligibility, and payroll-review API."""

from __future__ import annotations

import asyncio
from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core import dashboard_auth_vps as auth
from core.ist_time import IST
from core.office_network import verify_office_network
from features import attendance_eligibility as attendance
from features import daily_checkout
from features import team_membership as team


router = APIRouter(prefix="/attendance", tags=["attendance"])


class HolidayBody(BaseModel):
    holiday_date: date
    name: str = Field(min_length=1, max_length=160)


class RecommendationReviewBody(BaseModel):
    decision: str
    note: str = Field(default="", max_length=500)


class ShutdownBody(BaseModel):
    scope: str = Field(pattern="^(GLOBAL|HANDLER)$")
    account_id: str | None = Field(default=None, max_length=200)
    reason: str = Field(default="", max_length=500)


def _profile(request: Request) -> dict:
    profile = auth.operator_profile_from_cookies(dict(request.cookies))
    if not profile.get("username"):
        raise HTTPException(status_code=401, detail="Authentication required")
    return profile


def _payroll_admin(request: Request) -> dict:
    profile = _profile(request)
    if not auth.is_payroll_admin_profile(profile):
        raise HTTPException(status_code=403, detail="Payroll administrator access required")
    return profile


def _attendance_handler_profiles() -> list[dict]:
    inventory = auth.audit_operator_accounts()
    profiles = []
    for row in inventory["users"]:
        if str(row.get("role") or "").casefold() != "handler":
            continue
        if not row.get("active") or row.get("orphaned"):
            continue
        profiles.append({
            "username": row["username"],
            "role": "handler",
            "reference": row["name"],
            "display_name": row["name"],
            "account_id": row["account_id"],
        })
    return profiles


def _handler_history_profiles() -> list[dict]:
    """Every handler login, its sign-in on or off: history outlives leaving.

    Current attendance (overview, shutdown controls) lists enabled logins only;
    a former member's verified attendance must still be readable.
    """
    from core import dashboard_auth_vps as handler_store

    return [
        {
            "username": row["username"],
            "role": "handler",
            "reference": row["reference"],
            "display_name": row["reference"],
            "account_id": row["account_id"],
        }
        for row in handler_store.handler_login_rows()
    ]


async def _call(function, *args, **kwargs):
    try:
        return await asyncio.to_thread(function, *args, **kwargs)
    except attendance.AttendanceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/status")
async def attendance_status(request: Request):
    return await _call(attendance.status, _profile(request))


@router.post("/mark")
async def attendance_mark(request: Request):
    profile = _profile(request)
    try:
        return await _call(attendance.mark_attendance, profile, _network(request))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _network(request: Request):
    """The same verification attendance marking uses, read the same way."""
    return verify_office_network(
        request.client.host if request.client else "",
        request.headers.get("x-forwarded-for", ""),
    )


@router.get("/checkout")
async def attendance_checkout_status(request: Request):
    """What check-out would do, without doing it: the panel polls this."""
    profile = _profile(request)
    try:
        return await _call(daily_checkout.status, profile, _network(request))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/checkout")
async def attendance_checkout(request: Request):
    profile = _profile(request)
    try:
        return await _call(daily_checkout.check_out, profile, _network(request))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except daily_checkout.CheckoutBlocked as exc:
        # 409, not 403: nothing is wrong with who is asking, the day is simply
        # not finished. The body carries every blocker so the checklist on the
        # page can render them all at once.
        raise HTTPException(
            status_code=409,
            detail={"message": "The working day is not finished yet.",
                    "blockers": exc.blockers},
        ) from exc


@router.get("/holidays")
async def attendance_holidays(
    request: Request,
    year: int | None = Query(default=None, ge=2000, le=2200),
    month: int | None = Query(default=None, ge=1, le=12),
):
    _profile(request)
    business_year = year or datetime.now(IST).year
    return {"status": "ok", "holidays": await _call(attendance.list_holidays, year=business_year, month=month)}


@router.post("/holidays")
async def attendance_holiday_upsert(request: Request, body: HolidayBody):
    actor = _payroll_admin(request)
    row = await _call(attendance.upsert_holiday, body.holiday_date, body.name, actor)
    return {"status": "ok", "holiday": row}


@router.delete("/holidays/{holiday_date}")
async def attendance_holiday_remove(request: Request, holiday_date: date):
    actor = _payroll_admin(request)
    removed = await _call(attendance.remove_holiday, holiday_date, actor)
    if not removed:
        raise HTTPException(status_code=404, detail="Active holiday not found")
    return {"status": "ok", "holiday_date": holiday_date.isoformat()}


@router.get("/salary-recommendations")
async def salary_recommendations(
    request: Request,
    review_status: str = Query(default="PENDING", max_length=40),
):
    _payroll_admin(request)
    rows = await _call(attendance.list_recommendations, review_status)
    return {"status": "ok", "recommendations": rows}


@router.post("/salary-recommendations/{recommendation_id}/review")
async def salary_recommendation_review(
    request: Request,
    recommendation_id: str,
    body: RecommendationReviewBody,
):
    actor = _payroll_admin(request)
    try:
        row = await _call(
            attendance.review_recommendation,
            recommendation_id,
            body.decision,
            actor,
            note=body.note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except attendance.RecommendationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok", "recommendation": row}


@router.get("/admin/users")
async def operations_user_audit(request: Request):
    _payroll_admin(request)
    inventory = await asyncio.to_thread(auth.audit_operator_accounts)
    account_ids = [row["account_id"] for row in inventory["users"]]
    last_logins = await _call(attendance.last_login_by_account_ids, account_ids)
    users = []
    for row in inventory["users"]:
        clean = dict(row)
        clean["last_login"] = last_logins.get(row["account_id"])
        clean["account_source"] = ", ".join(clean.pop("account_sources"))
        users.append(clean)
    return {
        "status": "ok",
        "users": users,
        "findings": {
            "duplicate_identity_groups": inventory["duplicate_identity_groups"],
            "orphaned_usernames": inventory["orphaned_usernames"],
            "inactive_usernames": [row["username"] for row in users if not row["active"]],
            "without_password_usernames": [row["username"] for row in users if not row["password_configured"]],
            "multiple_auth_source_usernames": [
                row["username"] for row in users if "," in row["account_source"]
            ],
        },
    }


@router.get("/admin/overview")
async def attendance_admin_overview(request: Request):
    _payroll_admin(request)
    profiles = await asyncio.to_thread(_attendance_handler_profiles)
    return await _call(attendance.admin_overview, profiles)


@router.get("/admin/shutdowns")
async def attendance_shutdowns(request: Request):
    _payroll_admin(request)
    profiles = await asyncio.to_thread(_attendance_handler_profiles)
    return await _call(attendance.shutdown_controls, profiles)


async def _shutdown_transition(request: Request, body: ShutdownBody, action: str):
    actor = _payroll_admin(request)
    profiles = await asyncio.to_thread(_attendance_handler_profiles)
    if body.scope == "HANDLER" and not any(row["account_id"] == body.account_id for row in profiles):
        raise HTTPException(status_code=404, detail="Handler account not found")
    try:
        state = await _call(attendance.set_shutdown, body.scope, action, actor,
                            account_id=body.account_id, reason=body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok", "shutdown": state}


@router.post("/admin/shutdown")
async def attendance_shutdown(request: Request, body: ShutdownBody):
    return await _shutdown_transition(request, body, "SHUTDOWN")


@router.post("/admin/reactivate")
async def attendance_reactivate(request: Request, body: ShutdownBody):
    return await _shutdown_transition(request, body, "REACTIVATE")


@router.get("/admin/history")
async def attendance_admin_history(
    request: Request,
    account_id: str = Query(min_length=1, max_length=200),
):
    _payroll_admin(request)
    profiles = await asyncio.to_thread(
        lambda: _attendance_handler_profiles() + _handler_history_profiles()
    )
    profile = next((row for row in profiles if row["account_id"] == account_id), None)
    if not profile:
        raise HTTPException(status_code=404, detail="Handler account not found")
    return await _call(attendance.admin_history, profile)


# ── Team management (payroll administrators only) ─────────────────────────

def _actor(profile: dict) -> str:
    return str(profile.get("username") or "admin").strip()[:120]


async def _team_call(function, *args, **kwargs):
    try:
        return await asyncio.to_thread(function, *args, **kwargs)
    except team.TeamNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except team.TeamError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except team.AuditUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _team_payload(status_filter: str) -> dict:
    try:
        balances = team.current_balances()
        balance_error = None
    except Exception:  # noqa: BLE001 - the team list must not depend on earnings
        balances = None
        balance_error = "Payable balances could not be read just now; open Earnings for them."
    payload = team.overview(status_filter, balances=balances)
    payload["balance_error"] = balance_error
    return payload


@router.get("/admin/team")
async def team_overview(request: Request, status: str = Query(default="active", max_length=10)):
    _payroll_admin(request)
    payload = await _team_call(_team_payload, status)
    # Read-only, and shown beside the team only to explain it: a global
    # shutdown pauses attendance for everyone and changes nobody's membership.
    try:
        controls = await asyncio.to_thread(attendance.shutdown_controls, [])
        payload["attendance_global_shutdown"] = controls.get("global") or {"active": False}
    except Exception:  # noqa: BLE001 - an unreadable control must not hide the team
        payload["attendance_global_shutdown"] = None
    return {"status": "ok", **payload}


@router.get("/admin/team/audit")
async def team_audit(request: Request, member_id: str | None = Query(default=None, max_length=200)):
    _payroll_admin(request)
    return {"status": "ok", "events": await asyncio.to_thread(team.audit_events, member_id)}


@router.post("/admin/team")
async def team_add(request: Request, body: dict):
    actor = _payroll_admin(request)
    member = await _team_call(team.add_member, body or {}, actor=_actor(actor))
    return {"status": "ok", "member": member}


@router.patch("/admin/team/{member_id}")
async def team_edit(request: Request, member_id: str, body: dict):
    actor = _payroll_admin(request)
    member = await _team_call(team.update_member, member_id, body or {}, actor=_actor(actor))
    return {"status": "ok", "member": member}


@router.post("/admin/team/{member_id}/offboard")
async def team_offboard(request: Request, member_id: str, body: dict):
    actor = _payroll_admin(request)
    member = await _team_call(team.offboard_member, member_id, body or {}, actor=_actor(actor))
    return {"status": "ok", "member": member}


@router.post("/admin/team/{member_id}/reactivate")
async def team_reactivate(request: Request, member_id: str, body: dict):
    actor = _payroll_admin(request)
    member = await _team_call(team.reactivate_member, member_id, body or {}, actor=_actor(actor))
    return {"status": "ok", "member": member}

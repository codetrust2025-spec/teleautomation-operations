"""Operations candidate, interview and payment routes.

The BGV Register and Payment Reconciliation route families were removed with
those features. Candidate-level payment data, including the BGV amounts the
allocation engine splits out, stays here: it belongs to Candidates.
"""
import asyncio
import logging
import os
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from core import ai_activity
from core.operations_api_helpers import (
    operations_actor as _ops_by,
    resolve_resume_hit as _resolve_resume_hit,
    resume_file_response as _resume_file_response,
    stored_file_response as _stored_file_response,
    viewer_reference as _viewer_reference,
)

logger = logging.getLogger(__name__)
router = APIRouter()

@router.get("/candidates")
async def candidates_list(
    request: Request,
    stage: str | None = Query(default=None),
    task: str | None = Query(default=None),
    search: str | None = Query(default=None),
    month: str | None = Query(default=None),
    pending_only: bool = Query(default=False),
    reference: str | None = Query(default=None),
    service_type: str | None = Query(default=None),
    ai_filter: str | None = Query(default=None),
    view: str | None = Query(default=None),
    designation: list[str] | None = Query(default=None),
    classification_status: list[str] | None = Query(default=None),
):
    from core.dashboard_access import handler_reference_scope
    from features import candidate_store

    reference = handler_reference_scope(request, reference)
    rows = await asyncio.to_thread(
        candidate_store.list_candidates,
        stage=stage, task=task, search=search, month=month,
        pending_only=pending_only, reference=reference, service_type=service_type,
        include_test_records=False,
        designation=designation, classification_status=classification_status,
    )
    if ai_filter and os.getenv("AI_INTERVIEW_OFFER_TRACKING_ENABLED", "false").lower() == "true":
        from core.recruitment_mail_store import candidate_filter_ids
        allowed = candidate_filter_ids(ai_filter)
        rows = [row for row in rows if str(row.get("id")) in allowed]
    if view == "mailbox-picker":
        fields = (
            "id", "name", "phone", "technology", "stage", "service_type",
            "email", "email_address", "gmail_address", "candidate_email",
            "designation_id", "designation", "designation_display", "technology_stack", "classification_status",
        )
        rows = [{field: row[field] for field in fields if field in row} for row in rows]
    return {"status": "ok", "candidates": rows, "count": len(rows)}
@router.get("/candidates/stats")
async def candidates_stats(
    request: Request,
    month: str | None = Query(default=None),
    reference: str | None = Query(default=None),
    service_type: str | None = Query(default=None),
):
    from core.dashboard_access import handler_payout_reference_scope
    from features import candidate_store

    # Earnings and payout totals must never expose another handler's figures.
    reference = handler_payout_reference_scope(request, reference)
    return {"status": "ok", "stats": await asyncio.to_thread(candidate_store.stats, month=month, reference=reference, service_type=service_type)}
@router.get("/candidates/placement-fees")
async def candidates_placement_fees(request: Request):
    """% on CTC owed by hired profile-service candidates (admin only)."""
    if not _is_admin_request(request):
        raise HTTPException(status_code=403, detail="Only an admin can see placement fees")
    from features import placement_fee

    try:
        result = await asyncio.to_thread(placement_fee.placement_fees)
    except Exception:
        logger.exception("placement fees could not be read")
        return {"status": "error", "message": "Placement fees could not be read right now. Try again."}
    try:
        awaiting = await asyncio.to_thread(placement_fee.offers_not_selected)
    except Exception:
        # The fees stand on their own; the offer list is a prompt beside them.
        logger.exception("offers awaiting Selected could not be read")
        awaiting = None
    return {
        "status": "ok", **result,
        "awaiting_selection": awaiting,
        "auto_select": placement_fee.auto_select_enabled(),
    }


@router.get("/candidates/roster")
async def candidates_active_roster(
    request: Request,
    month: str | None = Query(default=None),
    reference: str | None = Query(default=None),
):
    """Active (in_progress) candidates with technology grouping."""
    from core.dashboard_access import handler_reference_scope
    from features import candidate_store

    reference = handler_reference_scope(request, reference)
    roster = await asyncio.to_thread(candidate_store.active_roster, month=month, reference=reference)
    return {"status": "ok", **roster}
@router.get("/candidates/roster.csv")
async def candidates_active_roster_csv(
    request: Request,
    month: str | None = Query(default=None),
    reference: str | None = Query(default=None),
):
    """Download active candidates as CSV (name, tech, contact, payment, etc.)."""
    from fastapi.responses import Response

    from core.dashboard_access import handler_reference_scope
    from features import candidate_store

    reference = handler_reference_scope(request, reference)
    roster = await asyncio.to_thread(candidate_store.active_roster, month=month, reference=reference)
    csv_text = candidate_store.roster_csv_rows(roster.get("candidates") or [])
    filename = "active_candidates.csv"
    if month and month != "all":
        filename = f"active_candidates_{month}.csv"
    return Response(
        content="\ufeff" + csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
@router.get("/candidates/bootstrap")
async def candidates_bootstrap(
    request: Request,
    stage: str | None = Query(default=None),
    task: str | None = Query(default=None),
    search: str | None = Query(default=None),
    month: str | None = Query(default=None),
    pending_only: bool = Query(default=False),
    reference: str | None = Query(default=None),
    include_global_stats: bool = Query(default=False),
    designation: list[str] | None = Query(default=None),
    classification_status: list[str] | None = Query(default=None),
):
    from core.dashboard_access import handler_reference_scope
    from features import candidate_store

    reference = handler_reference_scope(request, reference)
    payload = await asyncio.to_thread(
        candidate_store.bootstrap_data,
        stage=stage,
        task=task,
        search=search,
        month=month,
        pending_only=pending_only,
        reference=reference,
        include_global_stats=include_global_stats,
        designation=designation,
        classification_status=classification_status,
    )
    return {"status": "ok", **payload}
@router.get("/candidates/pending-works")
async def candidates_pending_works(
    request: Request,
    response: Response,
    month: str | None = Query(default=None),
    reference: str | None = Query(default=None),
):
    from core.dashboard_access import handler_reference_scope
    from features import candidate_store

    reference = handler_reference_scope(request, reference)
    payload = await asyncio.to_thread(candidate_store.pending_works, month=month, reference=reference)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return {"status": "ok", **payload}
@router.get("/candidates/interviews/daily")
async def candidates_interviews_daily(
    request: Request,
    date: str | None = Query(default=None),
    attendee: list[str] | None = Query(default=None),
    search: str | None = Query(default=None),
    channel: str | None = Query(default=None),
    round: list[str] | None = Query(default=None),
    technology: list[str] | None = Query(default=None),
    designation: list[str] | None = Query(default=None),
    # Candidate selections: each person matched exactly, several allowed
    # (`candidate=A&candidate=B`). `search` stays the loose free-text match.
    # Repeated attendee/round/technology values are alternatives too; the
    # fields themselves combine with AND.
    candidate: list[str] | None = Query(default=None),
):
    from fastapi import HTTPException

    from features import candidate_store

    day = (date or "").strip()[:10]
    if len(day) != 10:
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
    viewer = _viewer_reference(request)
    try:
        payload = await asyncio.to_thread(
        candidate_store.daily_interview_roster,
            day,
            viewer_reference=viewer,
            filter_attendee=attendee,
            filter_search=search,
            filter_channel=channel,
            filter_round=round,
            filter_technology=technology,
            filter_designation=designation,
            filter_candidate=candidate,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok", **payload}
@router.get("/candidates/interviews/monitor")
async def candidates_interviews_monitor(
    request: Request,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    attendee: list[str] | None = Query(default=None),
    search: str | None = Query(default=None),
    channel: str | None = Query(default=None),
    round: list[str] | None = Query(default=None),
    technology: list[str] | None = Query(default=None),
    designation: list[str] | None = Query(default=None),
    # Candidate selections: each person matched exactly, several allowed
    # (`candidate=A&candidate=B`). `search` stays the loose free-text match.
    # Repeated attendee/round/technology values are alternatives too; the
    # fields themselves combine with AND.
    candidate: list[str] | None = Query(default=None),
    upcoming_only: bool = Query(default=False),
    # The global Pending view: every interview still waiting for an outcome,
    # whatever its date. from/to stay required so the request shape does not
    # change; the store ignores them for this view.
    unresolved_only: bool = Query(default=False),
    # Daily Ops' Pending Status filter: every interview whose time has passed
    # with no status recorded, whatever its date. from/to are ignored for it.
    pending_status: bool = Query(default=False),
):
    from fastapi import HTTPException

    from features import candidate_store

    start = (from_date or "").strip()[:10]
    end = (to_date or "").strip()[:10]
    if len(start) != 10 or len(end) != 10:
        raise HTTPException(status_code=400, detail="from and to must be YYYY-MM-DD")
    viewer = _viewer_reference(request)
    try:
        payload = await asyncio.to_thread(
        candidate_store.interview_monitor,
            start,
            end,
            viewer_reference=viewer,
            filter_attendee=attendee,
            filter_search=search,
            filter_channel=channel,
            filter_round=round,
            filter_technology=technology,
            filter_designation=designation,
            filter_candidate=candidate,
            upcoming_only=upcoming_only,
            unresolved_only=unresolved_only,
            # `is True`: called directly, an omitted flag is its Query default.
            pending_status=pending_status is True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok", **payload}
@router.get("/candidates/interviews/upcoming")
async def candidates_interviews_upcoming(
    request: Request,
    days: int = Query(default=14),
    search: str | None = Query(default=None),
    attendee: str | None = Query(default=None),
    channel: str | None = Query(default=None),
    include_today: bool = Query(default=True),
    phase: str | None = Query(default=None),
    # None: every unresolved sitting, however old (the Slot Booking span).
    lookback_days: int | None = Query(default=None),
    # Every date, ahead as well: the sidebar badge counts all unresolved interviews.
    all_time: bool = Query(default=False),
):
    from features import candidate_store

    viewer = _viewer_reference(request)
    payload = await asyncio.to_thread(
        candidate_store.interview_upcoming,
        days=days,
        filter_search=search,
        filter_attendee=attendee,
        filter_channel=channel,
        viewer_reference=viewer,
        include_today_pending=include_today,
        phase=phase,
        lookback_days=lookback_days,
        all_time=all_time is True,
    )
    return {"status": "ok", **payload}
@router.get("/candidates/interviews/global")
async def candidates_interviews_global(
    request: Request,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    attendee: list[str] | None = Query(default=None),
    search: str | None = Query(default=None),
    channel: str | None = Query(default=None),
    round: list[str] | None = Query(default=None),
    technology: list[str] | None = Query(default=None),
    designation: list[str] | None = Query(default=None),
    # Candidate selections: each person matched exactly, several allowed
    # (`candidate=A&candidate=B`). `search` stays the loose free-text match.
    # Repeated attendee/round/technology values are alternatives too; the
    # fields themselves combine with AND.
    candidate: list[str] | None = Query(default=None),
    upcoming_only: bool = Query(default=False),
    unresolved_only: bool = Query(default=False),
    # Daily Ops' Pending Status filter: ended, no status, any date.
    pending_status: bool = Query(default=False),
):
    from fastapi import HTTPException

    from features import candidate_store

    start = (from_date or "").strip()[:10]
    end = (to_date or "").strip()[:10]
    if len(start) != 10 or len(end) != 10:
        raise HTTPException(status_code=400, detail="from and to must be YYYY-MM-DD")
    viewer = _viewer_reference(request)
    try:
        payload = await asyncio.to_thread(
        candidate_store.interview_global_summary,
            start,
            end,
            viewer_reference=viewer,
            filter_attendee=attendee,
            filter_search=search,
            filter_channel=channel,
            filter_round=round,
            filter_technology=technology,
            filter_designation=designation,
            filter_candidate=candidate,
            upcoming_only=upcoming_only,
            unresolved_only=unresolved_only,
            # `is True`: called directly, an omitted flag is its Query default.
            pending_status=pending_status is True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Who can be recorded as attending: the private people registry's staff,
    # then Tool. Carried on the read Daily Ops already makes, so the dashboard
    # holds no names and asks nothing extra.
    from features import people_registry

    return {
        "status": "ok",
        **payload,
        "attendee_options": list(people_registry.interview_attendee_names()),
        "default_attendee": people_registry.get().values["default_interview_attendee"],
    }
@router.get("/candidates/interviews/filter-options")
async def candidates_interviews_filter_options(
    request: Request,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    channel: str | None = Query(default=None),
    attendee: str | None = Query(default=None),
):
    from features import candidate_store

    viewer = _viewer_reference(request)
    options = candidate_store.interview_candidate_filter_options(
        from_date=from_date,
        to_date=to_date,
        channel=channel,
        viewer_reference=viewer,
        filter_attendee=attendee,
    )
    return {"status": "ok", "options": options}
@router.post("/candidates/interviews/slots")
async def candidates_interviews_slots_create(request: Request, body: dict):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    b = body or {}
    candidate_id = (b.get("candidate_id") or "").strip()
    date = (b.get("date") or "").strip()
    time = (b.get("time") or "").strip()
    time_end = (b.get("time_end") or "").strip()
    notes = (b.get("notes") or "").strip()
    interview_round = (b.get("interview_round") or "").strip()
    try:
        if not candidate_id:
            raise ValueError("Select an existing candidate before booking an interview slot")
        existing = candidate_store.get_candidate(candidate_id)
        if not existing:
            raise ValueError("Candidate not found")
        assert_candidate_row_access(request, existing)
        # This route had no key and no duplicate check, and did not share the
        # booking form's lock, so the two booked one interview twice on 18 Sep.
        # Asking again for a booking that exists returns that booking.
        with candidate_store.BOOKING_LOCK:
            booked = candidate_store.same_standing_booking(
                candidate_id,
                date=date,
                time=time,
                time_end=time_end,
                interview_round=interview_round,
            )
            if booked:
                return {
                    "status": "ok",
                    "candidate": booked,
                    "already_booked": True,
                    "message": (
                        f"Already booked: {booked.get('name') or 'this candidate'} has this "
                        f"interview on {str(booked.get('date') or '')[:10]} at "
                        f"{booked.get('time') or ''}. Nothing new was created."
                    ),
                }
            # The same payment rule as the booking form: a profile candidate's
            # first interview may be booked with the balance pending, a later
            # one only once it is cleared. This route used to book around it.
            lock = None
            if candidate_store._normalise_service_type(
                existing.get("service_type"), existing
            ) != "round_wise" and not candidate_store.find_re_service_grant(
                name=existing.get("name") or "",
                phone=existing.get("phone") or "",
                interview_round=interview_round,
                candidate_id=candidate_id,
            ):
                lock = candidate_store.booking_payment_lock(existing.get("name") or "")
                if lock["blocked"]:
                    return {
                        "status": "error",
                        "message": lock["message"],
                        "payment_blocked": True,
                        "balance_due": lock["balance_due"],
                    }
            row = candidate_store.assign_interview_slot(
                candidate_id=candidate_id,
                date=date,
                time=time,
                time_end=time_end,
                notes=notes,
                interview_round=interview_round,
            )
    except candidate_store.DuplicateBookingError as exc:
        # The booking's own check (one rule for every path) found this
        # interview already held: answer with it, as the check above does.
        return {"status": "ok", "candidate": exc.existing, "already_booked": True, "message": str(exc)}
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    result = {"status": "ok", "candidate": row}
    if lock and lock.get("reminder"):
        result["payment_reminder"] = lock["reminder"]
    return result
@router.patch("/candidates/interviews/slots/{cid}")
async def candidates_interviews_slots_update(cid: str, request: Request, body: dict):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    b = body or {}
    target_id = (b.get("candidate_id") or cid).strip() or cid
    target = existing if target_id == cid else candidate_store.get_candidate(target_id)
    if not target:
        return {"status": "error", "message": "Candidate not found"}
    # The round goes through the one audited path, with its permission rule;
    # the slot update itself never writes it.
    round_refusal = _round_change_refusal(request, candidate_store, target, b.get("interview_round"))
    if round_refusal:
        return round_refusal
    try:
        row = candidate_store.update_interview_slot(
            candidate_id=target_id,
            date=b.get("date") or "",
            time=b.get("time") or "",
            time_end=b.get("time_end") or "",
            # Only when sent: the Daily Ops edit never sends it, and "" here
            # used to clear the candidate's own notes on every slot edit.
            notes=(b.get("notes") or "") if "notes" in b else None,
            interview_round="",
            technology=b.get("technology"),
        )
        if _round_requested(candidate_store, target, b.get("interview_round")):
            row = candidate_store.set_interview_round(
                target_id, interview_round=b.get("interview_round"), by=_ops_by(request), source="slot-edit",
            ) or row
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    return {"status": "ok", "candidate": row}


ROUND_MISSING_MESSAGE = "Interview round is missing. Update the round before changing the status."
RESUME_MISSING_MESSAGE = "Resume is missing. Upload the resume before changing the status."


def _former_member_assignment(reference) -> dict | None:
    """The error for assigning new work to a member recorded as having left."""
    try:
        from features import team_membership

        reason = team_membership.assignment_block_reason(reference)
    except Exception:  # noqa: BLE001 - an unreadable registry never blocks work
        return None
    if not reason:
        return None
    return {"status": "error", "message": reason, "former_member": True}


def _is_admin_request(request: Request) -> bool:
    from core.dashboard_access import operator_profile

    return (operator_profile(request).get("role") or "").strip().lower() == "admin"


def _round_requested(candidate_store, row: dict, raw) -> bool:
    """A round was sent and it differs from what the row holds."""
    label = candidate_store.normalise_interview_round(raw)
    return bool(label) and label != candidate_store.normalise_interview_round(row.get("interview_round"))


def _round_change_refusal(request: Request, candidate_store, row: dict, raw) -> dict | None:
    """Why this round may not be written, or None.

    The round is set or corrected only through the interview edit, and only
    by an admin -- filling a missing one included. Re-sending the round the
    row already holds is not a change.
    """
    if not str(raw or "").strip():
        return None
    label = candidate_store.normalise_interview_round(raw)
    if not label:
        return {"status": "error", "message": f"Unknown interview round: {str(raw).strip()[:40]}"}
    current = candidate_store.normalise_interview_round(row.get("interview_round"))
    if label in candidate_store.RETIRED_INTERVIEW_ROUNDS and label != current:
        return {"status": "error", "message": f"{label} is no longer an interview round."}
    if current != label and not _is_admin_request(request):
        return {"status": "error", "message": "Only an admin can set or change the interview round."}
    return None


@router.delete("/candidates/interviews/slots/{cid}")
async def candidates_interviews_slots_delete(cid: str, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    try:
        row = candidate_store.cancel_interview_slot(candidate_id=cid)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    return {"status": "ok", "candidate": row}
@router.post("/candidates/{cid}/slot-screenshot")
async def candidates_slot_screenshot(cid: str, request: Request):
    from fastapi import HTTPException, UploadFile

    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        raise HTTPException(status_code=404, detail="Candidate not found")
    assert_candidate_row_access(request, existing)
    form = await request.form()
    attachment_type = form.get("attachment_type")
    try:
        from features.candidate_attachments import AttachmentType, parse_attachment_type
        if parse_attachment_type(attachment_type) != AttachmentType.SLOT_SCREENSHOT_PROOF:
            raise ValueError("slot-screenshot requires attachment_type=slot_screenshot_proof")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    upload = form.get("file")
    if upload is None or not isinstance(upload, UploadFile):
        raise HTTPException(status_code=400, detail="file is required")
    data = await upload.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    entry = candidate_store.attach_public_slot_screenshot(
        cid,
        data=data,
        original_name=upload.filename or "slot-screenshot.jpg",
        mime_type=upload.content_type or "image/jpeg",
        source="dashboard-upload",
    )
    if not entry:
        raise HTTPException(status_code=400, detail="Screenshot upload failed")
    row = candidate_store.get_candidate(cid) or existing
    return {"status": "ok", "proof": entry, "candidate": row}
@router.post("/candidates/{cid}/interview-attendance")
async def candidates_interview_attendance(cid: str, request: Request, body: dict):
    from core.dashboard_access import assert_candidate_row_access, operator_profile
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    b = body or {}
    profile = operator_profile(request)
    role = (profile.get("role") or "").strip().lower()
    allow_future = role in {"admin", "handler"}
    requested_status = candidate_store.normalise_interview_attendance_status(
        b.get("status") or "",
        legacy_attended=b.get("attended"),
    )
    if (
        requested_status == candidate_store.RE_SERVICE_STATUS
        and not candidate_store.re_service_grant_allowed(role)
    ):
        return {
            "status": "error",
            "message": "Only an administrator can grant Re-Service.",
        }
    # No specified round, no status update (owner, 14 Nov). The round is
    # corrected separately, through the interview edit; this route never sets
    # it and never guesses it, whatever the body carries.
    if not candidate_store.interview_round_is_set(existing) and not candidate_store.booking_has_no_round(existing):
        return {
            "status": "error",
            "code": "round_missing",
            "message": ROUND_MISSING_MESSAGE,
        }
    # No resume, no status change (owner, 29 Nov): a Profile service candidate
    # with no resume stored keeps the current status until one is uploaded. A
    # note-only save re-sends the current status, so it is not held back.
    current_status = candidate_store.row_interview_attendance_status(existing)
    if requested_status != current_status and cid in candidate_store.resume_missing_row_ids([cid]):
        return {
            "status": "error",
            "code": "resume_missing",
            "message": RESUME_MISSING_MESSAGE,
        }
    # Profile-wise L2 / HR / Final: Attended needs at least one Gmail of this
    # candidate with Monitoring Active in AI Mail Review (owner, 26 Nov).
    from features.attendance_gmail_gate import attended_block
    blocked = await asyncio.to_thread(attended_block, existing, cid, status=requested_status)
    if blocked:
        return blocked
    try:
        row = candidate_store.set_interview_attendance(
            cid,
            status=b.get("status") or "",
            remark=b.get("remark") or "",
            attended=b.get("attended"),
            attendee=b.get("attendee"),
            feedback=b.get("feedback"),
            result=b.get("result"),
            by=_ops_by(request),
            allow_future=allow_future,
        )
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    if not row:
        return {"status": "error", "message": "Candidate not found"}
    return {"status": "ok", "candidate": row}
@router.get("/candidates/{cid}/attended-gmail")
async def candidates_attended_gmail(cid: str, request: Request):
    """Whether Attended needs a monitored Gmail here, and whether one exists. Read-only."""
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store
    from features.attendance_gmail_gate import gmail_monitoring_summary

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    try:
        summary = await asyncio.to_thread(gmail_monitoring_summary, existing, cid)
    except Exception:
        return {"status": "error", "message": "Gmail monitoring could not be checked right now."}
    return {"status": "ok", **summary}
@router.patch("/candidates/{cid}/interview-attendee")
async def candidates_interview_attendee(cid: str, request: Request, body: dict):
    """Change the assigned interview attendee without changing attendance."""
    from fastapi import HTTPException
    from core.dashboard_access import assert_candidate_row_access
    from core.dashboard_access import operator_profile
    from features import candidate_store

    if (operator_profile(request).get("role") or "").strip().lower() != "admin":
        raise HTTPException(status_code=403, detail="Only an admin can reassign an interview attendee")

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    try:
        row = candidate_store.set_interview_attendee(
            cid,
            attendee=(body or {}).get("attendee") or "",
            by=_ops_by(request),
        )
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    if not row:
        return {"status": "error", "message": "Candidate not found"}
    return {"status": "ok", "candidate": row}
@router.get("/candidates/{cid}")
async def candidates_get(cid: str, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    row = candidate_store.get_candidate_detail(cid)
    if not row:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, row)
    # The edit form warns at the field: a phone or email another person holds.
    row = {**row, "identity_warnings": candidate_store.identity_warnings({**row, "id": cid})}
    return {"status": "ok", "candidate": row}


def _phone_taken_by_another_person(candidate_store, *, phone, name, service_type, row, exclude_ids=()):
    """The refusal when a profile candidate is given a phone another person's
    profile records carry, or None. The phone groups a person's records and
    payments: shared, the table showed one person with the other's payments."""
    if candidate_store._normalise_service_type(service_type, row) == "round_wise":
        return None
    holders = candidate_store.phone_holders(phone, name=name, exclude_ids=exclude_ids)
    if not holders:
        return None
    return {
        "status": "error",
        "message": (
            f"{phone} is already the phone of {candidate_store._holders_text(holders)}. "
            "A phone links a candidate's records and payments, so it cannot be given to another person."
        ),
        "phone_taken": True,
    }
def _classification_form(body: dict) -> tuple[dict | None, dict | None]:
    """Take the Technical Designation fields out of a candidate body.

    Returns (form, refusal). The form is checked before the candidate is saved,
    so an unknown designation never leaves a saved candidate half-recorded."""
    from features import candidate_classification

    form = body.pop("classification", None)
    if not isinstance(form, dict) or not str(form.get("designation_id") or "").strip():
        return None, None
    problem = candidate_classification.form_problem(form)
    if problem:
        return None, {"status": "error", "message": problem}
    return form, None


def _record_classification(request: Request, row: dict, form: dict | None) -> dict:
    """Record the chosen designation, stack and skills for a saved candidate and
    return the response. Never marks it verified: that stays an administrator's
    decision from the resume. A refusal (a handler changing a verified record)
    is returned beside the saved candidate, which is not undone."""
    from api.routers.designations import _actor, _can_edit
    from features import candidate_classification, candidate_store

    if not form:
        return {"status": "ok", "candidate": row}
    cid = str(row.get("id") or "")
    try:
        candidate_classification.apply_form(
            cid, form, by=_actor(request), admin=_can_edit(request),
            source_technology=str(row.get("technology") or ""),
            current=candidate_store.classification_record(row),
        )
    except candidate_classification.ClassificationError as exc:
        return {"status": "ok", "candidate": row, "classification_error": str(exc)}
    return {"status": "ok", "candidate": candidate_store.get_candidate(cid) or row}


@router.post("/candidates")
async def candidates_create(request: Request, body: dict):
    from core.dashboard_access import prepare_candidate_body
    from features import candidate_store

    body = dict(body or {})
    form, refusal = _classification_form(body)
    if refusal:
        return refusal
    body = prepare_candidate_body(request, body)
    if not (body.get("name") or "").strip():
        return {"status": "error", "message": "Name is required"}
    blocked = _former_member_assignment(body.get("reference"))
    if blocked:
        return blocked
    taken = _phone_taken_by_another_person(
        candidate_store,
        phone=str(body.get("phone") or "").strip(),
        name=str(body.get("name") or ""),
        service_type=body.get("service_type"),
        row=body,
    )
    if taken:
        return taken
    try:
        body["ctc_percentage"] = candidate_store.validate_profile_ctc_percentage(body)
        row = candidate_store.create_candidate(body)
    except ValueError as exc:
        return {"status": "error", "message": str(exc), "duplicate_candidate": "already exists" in str(exc).lower()}
    return _record_classification(request, row, form)
@router.patch("/candidates/{cid}")
async def candidates_update(cid: str, request: Request, body: dict):
    from core.dashboard_access import assert_candidate_row_access, prepare_candidate_body
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    body = dict(body or {})
    allow_shorter_name = bool(body.pop("allow_shorter_name", False))
    form, refusal = _classification_form(body)
    if refusal:
        return refusal
    # The placement fee is company money: only an admin sets its CTC or the
    # amount received. Re-sending the stored value is not a change.
    for field in ("placement_ctc", "placement_fee_received"):
        if field in body and str(body.get(field) if body.get(field) is not None else "").strip() != str(
            existing.get(field) if existing.get(field) is not None else ""
        ).strip() and not _is_admin_request(request):
            return {"status": "error", "message": "Only an admin can change the placement fee."}
    # A saved 10-digit phone or full name is not replaced by a cut-short one
    # ("77995", "Kolla Raghava") without the person confirming the name.
    from features.resume_autofill import identity_overwrite_problem

    problem = identity_overwrite_problem(
        existing, body,
        normalise_phone=candidate_store.candidate_phone_identity,
        allow_shorter_name=allow_shorter_name,
    )
    if problem:
        return {"status": "error", **problem}
    # Re-assigning a row to a member who has left is new work for them. A row
    # that already carries their name keeps it: history is not rewritten.
    if "reference" in body and " ".join(str(body.get("reference") or "").casefold().split()) != " ".join(
        str(existing.get("reference") or "").casefold().split()
    ):
        blocked = _former_member_assignment(body.get("reference"))
        if blocked:
            return blocked
    if "phone" in body and (
        candidate_store.candidate_phone_identity(body.get("phone"))
        != candidate_store.candidate_phone_identity(existing.get("phone"))
    ):
        taken = _phone_taken_by_another_person(
            candidate_store,
            phone=str(body.get("phone") or "").strip(),
            name=str(body.get("name") or existing.get("name") or ""),
            service_type=body.get("service_type") or existing.get("service_type"),
            row={**existing, **body},
            exclude_ids={cid},
        )
        if taken:
            return taken
    try:
        prepared = prepare_candidate_body(request, body)
        prepared["ctc_percentage"] = candidate_store.validate_profile_ctc_percentage(
            prepared,
            existing=existing,
        )
        row = candidate_store.update_candidate(cid, prepared)
    except ValueError as exc:
        return {"status": "error", "message": str(exc), "duplicate_phone": "already belongs" in str(exc).lower()}
    if not row:
        return {"status": "error", "message": "Candidate not found"}
    return _record_classification(request, row, form)
@router.delete("/candidates/{cid}")
async def candidates_delete(cid: str, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    ok = candidate_store.delete_candidate(cid)
    if not ok:
        return {"status": "error", "message": "Candidate not found"}
    return {"status": "ok"}
@router.post("/candidates/{cid}/proofs")
async def candidates_upload_proof(
    request: Request,
    cid: str,
    file: UploadFile = File(...),
    note: str = Form(default=""),
    attachment_type: str = Form(default=""),
    analysis_id: str = Form(default=""),
):
    """Attach a payment screenshot (image) to a candidate.

    Multipart form fields:
      - `file`  (required): the screenshot itself.
      - `note`  (optional): a short caption (e.g. "₹10k UPI · 26 May").
      - `analysis_id` (optional): lets the dashboard follow the AI node
        reading the screenshot; the response reports which nodes read it.
    """
    with ai_activity.analysis(analysis_id, kind=ai_activity.PAYMENT_ANALYSIS) as analysis:
        response = await _upload_proof(request, cid, file, note, attachment_type)
    return ai_activity.with_analysis(response, analysis)


async def _upload_proof(request: Request, cid: str, file: UploadFile, note: str, attachment_type: str):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store
    from features.candidate_attachments import AttachmentType, parse_attachment_type
    from fastapi import HTTPException

    try:
        if parse_attachment_type(attachment_type) != AttachmentType.PAYMENT_PROOF:
            raise ValueError("Payment upload requires attachment_type=payment_proof")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    ai_extraction = None
    fraud_check = None
    try:
        raw = await file.read()
        try:
            from features.payment_verification_engine import verify_payment_screenshot
            ai_extraction = await asyncio.to_thread(
                verify_payment_screenshot,
                raw,
                file.content_type or "image/jpeg",
                source_module="candidate_payment_proof",
                # Deliberately 0, as on the public booking form: one instalment
                # is a complete, genuine payment. Checking each screenshot
                # against the whole outstanding fee held every part payment
                # for review and left Received at ₹0 (29 Nov: ₹8,000 of
                # ₹20,000). Outstanding is computed from the verified total.
                expected_amount=0,
                entity_id=cid,
                entity_name=existing.get("name") or "",
                candidate_id=cid,
                referrer_id=existing.get("reference") or "",
                referrer_hint=existing.get("reference") or "",
                purpose="candidate_payment",
                payment_scope=(
                    "ROUND"
                    if existing.get("service_type") == "round_wise"
                    else "PROFILE"
                ),
            )
        except Exception as exc:
            logger.exception("Central payment verification failed for candidate proof")
            return {
                "status": "error",
                "message": f"Payment screenshot could not be verified: {exc}",
            }
        from features.payment_fraud_detection import assess_payment_proof
        fraud_check = assess_payment_proof(raw, ai_extraction, candidate_id=cid, candidate_name=existing.get("name") or "")
        if fraud_check["decision"] == "rejected":
            match = (fraud_check.get("duplicate_matches") or [{}])[0]
            return {"status": "error", "message": " ".join(fraud_check["reasons"]), "fraud_check": fraud_check, "duplicate_candidate": match.get("candidate_name")}
        metadata = {
            "sha256": fraud_check["sha256"], "utr_number": fraud_check.get("utr_number") or "",
            "transaction_id": (ai_extraction or {}).get("transaction_id") or "",
            "payment_status": (ai_extraction or {}).get("status") or "",
            "company_payment_verified": bool((ai_extraction or {}).get("company_payment_verified")),
            "booking_eligible": bool((ai_extraction or {}).get("booking_eligible")),
            "verification_state": (ai_extraction or {}).get("verification_state") or "",
            "reason_codes": list((ai_extraction or {}).get("reason_codes") or []),
            "deterministic_reasons": list((ai_extraction or {}).get("deterministic_reasons") or []),
            "receiver_name": (ai_extraction or {}).get("receiver_name") or "",
            "receiver_upi_id": (ai_extraction or {}).get("receiver_upi_id") or "",
            "receiver_phone": (ai_extraction or {}).get("receiver_phone") or "",
            "verified_amount": int((ai_extraction or {}).get("amount") or 0),
            "receiver_account": (ai_extraction or {}).get("receiver_account") or "",
            "receiver_type": (ai_extraction or {}).get("receiver_type") or "unknown",
            "ledger_entry_id": (ai_extraction or {}).get("ledger_entry_id") or "",
            "ledger_action": (ai_extraction or {}).get("ledger_action") or "",
            "ledger_status": (ai_extraction or {}).get("ledger_status") or "",
            "payment_id": (ai_extraction or {}).get("payment_id") or "",
            "evidence_id": (ai_extraction or {}).get("evidence_id") or "",
            "entitlement_id": (ai_extraction or {}).get("entitlement_id") or "",
            "payment_scope": (ai_extraction or {}).get("payment_scope") or "",
            "source_module": "candidate_payment_proof",
            "fraud_decision": fraud_check["decision"], "fraud_reasons": fraud_check["reasons"],
            "fraud_warnings": fraud_check["warnings"], "fraud_checked_at": fraud_check["checked_at"],
        }
        entry = candidate_store.add_payment_proof(
            cid,
            data=raw,
            original_name=file.filename or "",
            mime_type=file.content_type or "",
            note=note or "",
            metadata=metadata,
        )
    except ValueError as e:
        return {"status": "error", "message": str(e)}
    if entry is None:
        return {"status": "error", "message": "Candidate not found"}
    row = _proof_change_row(request, cid)
    # Keep the interactive request deterministic. Calling Ollama here used to
    # hold the browser in "Uploading" for up to 30 minutes.
    if ai_extraction:
        amount = int(ai_extraction.get("amount") or 0)
        status = str(ai_extraction.get("status") or "unknown")
        ai_extraction["narrative"] = (
            f"Ollama detected a payment of ₹{amount:,} with status {status}."
            if amount
            else "Payment proof saved; extracted details require manual review."
        )
    from features import payment_receipts
    resp = {
        "status": "ok", "proof": entry, "candidate": row,
        # The editor updates Received the moment this lands, so the total is
        # correct before Save is ever clicked.
        "payment_summary": payment_receipts.api_summary(row),
    }
    if ai_extraction:
        resp["ai_extraction"] = ai_extraction
    if fraud_check:
        resp["fraud_check"] = fraud_check
    return resp
def _proof_change_row(request: Request, cid: str):
    """The candidate a proof change answers with.

    The editor shows one candidate whose proofs can be stored on several rows
    (a profile's slot rows each hold the screenshots uploaded through them).
    It names the row it shows as `?view=`; the answer is that row as the editor
    shows it, with every proof still held, so deleting one screenshot of three
    leaves the other two on screen and the totals are the whole candidate's
    (24 Nov: the answer was the one row that owned the deleted screenshot, and
    the editor replaced its list with that row's, so the others vanished).
    Without `view`, or a view the session may not see, the answer is as before.
    """
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    view = str(request.query_params.get("view") or "").strip()
    if view:
        row = candidate_store.get_candidate_detail(view)
        if row:
            try:
                assert_candidate_row_access(request, row)
            except Exception:  # noqa: BLE001 - fall back to the owner row
                row = None
        if row:
            return row
    return candidate_store.get_candidate(cid)


@router.get("/candidates/{cid}/proofs/{pid}")
async def candidates_serve_proof(cid: str, pid: str, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Proof not found"}
    assert_candidate_row_access(request, existing)
    hit = candidate_store.get_proof(cid, pid)
    if hit is None:
        return {"status": "error", "message": "Proof not found"}
    path, entry = hit
    return _stored_file_response(path, entry, fallback="payment-proof")
@router.get("/candidates/{cid}/attachments/{attachment_type}/{attachment_id}")
async def candidates_serve_typed_attachment(
    cid: str, attachment_type: str, attachment_id: str, request: Request
):
    from fastapi import HTTPException
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        raise HTTPException(status_code=404, detail="Attachment not found")
    assert_candidate_row_access(request, existing)
    try:
        hit = candidate_store.get_attachment(cid, attachment_id, attachment_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if hit is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    path, entry = hit
    return _stored_file_response(path, entry, fallback="payment-proof")
@router.post("/candidates/{cid}/profile-photo")
async def candidates_upload_profile_photo(
    request: Request,
    cid: str,
    file: UploadFile = File(...),
    attachment_type: str = Form(default=""),
):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store
    from features.candidate_attachments import AttachmentType, parse_attachment_type
    from fastapi import HTTPException

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    try:
        if parse_attachment_type(attachment_type) != AttachmentType.PROFILE_PHOTO:
            raise ValueError("Profile photo upload requires attachment_type=profile_photo")
        entry = candidate_store.set_profile_photo(
            cid,
            data=await file.read(),
            original_name=file.filename or "",
            mime_type=file.content_type or "",
            note="Candidate profile photo",
            metadata={"source_module": "candidate_profile"},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "status": "ok",
        "profile_photo": entry,
        "candidate": candidate_store.get_candidate(cid),
    }
@router.delete("/candidates/{cid}/proofs/{pid}")
async def candidates_delete_proof(cid: str, pid: str, request: Request):
    """Delete one payment proof, every copy of it, as the editor shows it.

    The row in the path is the one the proof names as its owner; `?view=` is
    the candidate on screen. A proof copied onto a slot row can name an owner
    row that has since gone, so the view row stands in for it. A proof whose
    screenshot is lost is a record only, and deleting it never changes a
    payment figure (see `candidate_store.delete_payment_proof`).
    """
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store, payment_receipts

    view = str(request.query_params.get("view") or "").strip()
    existing = candidate_store.get_candidate(cid)
    shown = candidate_store.get_candidate(view) if view and view != cid else None
    if not existing and not shown:
        return {"status": "error", "message": "Proof not found"}
    for row in (existing, shown):
        if row:
            assert_candidate_row_access(request, row)
    result = await asyncio.to_thread(
        candidate_store.delete_payment_proof,
        cid if existing else "", pid,
        view=view, reviewer=_reviewer_name(request),
    )
    if result.get("status") != "deleted":
        return {
            "status": "error",
            "message": result.get("message") or "Proof not found",
            "reason": result.get("reason") or result.get("status") or "",
        }
    row = _proof_change_row(request, cid if existing else view)
    return {
        "status": "ok", "candidate": row,
        "payment_summary": payment_receipts.api_summary(row),
        "deleted": {
            "proof_id": pid,
            "rows": result.get("rows") or [],
            "screenshot_available": bool(result.get("screenshot_available")),
            "financially_unchanged": bool(result.get("financially_unchanged")),
            "audit_entry_id": result.get("audit_entry_id") or "",
        },
    }
def _reviewer_name(request) -> str:
    """Who is making this change, for the audit trail.

    Row access is already enforced by assert_candidate_row_access; this only
    labels the history, so an unnamed session is recorded honestly rather than
    blocking the correction.
    """
    try:
        session = request.session or {}
    except (AssertionError, AttributeError):
        # No session middleware on this request (a scripted or test call):
        # the change is still recorded, under the honest default below.
        session = {}
    for key in ("username", "user", "email"):
        value = str(session.get(key) or "").strip() if hasattr(session, "get") else ""
        if value:
            return value
    return "administrator"


@router.get("/candidates/{cid}/proofs/{pid}/history")
async def candidates_proof_history(cid: str, pid: str, request: Request):
    """Everything that ever happened to one proof, in order."""
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store, payment_evidence_history

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    history = await asyncio.to_thread(
        payment_evidence_history.proof_history, existing, pid
    )
    if history is None:
        return {"status": "error", "message": "Proof not found"}
    return {"status": "ok", "history": history}


@router.post("/candidates/{cid}/proofs/{pid}/archive")
async def candidates_archive_proof(cid: str, pid: str, request: Request, body: dict = None):
    """Retire a broken evidence reference without touching the money.

    Archiving says "this file is gone and we have stopped waiting for it". It
    deliberately changes no financial value: whether the payment happened is a
    separate question from whether its screenshot survived.
    """
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store, payment_receipts
    from features import payment_verification_engine as pve
    from features.candidate_attachments import partition_candidate_attachments

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    reviewer = _reviewer_name(request)
    reason = str((body or {}).get("reason") or "Broken evidence reference archived.")

    proof = next(
        (p for p in partition_candidate_attachments(existing)["payment_proofs"]
         if str(p.get("id")) == pid),
        None,
    )
    if proof is None:
        return {"status": "error", "message": "Proof not found"}

    before = int((candidate_store.get_candidate(cid) or {}).get("payment") or 0)
    updated = await asyncio.to_thread(
        candidate_store.set_proof_file_availability, cid, pid,
        pve.FILE_ARCHIVED, reason, reviewer,
    )
    reference = str(proof.get("utr_number") or proof.get("transaction_id") or "")
    if reference:
        try:
            await asyncio.to_thread(
                pve.mark_file_availability,
                transaction_reference=reference, file_state=pve.FILE_ARCHIVED,
                reason=reason, reviewer=reviewer,
            )
        except ValueError:
            # No single ledger payment carries this reference; the proof-side
            # archive still stands on its own.
            pass
    after = int((candidate_store.get_candidate(cid) or {}).get("payment") or 0)
    row = _proof_change_row(request, cid)
    return {
        "status": "ok", "proof": updated, "candidate": row,
        "payment_summary": payment_receipts.api_summary(row),
        "financially_unchanged": before == after,
    }


@router.post("/candidates/{cid}/proofs/{pid}/replace")
async def candidates_replace_proof(
    request: Request,
    cid: str,
    pid: str,
    file: UploadFile = File(...),
    reason: str = Form(default=""),
    analysis_id: str = Form(default=""),
):
    """Re-upload evidence for a payment whose original file was lost.

    A replacement is a second capture of the same transaction, not a second
    transaction. It stores durably, re-extracts, and updates the payment the
    original proof already belongs to — it never inserts another payment, so no
    duplicate credit can arise. `analysis_id` lets the dashboard follow the AI
    node re-reading it.
    """
    with ai_activity.analysis(analysis_id, kind=ai_activity.PAYMENT_ANALYSIS) as analysis:
        response = await _replace_proof(request, cid, pid, file, reason)
    return ai_activity.with_analysis(response, analysis)


async def _replace_proof(request: Request, cid: str, pid: str, file: UploadFile, reason: str):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store, payment_evidence_store, payment_receipts
    from features import payment_verification_engine as pve
    from features.candidate_attachments import partition_candidate_attachments

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    reviewer = _reviewer_name(request)

    original = next(
        (p for p in partition_candidate_attachments(existing)["payment_proofs"]
         if str(p.get("id")) == pid),
        None,
    )
    if original is None:
        return {"status": "error", "message": "Proof not found"}

    raw = await file.read()
    if not raw:
        return {"status": "error", "message": "The replacement file is empty"}
    mime = file.content_type or "image/jpeg"

    try:
        stored = await asyncio.to_thread(
            payment_evidence_store.store, raw,
            mime_type=mime, original_filename=file.filename or "",
            candidate_id=cid, proof_id=pid,
            upload_source="payment_proof_replacement",
            replaces_checksum=str(original.get("sha256") or ""),
            transaction_reference=str(original.get("utr_number") or ""),
        )
    except (ValueError, RuntimeError) as exc:
        return {"status": "error", "message": f"Could not store the replacement: {exc}"}

    if original.get("sha256") and stored["sha256"] != original.get("sha256"):
        try:
            await asyncio.to_thread(
                payment_evidence_store.link_replacement,
                original_checksum=str(original.get("sha256")),
                replacement_checksum=stored["sha256"],
                reviewer=reviewer,
                reason=reason or "Original evidence file was not retrievable.",
            )
        except ValueError:
            pass

    extraction = {}
    try:
        extraction = await asyncio.to_thread(
            pve.verify_payment_screenshot, raw, mime,
            source_module="payment_proof_replacement",
            entity_id=cid, candidate_id=cid,
            entity_name=str(existing.get("name") or ""),
            referrer_hint=str(existing.get("reference") or ""),
            purpose="candidate_payment", payment_scope="PROFILE",
        )
    except Exception as exc:  # noqa: BLE001 - surfaced to the reviewer verbatim
        return {
            "status": "error",
            "message": f"The replacement was stored but could not be read: {exc}",
            "stored_checksum": stored["sha256"],
        }

    updated = await asyncio.to_thread(
        candidate_store.apply_replacement_proof, cid, pid,
        {
            "sha256": stored["sha256"],
            "storage_key": stored["storage_key"],
            "original_name": file.filename or "",
            "mime_type": mime,
            "size": stored["byte_size"],
            "verified_amount": int(extraction.get("amount") or 0),
            "verification_state": str(extraction.get("verification_state") or ""),
            "utr_number": str(extraction.get("utr_number") or ""),
            "transaction_id": str(extraction.get("transaction_id") or ""),
            "receiver_name": str(extraction.get("receiver_name") or ""),
            "reason_codes": list(extraction.get("reason_codes") or []),
            "deterministic_reasons": list(extraction.get("deterministic_reasons") or []),
            "file_availability": pve.FILE_AVAILABLE,
        },
        reason or "Replacement evidence uploaded.", reviewer,
    )
    if updated is None:
        return {"status": "error", "message": "Proof not found"}

    await asyncio.to_thread(
        candidate_store.recalculate_received_total, cid,
        trigger="proof_replaced", proof_change="replaced", proof_id=pid,
        reviewer=reviewer,
        reason=reason or "Replacement evidence uploaded and verified.",
    )
    row = _proof_change_row(request, cid)
    return {
        "status": "ok", "proof": updated, "candidate": row,
        "payment_summary": payment_receipts.api_summary(row),
        "replacement": {
            "checksum": stored["sha256"],
            "storage_key": stored["storage_key"],
            "deduplicated": stored["deduplicated"],
            "extracted_amount": int(extraction.get("amount") or 0),
            "verification_state": extraction.get("verification_state"),
        },
    }


@router.patch("/candidates/{cid}/proofs/{pid}")
async def candidates_update_proof_note(cid: str, pid: str, body: dict, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Proof not found"}
    assert_candidate_row_access(request, existing)
    note = (body or {}).get("note", "")
    entry = candidate_store.update_proof_note(cid, pid, note)
    if entry is None:
        return {"status": "error", "message": "Proof not found"}
    row = _proof_change_row(request, cid)
    from features import payment_receipts
    return {
        "status": "ok", "proof": entry, "candidate": row,
        "payment_summary": payment_receipts.api_summary(row),
    }
@router.post("/candidates/{cid}/resumes")
async def candidates_upload_resume(
    request: Request,
    cid: str,
    file: UploadFile = File(...),
    note: str = Form(default=""),
    analysis_id: str = Form(default=""),
):
    # A PDF is read by an AI node before it is filed; `analysis_id` lets the
    # dashboard follow which one.
    with ai_activity.analysis(analysis_id, kind=ai_activity.RESUME_ANALYSIS) as analysis:
        response = await _upload_resume(request, cid, file, note)
    return ai_activity.with_analysis(response, analysis)


async def _upload_resume(request: Request, cid: str, file: UploadFile, note: str):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Candidate not found"}
    assert_candidate_row_access(request, existing)
    raw = await file.read()
    mime = file.content_type or ""

    # Classify before storing. Running this afterwards meant a document that
    # is plainly not a resume - an offer letter for a different person - was
    # filed as one and stayed there: the verdict was computed, then only
    # attached to the response.
    ai_extraction = None
    try:
        if "pdf" in mime.lower():
            from features.ollama_resume_extract import extract_resume_with_ollama
            ai_extraction = await asyncio.to_thread(extract_resume_with_ollama, raw, mime)
    except Exception:
        # An unavailable model must never block a genuine resume, so a
        # question that could not be asked counts as no objection.
        ai_extraction = None
    if ai_extraction is not None and ai_extraction.get("is_resume") is False:
        return {
            "status": "error",
            "message": (
                "This file does not look like a resume, so it was not saved. "
                "Upload the candidate's resume instead."
            ),
            "ai_extraction": ai_extraction,
        }

    try:
        entry = candidate_store.add_resume(
            cid,
            data=raw,
            original_name=file.filename or "",
            mime_type=mime,
            note=note or "",
        )
    except ValueError as e:
        return {"status": "error", "message": str(e)}
    if entry is None:
        return {"status": "error", "message": "Candidate not found"}
    resp = {"status": "ok", "resume": entry}
    if ai_extraction and ai_extraction.get("is_resume"):
        resp["ai_extraction"] = ai_extraction
        # Fill what the candidate is missing from this resume -- and only that.
        # See features/resume_autofill: a valid value is never replaced, only an
        # AI reading at sufficient confidence is trusted, and a resume that does
        # not match the candidate is ignored. It must never fail the upload.
        try:
            from features import resume_autofill

            resp["autofill"] = await asyncio.to_thread(
                resume_autofill.apply_autofill, cid, ai_extraction,
                resume_id=str((entry or {}).get("id") or ""),
            )
        except Exception:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).exception("Resume auto-fill failed for candidate %s", cid)
    resp["candidate"] = candidate_store.get_candidate(cid)
    return resp
@router.get("/candidates/{cid}/resumes/{rid}")
async def candidates_serve_resume(cid: str, rid: str, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if existing:
        assert_candidate_row_access(request, existing)
    hit = _resolve_resume_hit(cid, rid)
    if hit is None:
        return {"status": "error", "message": "Resume not found"}
    path, entry = hit
    return _resume_file_response(path, entry, inline=False)
@router.get("/candidates/{cid}/resumes/{rid}/preview")
async def candidates_serve_resume_preview(cid: str, rid: str, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if existing:
        assert_candidate_row_access(request, existing)
    hit = _resolve_resume_hit(cid, rid)
    if hit is None:
        raise HTTPException(status_code=404, detail="Resume not found")
    path, entry = hit
    return _resume_file_response(path, entry, inline=True)
@router.delete("/candidates/{cid}/resumes/{rid}")
async def candidates_delete_resume(cid: str, rid: str, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Resume not found"}
    assert_candidate_row_access(request, existing)
    ok = candidate_store.delete_resume(cid, rid)
    if not ok:
        return {"status": "error", "message": "Resume not found"}
    row = candidate_store.get_candidate(cid)
    return {"status": "ok", "candidate": row}
@router.patch("/candidates/{cid}/resumes/{rid}")
async def candidates_update_resume_note(cid: str, rid: str, body: dict, request: Request):
    from core.dashboard_access import assert_candidate_row_access
    from features import candidate_store

    existing = candidate_store.get_candidate(cid)
    if not existing:
        return {"status": "error", "message": "Resume not found"}
    assert_candidate_row_access(request, existing)
    note = (body or {}).get("note", "")
    entry = candidate_store.update_resume_note(cid, rid, note)
    if entry is None:
        return {"status": "error", "message": "Resume not found"}
    return {"status": "ok", "resume": entry}

"""Candidate booking, gateway webhooks, Messaging delivery and administrator views
for the career-services funnel."""
from datetime import date, datetime
import os
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from core.dashboard_access import is_internal_service_authorized, operator_profile
from core.db.connection import use_postgres
from features import career_funnel as funnel
from features import career_gateway as gateway

router = APIRouter()


def enabled() -> None:
    if os.getenv("CAREER_FUNNEL_ENABLED") != "true" or not use_postgres():
        raise HTTPException(404, "Career funnel is unavailable")


def transition(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except funnel.FunnelPending as error:
        raise HTTPException(409, {"code": "pending", "message": str(error)}) from error
    except funnel.FunnelConflict as error:
        raise HTTPException(409, str(error)) from error
    except gateway.GatewayUnavailable as error:
        raise HTTPException(503, str(error)) from error


def require_service(request: Request) -> None:
    if not is_internal_service_authorized(request):
        raise HTTPException(403, "Invalid service credential")


class Enquiry(BaseModel):
    id: UUID
    source: Literal["telegram", "whatsapp", "referral"]
    source_code: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    consent_channel: Literal["telegram", "whatsapp"] | None = None
    consent_notice_version: int = Field(default=1, ge=1, le=1000)
    consented_at: AwareDatetime
    qualified_at: AwareDatetime | None = None
    target_role: str = Field(default="", max_length=100)
    timeline: str = Field(default="", max_length=40)
    withdrawn: bool = False
    erase: bool = False
    merged_into: UUID | None = None
    contact_slot: str | None = Field(default=None, max_length=80)
    contact_user_id: int | None = Field(default=None, ge=-(2**53-1), le=2**53-1)

    @model_validator(mode="after")
    def chronology(self):
        if self.qualified_at and self.qualified_at < self.consented_at:
            raise ValueError("Qualification precedes consent")
        if self.merged_into == self.id:
            raise ValueError("An enquiry cannot merge into itself")
        return self


class Claim(BaseModel):
    limit: int = Field(default=25, ge=1, le=100)


class Ack(BaseModel):
    claim_token: str = Field(min_length=32, max_length=32)
    outcome: Literal["delivered", "failed", "window_closed", "withdrawn", "uncertain", "undeliverable"]


class Booking(BaseModel):
    token: str = Field(min_length=100, max_length=110)
    starts_at: AwareDatetime | None = None
    cancel: bool = False


class Slots(BaseModel):
    host: str = Field(min_length=1, max_length=80)
    meeting_url: str = Field(min_length=12, max_length=350)
    starts_at: list[AwareDatetime] = Field(min_length=1, max_length=400)


class Schedule(BaseModel):
    host: str = Field(min_length=1, max_length=80)
    meeting_url: str = Field(min_length=12, max_length=350)
    first_day: date
    last_day: date
    weekdays: list[int] = Field(min_length=1, max_length=7)
    times: list[str] = Field(min_length=1, max_length=24)


class Quote(BaseModel):
    offer: str = Field(min_length=1, max_length=50)
    customer_name: str = Field(min_length=2, max_length=80)


# ---------------------------------------------------------------- service-to-service

@router.post("/internal/v1/career-enquiries", dependencies=[Depends(enabled), Depends(require_service)],
             include_in_schema=False)
def ingest_enquiry(body: Enquiry):
    return transition(funnel.upsert_lead, body.model_dump())


@router.get("/internal/v1/career-funnel/contract", dependencies=[Depends(enabled), Depends(require_service)],
            include_in_schema=False)
def contract():
    return {"contract": funnel.CONTRACT_VERSION}


@router.post("/internal/v1/career-notifications/claim", dependencies=[Depends(enabled), Depends(require_service)],
             include_in_schema=False)
def claim(body: Claim):
    return {"notifications": funnel.claim_notifications(body.limit), "contract": funnel.CONTRACT_VERSION}


@router.post("/internal/v1/career-notifications/{notification_id}/ack",
             dependencies=[Depends(enabled), Depends(require_service)], include_in_schema=False)
def ack(notification_id: int, body: Ack):
    transition(funnel.ack_notification, notification_id, body.claim_token, body.outcome)
    return {"ok": True}


# ---------------------------------------------------------------- public

@router.post("/public/career-consultation", dependencies=[Depends(enabled)])
def consultation(body: Booking, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return transition(funnel.book_or_list, body.token, body.starts_at, cancel=body.cancel)


@router.post("/public/career-payments/razorpay-webhook", dependencies=[Depends(enabled)], include_in_schema=False)
async def razorpay_webhook(request: Request):
    raw = await request.body()
    if len(raw) > 512 * 1024:
        raise HTTPException(413, "Webhook too large")
    try:
        return await run_in_threadpool(
            funnel.handle_webhook, raw, request.headers.get("X-Razorpay-Signature", ""),
            request.headers.get("X-Razorpay-Event-Id", ""),
        )
    except PermissionError as error:
        raise HTTPException(401, str(error)) from error
    except gateway.GatewayUnavailable as error:
        # A non-2xx answer makes the gateway retry the webhook later.
        raise HTTPException(503, str(error)) from error
    except funnel.FunnelConflict as error:
        raise HTTPException(400, str(error)) from error


# ---------------------------------------------------------------- administrator

def require_revenue_admin(request: Request) -> None:
    profile = operator_profile(request)
    if profile.get("role") != "admin" or not profile.get("username"):
        raise HTTPException(403, "Revenue administrator access required")


admin = [Depends(require_revenue_admin), Depends(enabled)]


@router.get("/career-funnel/dashboard", dependencies=admin)
def dashboard(response: Response, month: date | None = None):
    response.headers["Cache-Control"] = "no-store"
    today = datetime.now(funnel.IST).date()
    return funnel.dashboard(month or today, today=today)


@router.get("/career-funnel/leads", dependencies=admin)
def leads(response: Response, q: str = Query("", max_length=100), status: str = "",
          needs_staff: bool = False, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100)):
    response.headers["Cache-Control"] = "no-store"
    return transition(funnel.list_leads, q=q, status=status, needs_staff=needs_staff,
                      page=page, page_size=page_size)


@router.post("/career-funnel/slots", dependencies=admin)
def add_slots(body: Slots):
    return transition(funnel.schedule_slots, body.host, body.meeting_url, list(body.starts_at))


@router.post("/career-funnel/slots/schedule", dependencies=admin)
def add_schedule(body: Schedule):
    if any(day not in range(7) for day in body.weekdays):
        raise HTTPException(422, "Weekdays are 0 (Monday) to 6 (Sunday)")
    starts = transition(funnel.expand_schedule, body.first_day, body.last_day, body.weekdays, body.times)
    return transition(funnel.schedule_slots, body.host, body.meeting_url, starts)


@router.post("/career-funnel/slots/{slot_id}/{action}", dependencies=admin)
def change_slot(slot_id: int, action: Literal["complete", "no_show", "cancel"]):
    transition(funnel.change_slot, slot_id, action)
    return {"ok": True}


@router.post("/career-funnel/leads/{lead_id}/quote", dependencies=admin)
def quote(lead_id: UUID, body: Quote):
    return transition(funnel.quote, lead_id, body.offer, body.customer_name)


@router.post("/career-funnel/quotes/{quote_id}/cancel", dependencies=admin)
def cancel_quote(quote_id: UUID):
    transition(funnel.cancel_quote, quote_id)
    return {"ok": True}


@router.post("/career-funnel/quotes/{quote_id}/reconcile", dependencies=admin)
def reconcile(quote_id: UUID):
    return {"status": transition(funnel.reconcile_quote, quote_id)}


@router.post("/career-funnel/maintenance", dependencies=admin)
async def run_maintenance():
    return await run_in_threadpool(transition, funnel.maintenance)

"""Candidate booking and administrator views for the career-services funnel."""
from datetime import date, datetime
import os
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from starlette.concurrency import run_in_threadpool
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from core.dashboard_access import is_internal_service_authorized, operator_profile
from core.db.connection import use_postgres
from features import career_funnel as funnel

router = APIRouter()


def enabled() -> None:
    if os.getenv("CAREER_FUNNEL_ENABLED") != "true" or not use_postgres():
        raise HTTPException(404, "Career funnel is unavailable")


def transition(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except funnel.FunnelConflict as error:
        raise HTTPException(409, str(error)) from error


class Enquiry(BaseModel):
    id: UUID
    source: Literal["telegram", "whatsapp", "referral"]
    source_code: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    consented_at: AwareDatetime
    qualified_at: AwareDatetime | None = None
    target_role: str = Field(default="", max_length=100)
    withdrawn: bool = False
    contact_slot: str | None = Field(default=None, max_length=80)
    contact_user_id: int | None = Field(default=None, ge=-(2**53-1), le=2**53-1)

    @model_validator(mode="after")
    def chronology(self):
        if self.qualified_at and self.qualified_at < self.consented_at:
            raise ValueError("Qualification precedes consent")
        return self


class Booking(BaseModel):
    token: str = Field(min_length=100, max_length=110)
    starts_at: AwareDatetime | None = None
    cancel: bool = False


class Slot(BaseModel):
    starts_at: AwareDatetime


class AvailableSlot(Slot):
    meeting_url: str = Field(min_length=12, max_length=350)


class Quote(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=160)
    offer: str = Field(min_length=1, max_length=50)


class Receipt(BaseModel):
    ledger_entry_id: str = Field(pattern=r"^le_[a-f0-9]{16}$")


@router.post("/internal/v1/career-enquiries", dependencies=[Depends(enabled)], include_in_schema=False)
def ingest_enquiry(request: Request, body: Enquiry):
    if not is_internal_service_authorized(request):
        raise HTTPException(403, "Invalid service credential")
    return funnel.upsert_lead(body.model_dump())


@router.post("/public/career-consultation", dependencies=[Depends(enabled)])
def consultation(body: Booking, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return transition(funnel.book_or_list, body.token, body.starts_at, cancel=body.cancel)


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


@router.post("/career-funnel/slots", dependencies=admin)
def add_slot(body: AvailableSlot):
    transition(funnel.schedule_slot, body.starts_at, body.meeting_url)
    return {"ok": True}


@router.post("/career-funnel/slots/{action}", dependencies=admin)
def change_slot(action: Literal["complete", "cancel"], body: Slot):
    transition(funnel.change_slot, body.starts_at, complete=action == "complete")
    return {"ok": True}


@router.post("/career-funnel/leads/{lead_id}/quote", dependencies=admin)
def quote(lead_id: UUID, body: Quote):
    transition(funnel.quote, lead_id, body.candidate_id.strip(), body.offer)
    return {"ok": True}


@router.post("/career-funnel/leads/{lead_id}/receipt", dependencies=admin)
def receipt(lead_id: UUID, body: Receipt):
    transition(funnel.link_receipt, lead_id, body.ledger_entry_id)
    return {"ok": True}


@router.post("/career-funnel/leads/{lead_id}/verify-receipt", dependencies=admin)
async def verify_receipt(lead_id: UUID, file: UploadFile):
    limit = int(os.getenv("PAYMENT_EVIDENCE_MAX_BYTES", str(10 * 1024 * 1024)))
    raw = await file.read(limit + 1)
    if not raw or len(raw) > limit:
        raise HTTPException(400, "Receipt file is empty or too large")
    return await run_in_threadpool(
        transition, funnel.verify_career_receipt, lead_id, raw, file.content_type or "",
    )

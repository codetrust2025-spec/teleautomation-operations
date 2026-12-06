"""Consultation bookings and verified career-service collections on Operations."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg2.extras import RealDictCursor

from core.db.connection import get_connection
from features import candidate_store, payment_verification_engine, test_record_exclusions

IST = ZoneInfo("Asia/Kolkata")
OFFER_NAMES = {
    "resume_review": "Resume review",
    "career_coaching": "Career coaching",
    "mock_interview": "Mock interview practice",
}
FEE_TYPES = {"CANDIDATE_FEE_RECEIVED_BY_COMPANY", "CANDIDATE_FEE_RECEIVED_BY_REFERRER"}
BOOKING_WINDOW = timedelta(days=14)


class FunnelConflict(ValueError):
    """The requested lifecycle transition is unavailable."""


def approved_catalogue() -> dict:
    try:
        configured = json.loads(os.getenv("CAREER_APPROVED_OFFERS") or "{}")
    except ValueError:
        return {}
    if not isinstance(configured, dict):
        return {}
    result = {}
    for code, entry in configured.items():
        if code not in OFFER_NAMES or not isinstance(entry, dict):
            continue
        price, share = entry.get("price_minor"), entry.get("company_share_minor")
        reference = entry.get("approval_reference")
        if (
            type(price) is int and type(share) is int
            and 0 < share <= price <= 100_000_000 and price % 100 == 0
            and isinstance(reference, str) and 0 < len(reference.strip()) <= 160
        ):
            result[code] = {
                "label": OFFER_NAMES[code], "price_minor": price,
                "company_share_minor": share, "approval_reference": reference.strip(),
            }
    return result


def _booking_token(lead_id: str) -> str | None:
    key = os.getenv("CAREER_BOOKING_SECRET", "").strip()
    if len(key) < 32:
        return None
    signature = hmac.new(key.encode(), f"career-consultation:v1:{lead_id}".encode(), hashlib.sha256)
    return f"{lead_id}.{signature.hexdigest()}"


def _verified_token(token: str) -> str:
    lead_id, separator, _ = token.partition(".")
    try:
        lead_id = str(UUID(lead_id))
    except ValueError:
        raise FunnelConflict("Invalid booking link") from None
    expected = _booking_token(lead_id)
    if not separator or expected is None or not hmac.compare_digest(expected, token):
        raise FunnelConflict("Invalid booking link")
    return lead_id


def upsert_lead(data: dict) -> dict:
    lead_id = str(data["id"])
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO career_funnel_leads AS lead
                (id, source, source_code, consented_at, qualified_at, target_role, withdrawn, contact_slot, contact_user_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO UPDATE SET
                qualified_at = COALESCE(lead.qualified_at, EXCLUDED.qualified_at),
                target_role = CASE WHEN lead.qualified_at IS NULL THEN EXCLUDED.target_role
                                   ELSE lead.target_role END,
                contact_slot = COALESCE(lead.contact_slot, EXCLUDED.contact_slot),
                contact_user_id = COALESCE(lead.contact_user_id, EXCLUDED.contact_user_id),
                withdrawn = lead.withdrawn OR EXCLUDED.withdrawn
            RETURNING withdrawn, qualified_at, consented_at
            """,
            (lead_id, data["source"], data["source_code"], data["consented_at"],
             data["qualified_at"], data["target_role"], data["withdrawn"],
             data["contact_slot"], data["contact_user_id"]),
        )
        withdrawn, qualified_at, consented_at = cur.fetchone()
        cur.execute("SELECT starts_at FROM career_consultation_slots WHERE lead_id = %s", (lead_id,))
        booked = cur.fetchone()
        cur.execute("""SELECT EXISTS (
            SELECT 1 FROM career_consultation_slots WHERE starts_at > NOW()
            AND lead_id IS NULL AND NOT cancelled)""")
        available = cur.fetchone()[0]
    eligible = (
        bool(qualified_at) and not withdrawn and not booked and available
        and datetime.now(timezone.utc) < consented_at + BOOKING_WINDOW
    )
    return {
        "booked": bool(booked), "withdrawn": withdrawn,
        "booking_token": _booking_token(lead_id) if eligible else None,
    }


def schedule_slot(starts_at: datetime, meeting_url: str) -> None:
    now = datetime.now(timezone.utc)
    if (
        starts_at <= now or starts_at > now + timedelta(days=60)
        or starts_at.minute not in (0, 30) or starts_at.second or starts_at.microsecond
    ):
        raise FunnelConflict("Use a future half-hour slot within the next 60 days")
    url = urlsplit(meeting_url)
    if (
        url.scheme != "https" or not url.hostname
        or not (url.hostname == "meet.google.com" or url.hostname.endswith(".zoom.us") or url.hostname == "zoom.us")
        or url.username or url.password or not url.path.strip("/")
    ):
        raise FunnelConflict("Use a valid HTTPS Meet or Zoom consultation link")
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO career_consultation_slots(starts_at,meeting_url) VALUES (%s,%s) ON CONFLICT DO NOTHING",
            (starts_at, meeting_url),
        )
        if not cur.rowcount:
            raise FunnelConflict("A consultation slot already exists at this time")


def book_or_list(token: str, starts_at: datetime | None = None, *, cancel: bool = False) -> dict:
    lead_id = _verified_token(token)
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT withdrawn, qualified_at, consented_at FROM career_funnel_leads WHERE id=%s FOR UPDATE", (lead_id,))
        lead = cur.fetchone()
        if not lead or not lead["qualified_at"] or datetime.now(timezone.utc) >= lead["consented_at"] + BOOKING_WINDOW:
            raise FunnelConflict("This booking link is no longer active")
        cur.execute("SELECT starts_at,completed_at,meeting_url FROM career_consultation_slots WHERE lead_id=%s FOR UPDATE", (lead_id,))
        existing = cur.fetchone()
        if cancel:
            if existing and (existing["completed_at"] or existing["starts_at"] <= datetime.now(timezone.utc)):
                raise FunnelConflict("This consultation has already started")
            cur.execute("UPDATE career_consultation_slots SET lead_id=NULL, booked_at=NULL WHERE lead_id=%s", (lead_id,))
            existing = None
        elif starts_at is not None and not existing:
            if lead["withdrawn"]:
                raise FunnelConflict("This booking link is no longer active")
            cur.execute(
                """UPDATE career_consultation_slots SET lead_id=%s, booked_at=NOW()
                WHERE starts_at=%s AND starts_at>NOW() AND NOT cancelled AND lead_id IS NULL
                RETURNING starts_at, completed_at, meeting_url""",
                (lead_id, starts_at),
            )
            existing = cur.fetchone()
            if not existing:
                raise FunnelConflict("This time was taken. Choose another time.")
        cur.execute("""SELECT starts_at FROM career_consultation_slots
            WHERE starts_at>NOW() AND starts_at<=NOW() + INTERVAL '14 days'
            AND NOT cancelled AND lead_id IS NULL ORDER BY starts_at LIMIT 60""")
        slots = [] if lead["withdrawn"] else [r["starts_at"] for r in cur.fetchall()]
    return {"booking": existing, "slots": slots, "duration_minutes": 30}


def change_slot(starts_at: datetime, *, complete: bool) -> None:
    with get_connection() as conn, conn.cursor() as cur:
        if complete:
            cur.execute("""UPDATE career_consultation_slots SET completed_at=COALESCE(completed_at, NOW())
                WHERE starts_at=%s AND starts_at<=NOW() AND NOT cancelled AND lead_id IS NOT NULL""", (starts_at,))
        else:
            cur.execute("""UPDATE career_consultation_slots SET cancelled=TRUE, lead_id=NULL, booked_at=NULL
                WHERE starts_at=%s AND completed_at IS NULL""", (starts_at,))
        if not cur.rowcount:
            raise FunnelConflict("This consultation cannot be changed")


def quote(lead_id: UUID, candidate_id: str, offer_code: str) -> None:
    terms = approved_catalogue().get(offer_code)
    if not terms:
        raise FunnelConflict("Select an approved career service")
    if not candidate_store.get_candidate(candidate_id) or candidate_id in test_record_exclusions.excluded_ids():
        raise FunnelConflict("Select a candidate record eligible for live financial reporting")
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT candidate_id FROM career_funnel_leads WHERE id=%s FOR UPDATE", (str(lead_id),))
        lead = cur.fetchone()
        if not lead or lead[0]:
            raise FunnelConflict("This enquiry is unavailable or already has an approved quote")
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (candidate_id,))
        cur.execute("SELECT 1 FROM career_funnel_leads WHERE candidate_id=%s", (candidate_id,))
        if cur.fetchone():
            raise FunnelConflict("The candidate already belongs to another enquiry")
        cur.execute("""UPDATE career_funnel_leads SET candidate_id=%s, offer_code=%s, price_minor=%s,
            expected_company_share_minor=%s, approval_reference=%s, quoted_at=NOW() WHERE id=%s
            AND NOT withdrawn AND EXISTS (SELECT 1 FROM career_consultation_slots
                WHERE lead_id=career_funnel_leads.id AND completed_at IS NOT NULL)""",
            (candidate_id, offer_code, terms["price_minor"], terms["company_share_minor"],
             terms["approval_reference"], str(lead_id)))
        if not cur.rowcount:
            raise FunnelConflict("Complete the consultation before recording a quote")


def _posted_fee(row: dict) -> bool:
    return (
        row.get("transaction_type") in FEE_TYPES and row.get("status") == "posted"
        and (row.get("audit_metadata") or {}).get("verification_state")
        in {"VERIFIED_COMPANY_PAYMENT", "VERIFIED_REFERRER_PAYMENT"}
        and row.get("currency") == "INR"
        and bool(row.get("payment_id"))
    )


def _ledger() -> list[dict] | None:
    if not payment_verification_engine.ledger_available():
        return None
    return payment_verification_engine.ledger_entries()


def _ledger_time(row: dict) -> datetime | None:
    try:
        value = datetime.fromisoformat(row.get("created_at") or "")
        return value if value.tzinfo else None
    except (TypeError, ValueError):
        return None


def link_receipt(lead_id: UUID, ledger_entry_id: str) -> None:
    ledger = _ledger()
    if ledger is None:
        raise FunnelConflict("The verification ledger is unavailable")
    entry = next((r for r in ledger if r.get("ledger_entry_id") == ledger_entry_id), {})
    if (
        not _posted_fee(entry)
        or any(r.get("reversal_of_entry_id") == ledger_entry_id and r.get("status") == "posted" for r in ledger)
    ):
        raise FunnelConflict("Select a verified, unreversed candidate fee")
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM career_funnel_leads WHERE id=%s FOR UPDATE", (str(lead_id),))
        lead = cur.fetchone()
        verified_at = _ledger_time(entry)
        if (
            not lead or not lead["candidate_id"] or lead["candidate_id"] != entry.get("candidate_id")
            or lead["candidate_id"] in test_record_exclusions.excluded_ids()
            or not verified_at or verified_at < lead["quoted_at"]
            or entry.get("gross_amount_minor") != lead["price_minor"]
        ):
            raise FunnelConflict("Receipt must match the quoted candidate, amount and quote date")
        cur.execute("SELECT ledger_entry_id FROM career_funnel_receipts WHERE lead_id=%s", (str(lead_id),))
        earlier = {row["ledger_entry_id"] for row in cur.fetchall()}
        if ledger_entry_id in earlier:
            return
        reversed_ids = {r.get("reversal_of_entry_id") for r in ledger if r.get("status") == "posted"}
        if earlier - reversed_ids:
            raise FunnelConflict("This quote already has a verified receipt")
        cur.execute("""INSERT INTO career_funnel_receipts (ledger_entry_id,payment_id,lead_id)
            VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING lead_id""",
            (ledger_entry_id, entry["payment_id"], str(lead_id)))
        if cur.fetchone():
            return
        cur.execute("SELECT lead_id FROM career_funnel_receipts WHERE ledger_entry_id=%s", (ledger_entry_id,))
        previous = cur.fetchone()
        if not previous or str(previous["lead_id"]) != str(lead_id):
            raise FunnelConflict("This transfer already belongs to another quote")



def verify_career_receipt(lead_id: UUID, raw: bytes, mime: str) -> dict:
    """Verify a submitted receipt in the existing engine against the frozen quote."""
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT candidate_id,price_minor FROM career_funnel_leads WHERE id=%s",
            (str(lead_id),),
        )
        quote_row = cur.fetchone()
    if not quote_row or not quote_row["candidate_id"]:
        raise FunnelConflict("Record an approved quote first")
    candidate_id = quote_row["candidate_id"]
    candidate = candidate_store.get_candidate(candidate_id)
    if not candidate or candidate_id in test_record_exclusions.excluded_ids():
        raise FunnelConflict("Candidate is unavailable for reconciliation")
    if quote_row["price_minor"] % 100:
        raise FunnelConflict("Receipt verification requires a whole-rupee approved price")
    try:
        result = payment_verification_engine.verify_payment_screenshot(
            raw, mime, source_module="career_funnel", source_entity_type="career_quote",
            entity_id=str(lead_id), entity_name=candidate.get("name") or "",
            candidate_id=candidate_id, purpose="candidate_payment",
            referrer_id=candidate.get("reference") or "",
            referrer_hint=candidate.get("reference") or "",
            expected_amount=quote_row["price_minor"] // 100,
        )
    except ValueError as error:
        raise FunnelConflict("The receipt could not be accepted by the payment verifier") from error
    receipt_id = result.get("ledger_entry_id")
    if not receipt_id:
        return {"payment_status": "needs_review"}
    link_receipt(lead_id, receipt_id)
    return {"payment_status": "verified"}

def dashboard(month: date, *, today: date | None = None) -> dict:
    today = today or datetime.now(IST).date()
    month = month.replace(day=1)
    end = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
    ledger = _ledger()
    entries = {r["ledger_entry_id"]: r for r in ledger or [] if r.get("ledger_entry_id")}
    reversals = defaultdict(list)
    for row in entries.values():
        if row.get("transaction_type") == "REVERSAL" and row.get("status") == "posted":
            reversals[row.get("reversal_of_entry_id")].append(row)
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""SELECT lead.*, slot.starts_at, slot.completed_at FROM career_funnel_leads lead
            LEFT JOIN career_consultation_slots slot ON lead.id=slot.lead_id
            ORDER BY lead.consented_at DESC""")
        leads = cur.fetchall()
        cur.execute("SELECT lead_id, ledger_entry_id FROM career_funnel_receipts")
        links = defaultdict(list)
        for row in cur.fetchall():
            links[row["lead_id"]].append(row["ledger_entry_id"])
        cur.execute("""SELECT starts_at, lead_id, completed_at, meeting_url FROM career_consultation_slots
            WHERE NOT cancelled AND (starts_at > NOW() OR (lead_id IS NOT NULL AND completed_at IS NULL))
            ORDER BY starts_at LIMIT 100""")
        slots = cur.fetchall()
    empty = {"enquiries": 0, "qualified": 0, "booked": 0, "completed": 0, "cohort_paid": 0,
             "payers": 0, "pending": 0, "company_share_minor": 0, "approved_share_minor": 0,
             "gross_minor": 0}
    by_source = defaultdict(lambda: dict(empty))
    new_today = 0
    missing = 0
    exclusions = test_record_exclusions.excluded_ids()
    for lead in leads:
        bucket = by_source[lead["source"]]
        consent_day = lead["consented_at"].astimezone(IST).date()
        qualified = lead["qualified_at"]
        in_cohort = bool(qualified and month <= qualified.astimezone(IST).date() < end)
        new_today += int(consent_day == today)
        bucket["enquiries"] += int(month <= consent_day < end)
        bucket["qualified"] += int(in_cohort)
        bucket["booked"] += int(in_cohort and lead["starts_at"] is not None)
        bucket["completed"] += int(in_cohort and lead["completed_at"] is not None)
        eligible = lead["candidate_id"] and lead["candidate_id"] not in exclusions
        active_paid = False
        paid_in_month = False
        missing_for_lead = False
        for entry_id in links[lead["id"]]:
            row = entries.get(entry_id, {})
            when = _ledger_time(row)
            if not eligible or not when or not _posted_fee(row):
                missing += 1
                missing_for_lead = True
                continue
            reversed_rows = reversals[entry_id]
            active_paid |= not bool(reversed_rows)
            if month <= when.astimezone(IST).date() < end:
                paid_in_month |= not bool(reversed_rows)
                bucket["gross_minor"] += int(row["gross_amount_minor"])
                bucket["company_share_minor"] += int(row["company_share_minor"])
                bucket["approved_share_minor"] += int(lead["expected_company_share_minor"])
            for reversal in reversed_rows:
                reversed_at = _ledger_time(reversal)
                if reversed_at and month <= reversed_at.astimezone(IST).date() < end:
                    bucket["gross_minor"] += int(reversal["gross_amount_minor"])
                    bucket["company_share_minor"] += int(reversal["company_share_minor"])
                    bucket["approved_share_minor"] -= int(lead["expected_company_share_minor"])
        bucket["payers"] += int(paid_in_month)
        bucket["cohort_paid"] += int(in_cohort and active_paid)
        bucket["pending"] += int(bool(eligible) and not active_paid)
        lead["payment_status"] = (
            "unavailable" if ledger is None or missing_for_lead
            else "verified" if active_paid else "pending" if eligible else "unquoted"
        )
    totals = {key: sum(bucket[key] for bucket in by_source.values()) for key in empty}
    financial_unavailable = ledger is None or bool(missing)
    if financial_unavailable:
        for bucket in [totals, *by_source.values()]:
            for key in ("payers", "cohort_paid", "company_share_minor", "approved_share_minor", "gross_minor", "pending"):
                bucket[key] = None
    return {
        "month": month.isoformat()[:7], "new_today": new_today, "totals": totals,
        "by_source": dict(by_source), "leads": leads[:200], "slots": slots,
        "ledger_available": not financial_unavailable, "unreconciled_receipts": missing,
        "offers": approved_catalogue(),
    }

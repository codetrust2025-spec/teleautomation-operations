"""Career-services funnel: consented enquiries → consultations → approved quotes →
gateway-verified payments, with candidate notifications delivered by Messaging.

Money is recorded only from the payment gateway's own API (see career_gateway),
against a quote frozen from owner-approved terms. Nothing here reads or writes
the candidate store or the screenshot payment ledger, so career-service revenue
stays separate from every other service line.
"""
from __future__ import annotations

import json
import hashlib
import hmac
import math
import os
import secrets
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from psycopg2.extras import Json, RealDictCursor

from core.db.connection import get_connection
from features import career_gateway as gateway

IST = ZoneInfo("Asia/Kolkata")
OFFER_NAMES = {
    "resume_review": "Resume review",
    "career_coaching": "Career coaching",
    "mock_interview": "Mock interview practice",
}
CONTRACT_VERSION = 2
BOOKING_WINDOW = timedelta(days=14)
NO_SHOW_REBOOK_WINDOW = timedelta(days=7)
PAYMENT_REMINDER_DELAY = timedelta(hours=48)
CLAIM_TIMEOUT = timedelta(minutes=30)
MAX_ATTEMPTS = 3
BOOKING_KINDS = ("booking_confirmed", "booking_reminder_24h", "booking_reminder_1h")
REBOOK_KINDS = ("slots_available", "booking_cancelled", "no_show_rebook")
QUOTE_KINDS = ("quote", "payment_reminder")
ACK_OUTCOMES = {"delivered", "failed", "window_closed", "withdrawn", "uncertain", "undeliverable"}
NEEDS_STAFF = ("window_closed", "failed", "uncertain", "undeliverable", "unacknowledged")


class FunnelConflict(ValueError):
    """The requested lifecycle transition is unavailable."""


class FunnelPending(FunnelConflict):
    """A record this one depends on has not arrived yet; retry later."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def monthly_target_minor() -> int:
    try:
        return max(0, int(os.getenv("CAREER_MONTHLY_TARGET_MINOR", "50000000")))
    except ValueError:
        return 50_000_000


# --------------------------------------------------------------------------- terms

def approved_catalogue() -> dict:
    """Owner-approved terms. Nothing is sellable until a price is approved here."""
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
        price = entry.get("price_minor")
        commission = entry.get("referral_commission_minor", 0)
        reference = entry.get("approval_reference")
        partial = entry.get("accept_partial", False)
        first_min = entry.get("first_min_partial_minor")
        if not (
            type(price) is int and 0 < price <= 100_000_000 and price % 100 == 0
            and type(commission) is int and 0 <= commission <= price
            and isinstance(reference, str) and 0 < len(reference.strip()) <= 160
            and isinstance(partial, bool)
            and (first_min is None or (type(first_min) is int and 100 <= first_min < price))
        ):
            continue
        result[code] = {
            "label": OFFER_NAMES[code], "price_minor": price,
            "referral_commission_minor": commission,
            "direct_company_share_minor": price,
            "referral_company_share_minor": price - commission,
            "approval_reference": reference.strip(),
            "accept_partial": partial, "first_min_partial_minor": first_min if partial else None,
        }
    return result


# --------------------------------------------------------------------------- links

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


def booking_link(lead_id: str) -> str | None:
    base = os.getenv("OPERATIONS_PUBLIC_URL", "").strip().rstrip("/")
    token = _booking_token(str(lead_id))
    origin = urlsplit(base)
    if not token or origin.scheme != "https" or not origin.hostname or origin.path:
        return None
    return f"{base}/career-consultation#{token}"


# --------------------------------------------------------------------------- notifications

def _enqueue(cur, lead_id, kind: str, dedupe_key: str, payload: dict | None = None,
             not_before: datetime | None = None) -> None:
    cur.execute(
        """INSERT INTO career_notifications (lead_id, kind, dedupe_key, payload, not_before)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT (dedupe_key) DO NOTHING""",
        (str(lead_id), kind, dedupe_key, Json(payload or {}), not_before or _now()),
    )


def _supersede(cur, lead_id, kinds: tuple[str, ...] | None = None) -> None:
    if kinds is None:
        cur.execute(
            """UPDATE career_notifications SET finished_at=NOW(), outcome='superseded'
            WHERE lead_id=%s AND finished_at IS NULL AND claimed_at IS NULL""", (str(lead_id),))
    else:
        cur.execute(
            """UPDATE career_notifications SET finished_at=NOW(), outcome='superseded'
            WHERE lead_id=%s AND kind = ANY(%s) AND finished_at IS NULL AND claimed_at IS NULL""",
            (str(lead_id), list(kinds)))


def _enqueue_booking_messages(cur, lead_id, slot: dict) -> None:
    starts = slot["starts_at"]
    stamp = slot["booked_at"].isoformat()
    payload = {"slot_id": slot["id"], "starts_at": starts.isoformat(), "meeting_url": slot["meeting_url"],
               "booking_link": booking_link(lead_id)}
    _supersede(cur, lead_id, BOOKING_KINDS + REBOOK_KINDS)
    _enqueue(cur, lead_id, "booking_confirmed", f"confirm:{slot['id']}:{stamp}", payload)
    now = _now()
    if starts - timedelta(hours=24) > now + timedelta(minutes=30):
        _enqueue(cur, lead_id, "booking_reminder_24h", f"remind24:{slot['id']}:{stamp}", payload,
                 starts - timedelta(hours=24))
    if starts - timedelta(hours=1) > now:
        _enqueue(cur, lead_id, "booking_reminder_1h", f"remind1:{slot['id']}:{stamp}", payload,
                 starts - timedelta(hours=1))


# --------------------------------------------------------------------------- enquiries

def _anonymise(cur, lead_id: str) -> None:
    cur.execute(
        """UPDATE career_funnel_leads SET target_role='', timeline='', contact_slot=NULL,
        contact_user_id=NULL, erased_at=COALESCE(erased_at, NOW()), waitlisted_at=NULL WHERE id=%s""",
        (lead_id,))
    cur.execute(
        """UPDATE career_consultation_slots SET lead_id=NULL, booked_at=NULL
        WHERE lead_id=%s AND starts_at>NOW() AND cancelled_at IS NULL AND completed_at IS NULL
        AND no_show_at IS NULL""", (lead_id,))
    _supersede(cur, lead_id)


def _live_booking(cur, lead_id: str) -> dict | None:
    cur.execute(
        """SELECT id, starts_at, booked_at, completed_at, meeting_url FROM career_consultation_slots
        WHERE lead_id=%s AND cancelled_at IS NULL AND no_show_at IS NULL FOR UPDATE""", (lead_id,))
    return cur.fetchone()


def _free_slot_exists(cur, until: datetime) -> bool:
    cur.execute(
        """SELECT EXISTS (SELECT 1 FROM career_consultation_slots WHERE starts_at>NOW()
        AND starts_at<=%s AND lead_id IS NULL AND cancelled_at IS NULL)""", (until,))
    return cur.fetchone()["exists"]


def upsert_lead(data: dict) -> dict:
    lead_id = str(data["id"])
    merged_into = str(data["merged_into"]) if data.get("merged_into") else None
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        if merged_into:
            cur.execute("SELECT id FROM career_funnel_leads WHERE id=%s FOR UPDATE", (merged_into,))
            if not cur.fetchone():
                raise FunnelPending("The surviving enquiry has not been received yet")
        cur.execute(
            """
            INSERT INTO career_funnel_leads AS lead
                (id, source, source_code, consent_channel, consent_notice_version, consented_at,
                 qualified_at, target_role, timeline, withdrawn, contact_slot, contact_user_id,
                 merged_into, booking_open_until)
            VALUES (%(id)s,%(source)s,%(source_code)s,%(consent_channel)s,%(notice)s,%(consented_at)s,
                    %(qualified_at)s,%(target_role)s,%(timeline)s,%(withdrawn)s,%(contact_slot)s,
                    %(contact_user_id)s,%(merged_into)s,%(consented_at)s::timestamptz + INTERVAL '14 days')
            ON CONFLICT (id) DO UPDATE SET
                qualified_at = COALESCE(lead.qualified_at, EXCLUDED.qualified_at),
                target_role = CASE WHEN lead.qualified_at IS NULL AND lead.erased_at IS NULL
                                   THEN EXCLUDED.target_role ELSE lead.target_role END,
                timeline = CASE WHEN lead.qualified_at IS NULL AND lead.erased_at IS NULL
                                THEN EXCLUDED.timeline ELSE lead.timeline END,
                contact_slot = CASE WHEN lead.erased_at IS NULL
                                    THEN COALESCE(lead.contact_slot, EXCLUDED.contact_slot) END,
                contact_user_id = CASE WHEN lead.erased_at IS NULL
                                       THEN COALESCE(lead.contact_user_id, EXCLUDED.contact_user_id) END,
                consent_channel = COALESCE(lead.consent_channel, EXCLUDED.consent_channel),
                withdrawn = lead.withdrawn OR EXCLUDED.withdrawn,
                merged_into = COALESCE(lead.merged_into, EXCLUDED.merged_into)
            RETURNING *
            """,
            {**data, "id": lead_id, "merged_into": merged_into,
             "notice": int(data.get("consent_notice_version") or 1),
             "consent_channel": data.get("consent_channel")},
        )
        lead = cur.fetchone()
        live = _live_booking(cur, lead_id)
        if lead["merged_into"]:
            survivor = str(lead["merged_into"])
            _supersede(cur, lead_id)
            if live and not live["completed_at"]:
                if _live_booking(cur, survivor) is None:
                    cur.execute("UPDATE career_consultation_slots SET lead_id=%s WHERE id=%s", (survivor, live["id"]))
                    cur.execute("SELECT * FROM career_consultation_slots WHERE id=%s", (live["id"],))
                    _enqueue_booking_messages(cur, survivor, cur.fetchone())
                else:
                    cur.execute("UPDATE career_consultation_slots SET lead_id=NULL, booked_at=NULL WHERE id=%s",
                                (live["id"],))
                live = None
        if data.get("erase"):
            _anonymise(cur, lead_id)
            live = None
            lead["erased_at"] = _now()
        if lead["withdrawn"]:
            _supersede(cur, lead_id)
        now = _now()
        eligible = (
            bool(lead["qualified_at"]) and not lead["withdrawn"] and not lead["merged_into"]
            and not lead["erased_at"] and live is None and now < lead["booking_open_until"]
        )
        available = eligible and _free_slot_exists(cur, lead["booking_open_until"])
        if eligible and not available and not lead["waitlisted_at"]:
            cur.execute("UPDATE career_funnel_leads SET waitlisted_at=NOW() WHERE id=%s", (lead_id,))
    return {
        "booked": live is not None, "withdrawn": lead["withdrawn"],
        "duplicate": bool(lead["merged_into"]), "erased": bool(lead["erased_at"]),
        "booking_token": _booking_token(lead_id) if eligible else None,
        "slots_available": available, "contract": CONTRACT_VERSION,
    }


# --------------------------------------------------------------------------- slots

_MEETING_HOSTS = ("meet.google.com", "zoom.us")


def _valid_meeting_url(meeting_url: str) -> bool:
    url = urlsplit(meeting_url)
    host = url.hostname or ""
    return (
        url.scheme == "https" and (host == "meet.google.com" or host == "zoom.us" or host.endswith(".zoom.us"))
        and not url.username and not url.password and bool(url.path.strip("/"))
    )


def _validate_start(starts_at: datetime, now: datetime) -> None:
    if (
        starts_at <= now or starts_at > now + timedelta(days=60)
        or starts_at.minute not in (0, 30) or starts_at.second or starts_at.microsecond
    ):
        raise FunnelConflict("Use future half-hour slots within the next 60 days")


def _release_waitlist(cur) -> int:
    cur.execute(
        """SELECT lead.id, lead.waitlisted_at, lead.booking_open_until FROM career_funnel_leads lead
        WHERE lead.waitlisted_at IS NOT NULL AND lead.qualified_at IS NOT NULL AND NOT lead.withdrawn
        AND lead.merged_into IS NULL AND lead.erased_at IS NULL AND lead.booking_open_until > NOW()
        AND NOT EXISTS (SELECT 1 FROM career_consultation_slots s WHERE s.lead_id=lead.id
            AND s.cancelled_at IS NULL AND s.no_show_at IS NULL)
        FOR UPDATE SKIP LOCKED""")
    released = 0
    for row in cur.fetchall():
        # Only a time this candidate's own link can offer is worth telling them about.
        if not _free_slot_exists(cur, row["booking_open_until"]):
            continue
        _enqueue(cur, row["id"], "slots_available", f"slots:{row['id']}:{row['waitlisted_at'].isoformat()}",
                 {"booking_link": booking_link(row["id"])})
        cur.execute("UPDATE career_funnel_leads SET waitlisted_at=NULL WHERE id=%s", (row["id"],))
        released += 1
    return released


def schedule_slots(host: str, meeting_url: str, starts: list[datetime]) -> dict:
    host = " ".join(host.split())
    if not 1 <= len(host) <= 80:
        raise FunnelConflict("Name the consultant hosting these slots")
    if not _valid_meeting_url(meeting_url):
        raise FunnelConflict("Use a valid HTTPS Meet or Zoom consultation link")
    if not starts or len(starts) > 400:
        raise FunnelConflict("Add between 1 and 400 slots at a time")
    now = _now()
    for starts_at in starts:
        _validate_start(starts_at, now)
    created = 0
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        for starts_at in sorted(set(starts)):
            cur.execute(
                """INSERT INTO career_consultation_slots (starts_at, host, meeting_url) VALUES (%s,%s,%s)
                ON CONFLICT (starts_at, host) DO NOTHING""", (starts_at, host, meeting_url))
            created += cur.rowcount
        released = _release_waitlist(cur) if created else 0
    return {"created": created, "skipped": len(set(starts)) - created, "waitlist_notified": released}


def expand_schedule(first_day: date, last_day: date, weekdays: list[int], times: list[str]) -> list[datetime]:
    if last_day < first_day or (last_day - first_day).days > 60:
        raise FunnelConflict("Choose a date range of at most 60 days")
    parsed = []
    for value in times:
        try:
            hour, minute = (int(part) for part in value.split(":"))
            parsed.append(time(hour, minute))
        except (ValueError, TypeError):
            raise FunnelConflict("Use HH:MM times") from None
    result = []
    day = first_day
    while day <= last_day:
        if day.weekday() in weekdays:
            result.extend(datetime.combine(day, t, IST).astimezone(timezone.utc) for t in parsed)
        day += timedelta(days=1)
    return result


def book_or_list(token: str, starts_at: datetime | None = None, *, cancel: bool = False) -> dict:
    lead_id = _verified_token(token)
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM career_funnel_leads WHERE id=%s FOR UPDATE", (lead_id,))
        lead = cur.fetchone()
        if not lead or not lead["qualified_at"] or lead["erased_at"]:
            raise FunnelConflict("This booking link is no longer active")
        if lead["merged_into"]:
            raise FunnelConflict("Use the most recent consultation link we sent you")
        existing = _live_booking(cur, lead_id)
        now = _now()
        if not existing and now >= lead["booking_open_until"]:
            raise FunnelConflict("This booking link has expired. Message us to request a new one.")
        if cancel and existing:
            if existing["completed_at"] or existing["starts_at"] <= now:
                raise FunnelConflict("This consultation has already started")
            cur.execute("UPDATE career_consultation_slots SET lead_id=NULL, booked_at=NULL WHERE id=%s",
                        (existing["id"],))
            _supersede(cur, lead_id, BOOKING_KINDS)
            existing = None
        elif starts_at is not None and not existing:
            if lead["withdrawn"]:
                raise FunnelConflict("Message us to restart your consultation request")
            cur.execute(
                """UPDATE career_consultation_slots SET lead_id=%s, booked_at=NOW()
                WHERE id = (SELECT id FROM career_consultation_slots WHERE starts_at=%s AND starts_at>NOW()
                    AND starts_at<=%s AND lead_id IS NULL AND cancelled_at IS NULL
                    ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
                RETURNING id, starts_at, booked_at, completed_at, meeting_url""",
                (lead_id, starts_at, max(lead["booking_open_until"], now + BOOKING_WINDOW)),
            )
            existing = cur.fetchone()
            if not existing:
                raise FunnelConflict("This time was taken. Choose another time.")
            cur.execute("UPDATE career_funnel_leads SET waitlisted_at=NULL WHERE id=%s", (lead_id,))
            _enqueue_booking_messages(cur, lead_id, existing)
        slots: list = []
        if not existing and not lead["withdrawn"]:
            cur.execute(
                """SELECT DISTINCT starts_at FROM career_consultation_slots WHERE starts_at>NOW()
                AND starts_at<=%s AND lead_id IS NULL AND cancelled_at IS NULL ORDER BY starts_at LIMIT 80""",
                (lead["booking_open_until"],))
            slots = [row["starts_at"] for row in cur.fetchall()]
            if not slots and not lead["waitlisted_at"]:
                cur.execute("UPDATE career_funnel_leads SET waitlisted_at=NOW() WHERE id=%s", (lead_id,))
    booking = None
    if existing:
        booking = {key: existing[key] for key in ("starts_at", "completed_at", "meeting_url")}
    return {"booking": booking, "slots": slots, "duration_minutes": 30,
            "waitlisted": booking is None and not slots}


def change_slot(slot_id: int, action: str) -> None:
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM career_consultation_slots WHERE id=%s FOR UPDATE", (slot_id,))
        slot = cur.fetchone()
        if not slot or slot["cancelled_at"] or slot["completed_at"] or slot["no_show_at"]:
            raise FunnelConflict("This consultation cannot be changed")
        lead_id = slot["lead_id"]
        started = slot["starts_at"] <= _now()
        if action in ("complete", "no_show"):
            if not lead_id or not started:
                raise FunnelConflict("Only a booked consultation that has started can be closed")
            column = "completed_at" if action == "complete" else "no_show_at"
            cur.execute(f"UPDATE career_consultation_slots SET {column}=NOW() WHERE id=%s", (slot_id,))
            if action == "no_show":
                cur.execute(
                    """UPDATE career_funnel_leads SET booking_open_until=GREATEST(booking_open_until, %s)
                    WHERE id=%s RETURNING withdrawn, erased_at, merged_into""",
                    (_now() + NO_SHOW_REBOOK_WINDOW, str(lead_id)))
                lead = cur.fetchone()
                if not (lead["withdrawn"] or lead["erased_at"] or lead["merged_into"]):
                    _enqueue(cur, lead_id, "no_show_rebook", f"noshow:{slot_id}",
                             {"booking_link": booking_link(lead_id)})
            return
        if action != "cancel":
            raise FunnelConflict("Unknown action")
        if lead_id and started:
            raise FunnelConflict("Mark a started consultation completed or no-show instead")
        cur.execute("UPDATE career_consultation_slots SET cancelled_at=NOW() WHERE id=%s", (slot_id,))
        if lead_id:
            _supersede(cur, lead_id, BOOKING_KINDS)
            cur.execute(
                """UPDATE career_funnel_leads SET booking_open_until=GREATEST(booking_open_until, %s)
                WHERE id=%s RETURNING withdrawn, erased_at, merged_into""",
                (_now() + BOOKING_WINDOW, str(lead_id)))
            lead = cur.fetchone()
            if not (lead["withdrawn"] or lead["erased_at"] or lead["merged_into"]):
                _enqueue(cur, lead_id, "booking_cancelled", f"staffcancel:{slot_id}",
                         {"starts_at": slot["starts_at"].isoformat(), "booking_link": booking_link(lead_id)})


# --------------------------------------------------------------------------- quotes

def quote(lead_id: UUID, offer_code: str, customer_name: str) -> dict:
    terms = approved_catalogue().get(offer_code)
    if not terms:
        raise FunnelConflict("Select an approved career service")
    name = " ".join(customer_name.split())
    if not 2 <= len(name) <= 80:
        raise FunnelConflict("Enter the customer's name as it should appear on the payment page")
    if not gateway.configured():
        raise gateway.GatewayUnavailable("Payment gateway is not configured")
    quote_id = str(uuid4())
    now = _now()
    expires = now + timedelta(days=max(1, min(30, int(os.getenv("CAREER_QUOTE_VALID_DAYS", "7") or 7))))
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM career_funnel_leads WHERE id=%s FOR UPDATE", (str(lead_id),))
        lead = cur.fetchone()
        if not lead or lead["withdrawn"] or lead["merged_into"] or lead["erased_at"]:
            raise FunnelConflict("This enquiry is unavailable")
        cur.execute(
            """SELECT 1 FROM career_consultation_slots WHERE lead_id=%s AND completed_at IS NOT NULL""",
            (str(lead_id),))
        if not cur.fetchone():
            raise FunnelConflict("Complete the consultation before recording a quote")
        # A sale part-paid and still owed is outstanding; one paid in full and then
        # partly refunded reads the same status but owes nothing, so it does not block.
        cur.execute(
            """SELECT 1 FROM career_quotes q WHERE q.lead_id=%s AND q.status='partially_paid'
            AND (SELECT COALESCE(SUM(amount_minor),0) FROM career_payments WHERE quote_id=q.id) < q.price_minor""",
            (str(lead_id),))
        if cur.fetchone():
            raise FunnelConflict("This enquiry already has an outstanding quote")
        referral = lead["source"] == "referral"
        commission = terms["referral_commission_minor"] if referral else 0
        try:
            cur.execute(
                """INSERT INTO career_quotes (id, lead_id, offer_code, price_minor, referral_commission_minor,
                referrer_code, approval_reference, customer_name, accept_partial, status, expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'creating',%s)""",
                (quote_id, str(lead_id), offer_code, terms["price_minor"], commission,
                 lead["source_code"] if referral else None, terms["approval_reference"], name,
                 terms["accept_partial"], expires))
        except Exception as error:  # the partial unique index
            if getattr(error, "pgcode", "") == "23505":
                raise FunnelConflict("This enquiry already has an outstanding quote") from None
            raise
    try:
        link = gateway.create_payment_link(
            quote_id=quote_id, amount_minor=terms["price_minor"],
            description=f"{terms['label']} — TeleAutomation career services",
            expire_by=expires, accept_partial=terms["accept_partial"],
            first_min_partial_minor=terms["first_min_partial_minor"])
    except gateway.GatewayUnavailable:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute("UPDATE career_quotes SET status='link_failed' WHERE id=%s", (quote_id,))
        raise
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """UPDATE career_quotes SET status='open', gateway_link_id=%s, gateway_link_url=%s
            WHERE id=%s AND status='creating'""", (link["id"], link["short_url"], quote_id))
        payload = {"quote_id": quote_id, "offer": terms["label"], "amount_minor": terms["price_minor"],
                   "payment_link": link["short_url"], "expires_at": expires.isoformat()}
        _enqueue(cur, lead_id, "quote", f"quote:{quote_id}", payload)
        _enqueue(cur, lead_id, "payment_reminder", f"payremind:{quote_id}", payload,
                 now + PAYMENT_REMINDER_DELAY)
    return {"quote_id": quote_id, "payment_link": link["short_url"]}


def cancel_quote(quote_id: UUID) -> None:
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM career_quotes WHERE id=%s FOR UPDATE", (str(quote_id),))
        row = cur.fetchone()
        if not row or row["status"] not in ("open", "link_failed", "creating"):
            raise FunnelConflict("Only an unpaid quote can be cancelled")
    if row["gateway_link_id"]:
        gateway.cancel_payment_link(row["gateway_link_id"])
        reconcile_quote(quote_id)
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """UPDATE career_quotes SET status='cancelled' WHERE id=%s
            AND status IN ('open','link_failed','creating') RETURNING lead_id""", (str(quote_id),))
        cancelled = cur.fetchone()
        if not cancelled:
            raise FunnelConflict("A payment arrived; the quote was not cancelled")
        _supersede(cur, cancelled["lead_id"], QUOTE_KINDS)


# --------------------------------------------------------------------------- payments

def _recompute(cur, quote_id: str) -> str:
    cur.execute(
        """SELECT q.price_minor, q.status, q.lead_id,
            COALESCE((SELECT SUM(amount_minor) FROM career_payments WHERE quote_id=q.id),0) AS paid,
            COALESCE((SELECT SUM(r.amount_minor) FROM career_refunds r JOIN career_payments p
                ON p.payment_id=r.payment_id WHERE p.quote_id=q.id),0) AS refunded
        FROM career_quotes q WHERE q.id=%s FOR UPDATE""", (quote_id,))
    row = cur.fetchone()
    net = row["paid"] - row["refunded"]
    status = row["status"]
    if row["paid"] and net <= 0:
        status = "refunded"
    elif net >= row["price_minor"]:
        status = "paid"
    elif net > 0:
        status = "partially_paid"
    if status != row["status"]:
        cur.execute("UPDATE career_quotes SET status=%s WHERE id=%s", (status, quote_id))
    if status in ("paid", "refunded"):
        _supersede(cur, row["lead_id"], ("payment_reminder",))
    return status


def _ingest_payment(quote_id: str, link: dict, payment_id: str) -> bool:
    payment = gateway.fetch_payment(payment_id)
    belongs = (
        payment.get("id") == payment_id
        and (payment.get("order_id") and payment.get("order_id") == link.get("order_id")
             or any(p.get("payment_id") == payment_id for p in link.get("payments") or []))
    )
    if not belongs or payment.get("status") not in ("captured", "refunded") or payment.get("currency") != "INR":
        return False
    amount = int(payment.get("amount") or 0)
    if amount <= 0:
        return False
    paid_at = datetime.fromtimestamp(int(payment["created_at"]), timezone.utc)
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """INSERT INTO career_payments (payment_id, quote_id, amount_minor, fee_minor, tax_minor,
            currency, method, paid_at) VALUES (%s,%s,%s,%s,%s,'INR',%s,%s)
            ON CONFLICT (payment_id) DO NOTHING RETURNING payment_id""",
            (payment_id, quote_id, amount, int(payment.get("fee") or 0), int(payment.get("tax") or 0),
             str(payment.get("method") or ""), paid_at))
        new = cur.fetchone() is not None
        status = _recompute(cur, quote_id)
        if new:
            cur.execute("SELECT lead_id, price_minor FROM career_quotes WHERE id=%s", (quote_id,))
            q = cur.fetchone()
            _enqueue(cur, q["lead_id"], "payment_received", f"paid:{payment_id}",
                     {"quote_id": quote_id, "amount_minor": amount, "status": status})
    return new


def reconcile_quote(quote_id: UUID | str) -> str:
    """Ask the gateway what was paid on this quote's link and record it."""
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM career_quotes WHERE id=%s", (str(quote_id),))
        row = cur.fetchone()
    if not row or not row["gateway_link_id"]:
        raise FunnelConflict("This quote has no payment link")
    link = gateway.fetch_payment_link(row["gateway_link_id"])
    if link.get("id") != row["gateway_link_id"] or link.get("reference_id") != str(row["id"]):
        raise gateway.GatewayUnavailable("Payment link does not match the quote")
    for entry in link.get("payments") or []:
        if entry.get("payment_id") and entry.get("status") in ("captured", "refunded"):
            _ingest_payment(str(row["id"]), link, entry["payment_id"])
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        status = _recompute(cur, str(row["id"]))
        if status == "open" and link.get("status") in ("expired", "cancelled"):
            status = link["status"]
            cur.execute("UPDATE career_quotes SET status=%s WHERE id=%s", (status, str(row["id"])))
            _supersede(cur, row["lead_id"], QUOTE_KINDS)
    return status


def _ingest_refund(refund_id: str) -> bool:
    refund = gateway.fetch_refund(refund_id)
    if refund.get("id") != refund_id or refund.get("status") != "processed":
        return False
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT quote_id FROM career_payments WHERE payment_id=%s", (refund.get("payment_id"),))
        payment = cur.fetchone()
        if not payment:
            return False
        cur.execute(
            """INSERT INTO career_refunds (refund_id, payment_id, amount_minor, refunded_at)
            VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING refund_id""",
            (refund_id, refund["payment_id"], int(refund["amount"]),
             datetime.fromtimestamp(int(refund["created_at"]), timezone.utc)))
        new = cur.fetchone() is not None
        _recompute(cur, str(payment["quote_id"]))
        if new:
            cur.execute("SELECT lead_id FROM career_quotes WHERE id=%s", (payment["quote_id"],))
            _enqueue(cur, cur.fetchone()["lead_id"], "refund_processed", f"refund:{refund_id}",
                     {"amount_minor": int(refund["amount"])})
    return new


def sync_refunds(days: int = 30) -> dict:
    """Record refunds whose webhook never came, or came before their payment was recorded."""
    recorded = 0
    for refund in gateway.list_refunds(_now() - timedelta(days=days)):
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT EXISTS (SELECT 1 FROM career_payments WHERE payment_id=%s)
                AND NOT EXISTS (SELECT 1 FROM career_refunds WHERE refund_id=%s)""",
                (refund.get("payment_id"), refund.get("id")))
            missing = cur.fetchone()[0]
        if missing and _ingest_refund(str(refund["id"])):
            recorded += 1
    return {"days": days, "recorded": recorded}


def handle_webhook(raw: bytes, signature: str, event_id: str) -> dict:
    if not gateway.valid_signature(raw, signature):
        raise PermissionError("Invalid webhook signature")
    try:
        event = json.loads(raw)
    except ValueError:
        raise FunnelConflict("Unreadable webhook") from None
    name = str(event.get("event") or "")
    payload = event.get("payload") or {}
    outcome = "ignored"
    if name.startswith("payment_link."):
        link = ((payload.get("payment_link") or {}).get("entity") or {})
        with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id FROM career_quotes WHERE gateway_link_id=%s OR id::text=%s",
                        (str(link.get("id") or ""), str(link.get("reference_id") or "")))
            row = cur.fetchone()
        if row:
            if not _link_recorded(row["id"], link.get("id")):
                _attach_link(row["id"], link.get("id"))
            outcome = reconcile_quote(row["id"])
        else:
            outcome = "unknown_link"
    elif name.startswith("refund."):
        refund = ((payload.get("refund") or {}).get("entity") or {})
        outcome = "recorded" if refund.get("id") and _ingest_refund(str(refund["id"])) else "not_recorded"
    key = event_id.strip() or hashlib.sha256(raw).hexdigest()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO career_gateway_events (event_key, event, outcome) VALUES (%s,%s,%s)
            ON CONFLICT (event_key) DO NOTHING""", (key[:200], name[:80], str(outcome)[:80]))
    return {"ok": True, "outcome": outcome}


def _link_recorded(quote_id, link_id) -> bool:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT gateway_link_id FROM career_quotes WHERE id=%s", (str(quote_id),))
        return bool(cur.fetchone()[0])


def _attach_link(quote_id, link_id) -> None:
    """A link the gateway created while our request timed out still belongs to its quote."""
    if not link_id:
        return
    link = gateway.fetch_payment_link(str(link_id))
    if link.get("reference_id") != str(quote_id):
        return
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE career_quotes SET gateway_link_id=%s, gateway_link_url=%s
            WHERE id=%s AND gateway_link_id IS NULL""", (link["id"], link.get("short_url"), str(quote_id)))


def sync_settlements(days: int = 7) -> dict:
    today = datetime.now(IST).date()
    matched = 0
    for offset in range(days):
        day = today - timedelta(days=offset)
        items = gateway.settlement_recon(day.year, day.month, day.day)
        with get_connection() as conn, conn.cursor() as cur:
            for item in items:
                if not item.get("settled") or not item.get("settled_at"):
                    continue
                table, key = {"payment": ("career_payments", "payment_id"),
                              "refund": ("career_refunds", "refund_id")}.get(item.get("type"), (None, None))
                if not table:
                    continue
                cur.execute(
                    f"""UPDATE {table} SET settlement_id=%s, settled_at=%s
                    WHERE {key}=%s AND settled_at IS NULL""",
                    (item.get("settlement_id"), datetime.fromtimestamp(int(item["settled_at"]), timezone.utc),
                     item.get("entity_id")))
                matched += cur.rowcount
    return {"days": days, "matched": matched}


# --------------------------------------------------------------------------- maintenance

def _retention_days(name: str, default: int) -> int:
    try:
        return max(30, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def purge_expired() -> dict:
    """Minimise personal data: unpaid enquiries after CAREER_RETENTION_DAYS (default 180);
    paying customers' contact details after CAREER_PAID_RETENTION_DAYS (default 8 years,
    the books-of-account period). Amounts and dates are kept for the accounts."""
    unpaid = _retention_days("CAREER_RETENTION_DAYS", 180)
    paid = _retention_days("CAREER_PAID_RETENTION_DAYS", 2920)
    erased = 0
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT lead.id FROM career_funnel_leads lead WHERE lead.erased_at IS NULL AND (
                (lead.consented_at < NOW() - make_interval(days => %s) AND NOT EXISTS (
                    SELECT 1 FROM career_quotes q JOIN career_payments p ON p.quote_id=q.id WHERE q.lead_id=lead.id))
                OR lead.consented_at < NOW() - make_interval(days => %s))
            FOR UPDATE SKIP LOCKED""", (unpaid, paid))
        for row in cur.fetchall():
            _anonymise(cur, str(row["id"]))
            cur.execute("""UPDATE career_quotes SET customer_name='' WHERE lead_id=%s
                AND created_at < NOW() - make_interval(days => %s)""", (str(row["id"]), paid))
            erased += 1
    return {"erased": erased}


def expire_quotes() -> int:
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """UPDATE career_quotes q SET status='expired' WHERE status='open' AND expires_at < NOW()
            AND NOT EXISTS (SELECT 1 FROM career_payments p WHERE p.quote_id=q.id) RETURNING lead_id""")
        rows = cur.fetchall()
        for row in rows:
            _supersede(cur, row["lead_id"], QUOTE_KINDS)
        cur.execute(
            """UPDATE career_notifications SET finished_at=NOW(), outcome='unacknowledged'
            WHERE finished_at IS NULL AND claimed_at < NOW() - %s""", (CLAIM_TIMEOUT,))
    return len(rows)


def maintenance() -> dict:
    report: dict = {"expired_quotes": expire_quotes(), "purge": purge_expired()}
    if gateway.configured():
        with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""SELECT id FROM career_quotes WHERE gateway_link_id IS NOT NULL
                AND (status IN ('open','partially_paid') OR (status='paid' AND created_at > NOW() - INTERVAL '30 days'))""")
            quote_ids = [row["id"] for row in cur.fetchall()]
        failures = 0
        for quote_id in quote_ids:
            try:
                reconcile_quote(quote_id)
            except (gateway.GatewayUnavailable, FunnelConflict):
                failures += 1
        report["reconciled_quotes"] = len(quote_ids) - failures
        report["reconcile_failures"] = failures
        try:
            report["refunds"] = sync_refunds()
        except gateway.GatewayUnavailable as error:
            report["refunds"] = {"error": str(error)}
        try:
            report["settlements"] = sync_settlements()
        except gateway.GatewayUnavailable as error:
            report["settlements"] = {"error": str(error)}
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO career_funnel_runs (job, ran_at, detail) VALUES ('maintenance', NOW(), %s)
            ON CONFLICT (job) DO UPDATE SET ran_at=EXCLUDED.ran_at, detail=EXCLUDED.detail""", (Json(report),))
    return report


# --------------------------------------------------------------------------- notification delivery

def _still_relevant(cur, row: dict) -> dict | None:
    lead = row
    if lead["withdrawn"] or lead["erased_at"] or lead["merged_into"] or not lead["contact_slot"]:
        return None
    payload = dict(row["payload"] or {})
    kind = row["kind"]
    if kind in BOOKING_KINDS:
        cur.execute("""SELECT 1 FROM career_consultation_slots WHERE id=%s AND lead_id=%s
            AND cancelled_at IS NULL AND completed_at IS NULL AND no_show_at IS NULL AND starts_at>NOW()""",
                    (payload.get("slot_id"), str(row["lead_id"])))
        return payload if cur.fetchone() else None
    if kind in REBOOK_KINDS:
        cur.execute("""SELECT 1 FROM career_consultation_slots WHERE lead_id=%s
            AND cancelled_at IS NULL AND no_show_at IS NULL""", (str(row["lead_id"]),))
        if cur.fetchone() or lead["booking_open_until"] <= _now():
            return None
        payload["booking_link"] = booking_link(row["lead_id"])
        return payload if payload["booking_link"] else None
    if kind in QUOTE_KINDS:
        cur.execute("SELECT status FROM career_quotes WHERE id=%s", (payload.get("quote_id"),))
        status = (cur.fetchone() or {}).get("status")
        return payload if status in ("open", "partially_paid") else None
    return payload


def claim_notifications(limit: int = 25) -> list[dict]:
    claimed = []
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """SELECT n.*, lead.withdrawn, lead.erased_at, lead.merged_into, lead.contact_slot,
                lead.contact_user_id, lead.consent_channel, lead.booking_open_until
            FROM career_notifications n JOIN career_funnel_leads lead ON lead.id=n.lead_id
            WHERE n.finished_at IS NULL AND n.claimed_at IS NULL AND n.not_before <= NOW()
            ORDER BY n.not_before LIMIT %s FOR UPDATE OF n SKIP LOCKED""", (max(1, min(limit, 100)),))
        for row in cur.fetchall():
            payload = _still_relevant(cur, row)
            if payload is None:
                cur.execute("""UPDATE career_notifications SET finished_at=NOW(), outcome='superseded'
                    WHERE id=%s""", (row["id"],))
                continue
            token = secrets.token_hex(16)
            cur.execute("""UPDATE career_notifications SET claim_token=%s, claimed_at=NOW(),
                attempts=attempts+1, payload=%s WHERE id=%s""", (token, Json(payload), row["id"]))
            claimed.append({
                "id": row["id"], "claim_token": token, "kind": row["kind"], "payload": payload,
                "lead": {"id": str(row["lead_id"]), "contact_slot": row["contact_slot"],
                         "contact_user_id": row["contact_user_id"], "consent_channel": row["consent_channel"]},
            })
    return claimed


def ack_notification(notification_id: int, claim_token: str, outcome: str) -> None:
    if outcome not in ACK_OUTCOMES:
        raise FunnelConflict("Unknown outcome")
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""SELECT * FROM career_notifications WHERE id=%s AND claim_token=%s
            AND finished_at IS NULL FOR UPDATE""", (notification_id, claim_token))
        row = cur.fetchone()
        if not row:
            raise FunnelConflict("This notification is not claimed by you")
        if outcome == "failed" and row["attempts"] < MAX_ATTEMPTS:
            cur.execute("""UPDATE career_notifications SET claim_token=NULL, claimed_at=NULL,
                not_before=NOW() + make_interval(mins => %s) WHERE id=%s""",
                        (15 * row["attempts"], notification_id))
            return
        cur.execute("""UPDATE career_notifications SET finished_at=NOW(), outcome=%s WHERE id=%s""",
                    (outcome, notification_id))


# --------------------------------------------------------------------------- reporting

_LEAD_VIEW = """
WITH lead_view AS (
    SELECT lead.*,
        live.starts_at AS booked_starts_at, live.completed_at,
        (SELECT MAX(no_show_at) FROM career_consultation_slots s WHERE s.lead_id=lead.id) AS last_no_show_at,
        q.id AS quote_id, q.status AS quote_status, q.price_minor, q.gateway_link_url,
        q.offer_code, q.customer_name,
        COALESCE(pay.paid,0) - COALESCE(pay.refunded,0) AS net_paid_minor,
        (SELECT COUNT(*) FROM career_notifications n WHERE n.lead_id=lead.id
            AND n.outcome = ANY(%(needs_staff)s)) AS needs_staff,
        CASE
            WHEN lead.merged_into IS NOT NULL THEN 'duplicate'
            WHEN lead.erased_at IS NOT NULL THEN 'erased'
            WHEN q.status IN ('paid','partially_paid','refunded') THEN q.status
            WHEN q.status = 'open' THEN 'quoted'
            WHEN lead.withdrawn THEN 'withdrawn'
            WHEN live.completed_at IS NOT NULL THEN 'consulted'
            WHEN live.starts_at IS NOT NULL THEN 'booked'
            WHEN lead.qualified_at IS NULL THEN 'unqualified'
            WHEN lead.booking_open_until <= NOW() THEN 'lapsed'
            WHEN lead.waitlisted_at IS NOT NULL THEN 'waitlisted'
            ELSE 'awaiting_booking'
        END AS status
    FROM career_funnel_leads lead
    LEFT JOIN LATERAL (SELECT starts_at, completed_at FROM career_consultation_slots s
        WHERE s.lead_id=lead.id AND s.cancelled_at IS NULL AND s.no_show_at IS NULL
        ORDER BY starts_at DESC LIMIT 1) live ON TRUE
    LEFT JOIN LATERAL (SELECT * FROM career_quotes q WHERE q.lead_id=lead.id
        ORDER BY (q.status IN ('open','partially_paid','paid')) DESC, q.created_at DESC LIMIT 1) q ON TRUE
    LEFT JOIN LATERAL (SELECT
            (SELECT SUM(amount_minor) FROM career_payments p WHERE p.quote_id=q.id) AS paid,
            (SELECT SUM(r.amount_minor) FROM career_refunds r JOIN career_payments p
                ON p.payment_id=r.payment_id WHERE p.quote_id=q.id) AS refunded) pay ON TRUE
)
"""
LEAD_STATUSES = ("awaiting_booking", "waitlisted", "booked", "consulted", "quoted", "partially_paid",
                 "paid", "refunded", "withdrawn", "unqualified", "lapsed", "duplicate", "erased")


def list_leads(*, q: str = "", status: str = "", needs_staff: bool = False,
               page: int = 1, page_size: int = 50) -> dict:
    page_size = max(1, min(page_size, 100))
    page = max(1, page)
    where = ["TRUE"]
    params: dict = {"needs_staff": list(NEEDS_STAFF)}
    if status:
        if status not in LEAD_STATUSES:
            raise FunnelConflict("Unknown status")
        where.append("status = %(status)s")
        params["status"] = status
    if needs_staff:
        where.append("needs_staff > 0")
    term = q.strip()
    if term:
        params["like"] = f"%{term.casefold()}%"
        where.append("""(lower(target_role) LIKE %(like)s OR lower(source_code) LIKE %(like)s
            OR id::text LIKE %(like)s OR lower(COALESCE(customer_name,'')) LIKE %(like)s
            OR COALESCE(contact_user_id::text,'') LIKE %(like)s)""")
    sql = _LEAD_VIEW + f"SELECT *, COUNT(*) OVER () AS total FROM lead_view WHERE {' AND '.join(where)} " \
        "ORDER BY consented_at DESC LIMIT %(limit)s OFFSET %(offset)s"
    params.update(limit=page_size, offset=(page - 1) * page_size)
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    total = rows[0]["total"] if rows else 0
    for row in rows:
        row.pop("total", None)
    return {"leads": rows, "total": total, "page": page, "page_size": page_size,
            "pages": max(1, math.ceil(total / page_size))}


def _month_bounds(month: date) -> tuple[datetime, datetime]:
    first = month.replace(day=1)
    following = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return (datetime.combine(first, time(), IST), datetime.combine(following, time(), IST))


def dashboard(month: date, *, today: date | None = None) -> dict:
    today = today or datetime.now(IST).date()
    start, end = _month_bounds(month)
    day_start = datetime.combine(today, time(), IST)
    params = {"start": start, "end": end, "day_start": day_start, "day_end": day_start + timedelta(days=1),
              "needs_staff": list(NEEDS_STAFF)}
    with get_connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(_LEAD_VIEW + """
            SELECT source,
                COUNT(*) FILTER (WHERE consented_at >= %(start)s AND consented_at < %(end)s) AS enquiries,
                COUNT(*) FILTER (WHERE consented_at >= %(day_start)s AND consented_at < %(day_end)s) AS new_today,
                COUNT(*) FILTER (WHERE qualified_at >= %(start)s AND qualified_at < %(end)s) AS qualified,
                COUNT(*) FILTER (WHERE qualified_at >= %(start)s AND qualified_at < %(end)s AND EXISTS (
                    SELECT 1 FROM career_consultation_slots s WHERE s.lead_id=lead_view.id
                    AND s.cancelled_at IS NULL)) AS booked,
                COUNT(*) FILTER (WHERE qualified_at >= %(start)s AND qualified_at < %(end)s AND EXISTS (
                    SELECT 1 FROM career_consultation_slots s WHERE s.lead_id=lead_view.id
                    AND s.completed_at IS NOT NULL)) AS completed,
                COUNT(*) FILTER (WHERE qualified_at >= %(start)s AND qualified_at < %(end)s
                    AND last_no_show_at IS NOT NULL) AS no_show,
                COUNT(*) FILTER (WHERE qualified_at >= %(start)s AND qualified_at < %(end)s
                    AND status IN ('paid','partially_paid')) AS cohort_paid
            FROM lead_view WHERE merged_into IS NULL GROUP BY source""", params)
        funnel_rows = {row["source"]: row for row in cur.fetchall()}
        cur.execute("""
            WITH pay AS (
                SELECT lead.source, p.*, q.price_minor, q.referral_commission_minor, q.lead_id
                FROM career_payments p JOIN career_quotes q ON q.id=p.quote_id
                JOIN career_funnel_leads lead ON lead.id=q.lead_id),
            ref AS (
                SELECT pay.source, r.amount_minor, r.refunded_at,
                    r.amount_minor * pay.referral_commission_minor / pay.price_minor AS commission
                FROM career_refunds r JOIN pay ON pay.payment_id=r.payment_id)
            SELECT s.source,
                COALESCE((SELECT SUM(amount_minor) FROM pay WHERE pay.source=s.source
                    AND paid_at >= %(start)s AND paid_at < %(end)s),0) AS gross_collected_minor,
                COALESCE((SELECT SUM(amount_minor) FROM ref WHERE ref.source=s.source
                    AND refunded_at >= %(start)s AND refunded_at < %(end)s),0) AS refunds_minor,
                COALESCE((SELECT SUM(fee_minor) FROM pay WHERE pay.source=s.source
                    AND paid_at >= %(start)s AND paid_at < %(end)s),0) AS gateway_fees_minor,
                COALESCE((SELECT SUM(amount_minor * referral_commission_minor / price_minor) FROM pay
                    WHERE pay.source=s.source AND paid_at >= %(start)s AND paid_at < %(end)s),0)
                  - COALESCE((SELECT SUM(commission) FROM ref WHERE ref.source=s.source
                    AND refunded_at >= %(start)s AND refunded_at < %(end)s),0) AS referral_commission_minor,
                COALESCE((SELECT SUM(amount_minor - fee_minor) FROM pay WHERE pay.source=s.source
                    AND paid_at >= %(start)s AND paid_at < %(end)s AND settled_at IS NOT NULL),0) AS settled_minor,
                COALESCE((SELECT SUM(amount_minor - fee_minor) FROM pay WHERE pay.source=s.source
                    AND settled_at IS NULL),0) AS awaiting_settlement_minor,
                (SELECT COUNT(DISTINCT lead_id) FROM pay WHERE pay.source=s.source
                    AND paid_at >= %(start)s AND paid_at < %(end)s
                    AND (SELECT status FROM career_quotes WHERE id=pay.quote_id) <> 'refunded') AS payers
            FROM (VALUES ('telegram'),('whatsapp'),('referral')) AS s(source)""", params)
        money_rows = {row["source"]: row for row in cur.fetchall()}
        cur.execute("""SELECT COUNT(*) AS open_quotes,
                COALESCE(SUM(q.price_minor - COALESCE((SELECT SUM(amount_minor) FROM career_payments p
                    WHERE p.quote_id=q.id),0)),0) AS outstanding_minor
            FROM career_quotes q WHERE status IN ('open','partially_paid')""")
        quotes = cur.fetchone()
        cur.execute("""SELECT q.id, q.price_minor, SUM(p.amount_minor) - COALESCE((SELECT SUM(r.amount_minor)
                FROM career_refunds r JOIN career_payments p2 ON p2.payment_id=r.payment_id
                WHERE p2.quote_id=q.id),0) AS net
            FROM career_quotes q JOIN career_payments p ON p.quote_id=q.id GROUP BY q.id
            HAVING SUM(p.amount_minor) - COALESCE((SELECT SUM(r.amount_minor) FROM career_refunds r
                JOIN career_payments p2 ON p2.payment_id=r.payment_id WHERE p2.quote_id=q.id),0) > q.price_minor""")
        overpaid = [{"quote_id": str(r["id"]), "refund_due_minor": r["net"] - r["price_minor"]}
                    for r in cur.fetchall()]
        cur.execute("""SELECT
                (SELECT COUNT(*) FROM career_consultation_slots WHERE starts_at>NOW()
                    AND starts_at<=NOW()+INTERVAL '14 days' AND lead_id IS NULL AND cancelled_at IS NULL) AS free_14d,
                (SELECT COUNT(*) FROM career_consultation_slots WHERE starts_at>NOW()
                    AND starts_at<=NOW()+INTERVAL '14 days' AND lead_id IS NOT NULL AND cancelled_at IS NULL) AS booked_14d,
                (SELECT COUNT(*) FROM career_funnel_leads WHERE merged_into IS NULL
                    AND qualified_at > NOW()-INTERVAL '30 days') AS qualified_30d,
                (SELECT COUNT(*) FROM career_funnel_leads WHERE waitlisted_at IS NOT NULL
                    AND booking_open_until > NOW() AND NOT withdrawn AND merged_into IS NULL) AS waitlisted,
                (SELECT COUNT(*) FROM career_notifications WHERE outcome = ANY(%(needs_staff)s)
                    AND finished_at > NOW() - INTERVAL '14 days') AS needs_staff""", params)
        capacity = cur.fetchone()
        cur.execute("""SELECT id, starts_at, host, lead_id, completed_at, no_show_at, meeting_url
            FROM career_consultation_slots WHERE cancelled_at IS NULL AND completed_at IS NULL
            AND no_show_at IS NULL AND (starts_at > NOW() OR lead_id IS NOT NULL)
            ORDER BY starts_at, host LIMIT 200""")
        slots = cur.fetchall()
        cur.execute("SELECT job, ran_at, detail FROM career_funnel_runs")
        runs = {row["job"]: row for row in cur.fetchall()}
    by_source = {}
    keys_funnel = ("enquiries", "new_today", "qualified", "booked", "completed", "no_show", "cohort_paid")
    for source in ("telegram", "whatsapp", "referral"):
        row = {key: int((funnel_rows.get(source) or {}).get(key) or 0) for key in keys_funnel}
        money = money_rows[source]
        for key in ("gross_collected_minor", "refunds_minor", "gateway_fees_minor", "referral_commission_minor",
                    "settled_minor", "awaiting_settlement_minor", "payers"):
            row[key] = int(money[key] or 0)
        row["net_collected_minor"] = row["gross_collected_minor"] - row["refunds_minor"]
        row["company_share_minor"] = row["net_collected_minor"] - row["referral_commission_minor"]
        row["company_share_after_fees_minor"] = row["company_share_minor"] - row["gateway_fees_minor"]
        by_source[source] = row
    totals = {key: sum(row[key] for row in by_source.values()) for key in by_source["telegram"]}
    target = monthly_target_minor()
    catalogue = approved_catalogue()
    plan = {
        code: {"label": terms["label"], "company_share_per_sale_minor": terms["price_minor"],
               "sales_for_target": math.ceil(target / terms["price_minor"]) if target else 0}
        for code, terms in catalogue.items()
    }
    demand_14d = math.ceil(int(capacity["qualified_30d"]) * 14 / 30)
    return {
        "month": start.date().isoformat()[:7], "new_today": totals["new_today"], "totals": totals,
        "by_source": by_source, "target_minor": target,
        "quotes": {"open": int(quotes["open_quotes"]), "outstanding_minor": int(quotes["outstanding_minor"])},
        "refunds_due": overpaid,
        "capacity": {
            "free_slots_14d": int(capacity["free_14d"]), "booked_slots_14d": int(capacity["booked_14d"]),
            "qualified_last_30d": int(capacity["qualified_30d"]), "expected_bookings_14d": demand_14d,
            "shortfall_14d": max(0, demand_14d - int(capacity["free_14d"]) - int(capacity["booked_14d"])),
            "waitlisted": int(capacity["waitlisted"]),
            "consultation_hours_last_30d": int(capacity["qualified_30d"]) / 2,
        },
        "needs_staff": int(capacity["needs_staff"]),
        "pricing": {"offers": catalogue, "plan": plan, "configured": bool(catalogue)},
        "gateway_configured": gateway.configured(),
        "maintenance": runs.get("maintenance"),
        "slots": slots,
    }

"""AI Mail Review's queue of interview bookings that name no hiring company.

Daily Ops shows "Company not specified" when a booking's mail does not prove
who the interview is with. Until 21 Dec 2026 that was the end of it: the blank
was stored and nobody was asked. Now every such booking is listed here with the
email behind it, what that email proves or why it proves nothing, and who wrote
it when that was a recruiting agency. A person names the company.

The queue is read live from the bookings themselves, so a booking -- made by the
mail pipeline or by hand on the Slot Booking form -- can neither be missed nor
linger: it is listed exactly while its company is unknown (`missing_company`).

Recording an answer writes one field of one booking (`interview_company`), only
while that field still names no hiring company, and is audited with what was there
before; the latest answer for a booking can be undone. An answer that is the
verified sender's own name teaches the resolver: the next invitation from that
domain is named without asking (`known_companies`).
"""
from __future__ import annotations

import logging
from typing import Any

from core.mail_alert_company import (
    _WRITES_AS_AGENCY, Evidence, _is_domains_own_name, calendar_title, company_finding, is_bgv_vendor_name,
    names_the_person, sender_domain, verified_sender_domain,
)
from features.ollama_invite_extract import clean_company_name

logger = logging.getLogger(__name__)

RECORDED = "INTERVIEW_COMPANY_RECORDED"
RESTORED = "INTERVIEW_COMPANY_RESTORED"
_INVITING = ("interview_confirmed", "interview_rescheduled", "interview_shortlisted", "interview_update")


class ReviewError(ValueError):
    """Why an answer cannot be recorded, in words for the person giving it."""


def missing_company(row: dict[str, Any]) -> str:
    """Why this booking's company is still to be found, or "" when it records one.

    "no company" is the rule Daily Ops shows "Company not specified" by
    (`dailyOps/companyName.js`). A recruiting agency is a name, and Daily Ops
    shows it, but it is not whom the interview is with: a candidate who booked
    by hand may know only the agency.
    """
    from core.company_directory import recruiter_named

    people = tuple(p for p in (str(row.get("name") or ""), str(row.get("interview_attendee") or "")) if p)
    name = clean_company_name(row.get("interview_company"), people=people)
    return "no company" if not name else "a recruiting agency" if recruiter_named(name) else ""


def known_companies() -> Evidence:
    """What the mail already received says about who writes from which domain.

    Two sources, neither of them this resolver's own output: companies the
    alerts themselves named, and answers a person gave in AI Mail Review. A
    domain any of those mails shows placing people with clients is an agency's:
    what it was once booked under says nothing about its next mail.
    Unreadable storage is no evidence, never an error: the booking stands.
    """
    from core.db.connection import get_connection, use_postgres
    from core.recruitment_mail_store import _notification_columns

    if not use_postgres():
        return Evidence([])
    try:
        with get_connection() as conn, conn.cursor() as cur:
            only_stated = " AND n.company_source IS NULL" if "company_source" in _notification_columns(cur) else ""
            # The same words `company_finding` reads as an agency's, in the
            # database's spelling of a word boundary.
            cur.execute(f"""SELECT n.sender_email, n.company_name, n.candidate_name,
                                   COALESCE(n.email_subject, '') || ' ' || COALESCE(m.body_text, '') ~* %s
                              FROM mail_monitoring_notifications n
                              LEFT JOIN mailbox_messages m ON m.provider_message_id = n.gmail_message_id
                             WHERE btrim(COALESCE(n.company_name, '')) <> ''{only_stated}""",
                        (_WRITES_AS_AGENCY.pattern.replace(r"\b", r"\y"),))
            rows = cur.fetchall()
            named = [(sender, company) for sender, company, person, _places in rows
                     if not names_the_person(company, person or "")]
            named += [(f"reviewed@{domain}", company) for domain, company in _taught(cur)]
        return Evidence(named, agencies={sender_domain(sender) for sender, _c, _p, places in rows if places})
    except Exception:  # noqa: BLE001 - no evidence is an answer; the booking must not fail
        logger.warning("known companies could not be read", exc_info=True)
        return Evidence([])


def _latest_answers(cur, limit: int = 0) -> list[dict[str, Any]]:
    """Each booking's latest answer, undone ones included, newest first."""
    cur.execute(
        """SELECT * FROM (
               SELECT DISTINCT ON (source_id) source_id, action, actor, previous_value, new_value, created_at
                 FROM recruitment_audit_log WHERE action IN (%s, %s)
                ORDER BY source_id, created_at DESC, id DESC) latest
            ORDER BY created_at DESC""" + (" LIMIT %s" if limit else ""),
        (RECORDED, RESTORED, limit) if limit else (RECORDED, RESTORED),
    )
    names = [column[0] for column in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def _taught(cur) -> list[tuple[str, str]]:
    return [(answer["new_value"]["sender_domain"], answer["new_value"]["company"])
            for answer in _latest_answers(cur)
            if answer["action"] == RECORDED and (answer["new_value"] or {}).get("sender_domain")]


_MESSAGE_COLUMNS = ("provider_message_id", "candidate_id", "subject", "body_text", "html_body_text", "sender_email",
                    "sender_name", "sent_at", "authentication_results", "received_spf", "structured_result")
# The HTML copy is read only when the mail has no text one: it can be megabytes.
_MESSAGE_SQL = """SELECT m.provider_message_id, m.candidate_id, m.subject, m.body_text,
                         CASE WHEN COALESCE(m.body_text, '') = '' THEN m.html_body_text END, m.sender_email,
                         m.sender_name, m.sent_at, m.authentication_results, m.received_spf, a.structured_result
                    FROM mailbox_messages m
                    LEFT JOIN interview_mail_analyses a ON a.mailbox_message_id = m.id """


def _mails(cur, where: str, params: tuple) -> list[dict[str, Any]]:
    cur.execute(_MESSAGE_SQL + where + " ORDER BY m.sent_at DESC NULLS LAST", params)
    return [dict(zip(_MESSAGE_COLUMNS, row)) for row in cur.fetchall()]


def _starts_at(mail: dict[str, Any]) -> tuple[str, str] | None:
    """The invitation's date and start in IST, converted the way booking converts it."""
    from services import interview_auto_booking as booking

    reading = mail.get("structured_result") or {}
    if not reading.get("interview"):
        return None
    try:
        sent = booking.interview_lifecycle._sent_at(mail.get("sent_at"))
        schedule = booking.normalized_schedule(
            reading, now=sent, arrived_at=sent, source_text=booking._schedule_source_text(reading, mail),
            sender_zone=booking.interview_timezones.sender_default_zone(mail.get("sender_email")),
            origin=booking._schedule_origin(reading))
    except Exception:  # noqa: BLE001 - a mail with no usable schedule describes no booking
        return None
    return (schedule["date"], schedule["time"]) if schedule else None


def _source_mails(cur, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Booking id -> the mail it was booked from.

    A booking made on the Slot Booking form carries no message id. Its mail is
    the one invitation in the same person's own mailbox for exactly the same
    date and start, and only when there is exactly one.
    """
    from features import candidate_store

    ids = sorted({str(r.get("interview_source_message_id")) for r in rows if r.get("interview_source_message_id")})
    by_id: dict[str, dict[str, Any]] = {}
    for mail in _mails(cur, "WHERE m.provider_message_id = ANY(%s)", (ids,)) if ids else []:
        by_id.setdefault(str(mail["provider_message_id"]), mail)
    found = {str(r["id"]): by_id[str(r.get("interview_source_message_id"))]
             for r in rows if str(r.get("interview_source_message_id") or "") in by_id}
    unlinked = [r for r in rows if not r.get("interview_source_message_id")]
    days = sorted({str(r.get("date") or "")[:10] for r in unlinked})
    if not days:
        return found
    by_start: dict[tuple[str, str], list[dict[str, Any]]] = {}
    # A day either side: the mail's own date is in its own time zone.
    for mail in _mails(cur, """WHERE a.classification = ANY(%s) AND EXISTS (
                                 SELECT 1 FROM unnest(%s::date[]) AS day
                                  WHERE a.interview_date BETWEEN day - 1 AND day + 1)""", (list(_INVITING), days)):
        start = _starts_at(mail)
        if start:
            by_start.setdefault(start, []).append(mail)
    for row in unlinked:
        start = (str(row.get("date") or "")[:10], candidate_store.normalise_interview_clock(str(row.get("time") or "")))
        mails = by_start.get(start)
        if not mails:
            continue
        person = {str(i) for i in candidate_store.candidate_identity_ids(str(row["id"]))}
        mine = [m for m in mails if str(m.get("candidate_id")) in person]
        if mine and len({str(m.get("subject")) for m in mine}) == 1:
            found[str(row["id"])] = mine[0]
    return found


def _finding(row: dict[str, Any], mail: dict[str, Any] | None, evidence: Evidence) -> dict[str, Any]:
    person = {"candidate": {"name": row.get("name")}}
    if mail:
        return company_finding({**(mail.get("structured_result") or {}), **person}, mail, evidence)
    # The mail itself is gone or was never linked. A booking made from a calendar
    # invitation still holds the event's own title, word for word.
    title = str(row.get("interview_role") or "") if row.get("interview_calendar_uid") else ""
    finding = company_finding({**person, "calendar": {"summary": title}}, {}, evidence)
    if not finding["company"] and row.get("interview_source_message_id"):
        finding["reason"] = "the email this was booked from is no longer stored"
    return finding


def _screenshot(row: dict[str, Any]) -> str:
    """Where the booking's own screenshot is served from, or "" when its file is gone."""
    from features import candidate_store

    proof = candidate_store._latest_slot_screenshot_proof(row)
    kind = candidate_store.AttachmentType.SLOT_SCREENSHOT_PROOF
    return proof["url"] if proof and candidate_store.get_attachment(str(row["id"]), str(proof["id"]), kind) else ""


def _bookings() -> list[dict[str, Any]]:
    from features import candidate_store

    return candidate_store._interview_rows_for_range(*candidate_store._ALL_TIME_SPAN)


def review() -> dict[str, Any]:
    """Every booking without a company, newest first, and the answers given so far. Read-only."""
    from core.db.connection import get_connection

    every = _bookings()
    rows = [row for row in every if missing_company(row)]
    evidence = known_companies()
    with get_connection() as conn, conn.cursor() as cur:
        mails = _source_mails(cur, rows)
        answers = _latest_answers(cur, 200)
    pending = []
    for row in sorted(rows, key=lambda r: (str(r.get("date") or ""), str(r.get("time") or "")), reverse=True):
        mail = mails.get(str(row["id"]))
        finding, screenshot = _finding(row, mail, evidence), _screenshot(row)
        pending.append({
            "booking_id": str(row["id"]), "candidate_name": row.get("name") or "",
            "date": str(row.get("date") or "")[:10], "time": row.get("time") or "",
            "round": row.get("interview_round") or "", "stored": str(row.get("interview_company") or "").strip(),
            "stored_is": missing_company(row),
            "booked_from": "email" if row.get("interview_source_message_id") else "form",
            "screenshot": screenshot,
            "email": {"subject": mail.get("subject") or "", "sender_name": mail.get("sender_name") or "",
                      "sender_email": mail.get("sender_email") or "", "sent_at": str(mail.get("sent_at") or ""),
                      "calendar_title": calendar_title(mail.get("structured_result") or {})} if mail else None,
            "proposed": finding["company"], "source": finding["source"], "recruiter": finding["recruiter"],
            "reason": finding["reason"], "suggestions": finding["suggestions"],
        })
    held = {str(row["id"]): row for row in every}
    recorded = []
    for answer in answers:
        row = held.get(str(answer["source_id"]))
        new = answer["new_value"] or {}
        if answer["action"] != RECORDED or not row:
            continue
        recorded.append({
            "booking_id": str(answer["source_id"]), "candidate_name": row.get("name") or "",
            "date": str(row.get("date") or "")[:10], "time": row.get("time") or "", "company": new.get("company") or "",
            "evidence": new.get("evidence") or "", "recorded_by": answer["actor"], "recorded_at": str(answer["created_at"]),
            # Changed since by someone else: undoing would discard their value.
            "can_undo": str(row.get("interview_company") or "") == new.get("company"),
        })
    return {"pending": pending, "recorded": recorded, "bookings": len(every)}


def record_company(booking_id: str, company: str, *, actor: str, evidence: str = "") -> dict[str, Any]:
    """A person names one booking's hiring company. Writes that field only, and never over a company."""
    from core import company_directory
    from core import recruitment_mail_store as store
    from core.db.connection import get_connection
    from features import candidate_store

    row = next((r for r in _bookings() if str(r.get("id")) == str(booking_id)), None)
    if not row:
        raise LookupError("This interview booking was not found.")
    if not missing_company(row):
        raise ReviewError(f"This booking already records {row['interview_company']}. Nothing was changed.")
    typed = candidate_store.normalise_interview_company(company)
    people = tuple(p for p in (str(row.get("name") or ""), str(row.get("interview_attendee") or "")) if p)
    name = clean_company_name(typed, people=people)
    if not name:
        raise ReviewError("Enter the hiring company's name.")
    agency = company_directory.recruiter_named(name)
    if agency:
        raise ReviewError(f"{agency} is a recruiting agency. Enter the company it is hiring for, or leave this waiting.")
    if is_bgv_vendor_name(name):
        raise ReviewError(f"{name} runs background checks for employers. Enter the hiring company.")
    with get_connection() as conn, conn.cursor() as cur:
        mail = _source_mails(cur, [row]).get(str(row["id"]))
    domain = verified_sender_domain(mail.get("structured_result") or {}, mail) if mail else ""
    taught = domain if domain and _is_domains_own_name(name, domain) and not company_directory.recruiter_of_domain(domain) else ""
    before = str(row.get("interview_company") or "")
    candidate_store.set_interview_company(str(row["id"]), name, expected=before)
    try:
        store.audit(actor=actor, role="operator", action=RECORDED, candidate_id=str(row["id"]), source_id=str(row["id"]),
                    previous={"company": before},
                    new={"company": name, "sender_domain": taught, "evidence": str(evidence or "").strip()[:500]})
    except Exception:
        # Unaudited is not an option: the answer is taken back.
        candidate_store.set_interview_company(str(row["id"]), before, expected=name)
        raise
    store.clear_resolved_companies()
    return {"booking_id": str(row["id"]), "company": name, "previous": before}


def undo_company(booking_id: str, *, actor: str) -> dict[str, Any]:
    """Take back the latest answer for a booking, when the booking still holds it."""
    from core import recruitment_mail_store as store
    from core.db.connection import get_connection
    from features import candidate_store

    with get_connection() as conn, conn.cursor() as cur:
        answer = next((a for a in _latest_answers(cur) if str(a["source_id"]) == str(booking_id)), None)
    if not answer or answer["action"] != RECORDED:
        raise LookupError("No recorded answer for this booking.")
    given, before = answer["new_value"]["company"], (answer["previous_value"] or {}).get("company") or ""
    candidate_store.set_interview_company(str(booking_id), before, expected=given)
    store.audit(actor=actor, role="operator", action=RESTORED, candidate_id=str(booking_id), source_id=str(booking_id),
                previous={"company": given}, new={"company": before})
    store.clear_resolved_companies()
    return {"booking_id": str(booking_id), "company": before, "previous": given}

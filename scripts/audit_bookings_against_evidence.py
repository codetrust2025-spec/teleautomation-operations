#!/usr/bin/env python3
"""Audit every interview booking against the original email that made it. READ-ONLY.

Run inside the operations-api container (where the database is):

    python scripts/audit_bookings_against_evidence.py report  > booking-audit.json
    python scripts/audit_bookings_against_evidence.py explain --candidate "Pujitha" --date 2026-12-08

`report` re-reads each confirmed booking's source email (subject, body, sender) and the AI reading stored
with it, applies the same rules new bookings now follow, and lists what it would propose:

  * false_positive  -- the email does not call the meeting an interview (onboarding, documents, laptop or
                       asset collection, an internal meeting) or never names an interview at all
                       (`features.interview_round_evidence.invitation_purpose`);
  * company         -- the stored company is empty or not a company, and the email proves one
                       (`core.mail_alert_company.booking_company`); or the stored one is a background-check
                       vendor; or an agency's stated client differs from what is stored;
  * round           -- the stored round differs from the one the email states (`resolve_round`), or none is
                       stored and the email states one;
  * schedule        -- the email's date/time, converted to IST the way booking does, differs from the stored one.

`explain` prints, for one booking, the original email and the AI reading behind it -- what the model said,
its confidence and its quoted evidence -- and what the rules above make of it.

Nothing here writes. The transaction is READ ONLY, and the output is a proposal for a person to approve.
Bookings with no linked source email (booked by hand or from the public Slot Booking page) cannot be checked
against an email and are listed as such, never guessed.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any


def _connection():
    from core.db.connection import get_connection

    return get_connection()


def _source(cur, row: dict) -> dict | None:
    mid = str(row.get("interview_source_message_id") or "")
    if not mid:
        return None
    cur.execute(
        "SELECT id, subject, body_text, html_body_text, sender_email, sender_name, sent_at "
        "FROM mailbox_messages WHERE provider_message_id=%s ORDER BY sent_at DESC NULLS LAST LIMIT 1", (mid,))
    found = cur.fetchone()
    if not found:
        return None
    key, subject, body_text, html_body_text, sender_email, sender_name, sent_at = found
    cur.execute(
        "SELECT classification, ai_confidence, ai_summary, ai_reason, structured_result, company_name, "
        "interview_round, interview_date, interview_time, timezone FROM interview_mail_analyses "
        "WHERE mailbox_message_id=%s ORDER BY created_at DESC LIMIT 1", (key,))
    analysis = cur.fetchone()
    reading: dict[str, Any] = {}
    meta: dict[str, Any] = {}
    if analysis:
        (classification, confidence, summary, reason, structured, company, round_name,
         date, time, zone) = analysis
        reading = dict(structured or {})
        meta = {"classification": classification, "confidence": confidence, "summary": summary, "reason": reason,
                "company": company, "round": round_name, "date": str(date or ""), "time": time, "timezone": zone}
    return {
        "message": {"provider_message_id": mid, "subject": subject or "", "body_text": body_text or "",
                    "html_body_text": html_body_text or "", "sender_email": sender_email or "",
                    "sender_name": sender_name or "", "sent_at": str(sent_at or "")},
        "reading": reading, "analysis": meta,
    }


def _findings(row: dict, src: dict) -> dict:
    from core.mail_alert_company import booking_company, company_key, is_bgv_vendor_name
    from features import candidate_store as cs
    from features import interview_round_evidence as evidence
    from features.ollama_invite_extract import clean_company_name
    from services import interview_auto_booking as booking

    message, reading = src["message"], src["reading"]
    out: dict[str, Any] = {}
    purpose = evidence.invitation_purpose(booking._invitation_sources(reading, message))
    title_type = next((t for _n, text in booking._invitation_sources(reading, message)[:2]
                       if (t := evidence.non_interview_type_from_title(text)[0])), "")
    if purpose["status"] != "interview" and not title_type:
        out["false_positive"] = {"status": purpose["status"], "purpose": purpose["purpose"],
                                 "phrase": purpose["phrase"], "source": purpose["source"],
                                 "reason": purpose["reason"], "proposal": "release this booking (not an interview)"}
    stored = str(row.get("interview_company") or "")
    company, source = booking_company({**reading, "candidate": {"name": row.get("name")}}, message)
    stored_ok = clean_company_name(stored, people=(str(row.get("name") or ""),))
    if (not stored_ok or is_bgv_vendor_name(stored_ok) or (source == "stated client" and company != stored_ok)) \
            and company and company_key(company) != company_key(stored):
        out["company"] = {"stored": stored, "proposed": company, "evidence": source}
    elif not stored_ok:
        out["company"] = {"stored": stored, "proposed": "", "evidence": "none: shown as Company not specified"}
    round_verdict = evidence.resolve_round(booking._round_evidence_sources(reading, message))
    stored_round = cs.normalise_interview_round(row.get("interview_round"))
    if round_verdict["round"] and round_verdict["round"] != stored_round:
        out["round"] = {"stored": stored_round, "proposed": round_verdict["round"], "evidence": round_verdict["reason"]}
    if reading.get("interview"):
        try:
            # Read as of when the email arrived, as booking did: a past interview is not "in the past" then.
            sent = booking.interview_lifecycle._sent_at(message.get("sent_at"))
            schedule = booking.normalized_schedule(
                reading, now=sent, arrived_at=sent, source_text=booking._schedule_source_text(reading, message),
                sender_zone=booking.interview_timezones.sender_default_zone(message.get("sender_email")),
                origin=booking._schedule_origin(reading))
        except Exception as exc:  # the reading has no usable schedule: say so, propose nothing
            schedule = None
            out["schedule_unreadable"] = str(exc)
        if schedule and (schedule.get("date") != str(row.get("date") or "")[:10]
                         or schedule.get("time") != str(row.get("time") or "")[:5]):
            out["schedule"] = {"stored": f"{row.get('date')} {row.get('time')}-{row.get('time_end') or ''}",
                               "proposed_ist": f"{schedule.get('date')} {schedule.get('time')}-{schedule.get('time_end') or ''}",
                               "source_timezone": schedule.get("source_timezone")}
    return out


def _bookings():
    from features import candidate_store as cs

    rows = cs._load(force=True)["candidates"]
    return [r for r in rows if r.get("slot_confirmed") and r.get("date") and cs.slot_still_stands(r)], cs


def cmd_report(_args) -> int:
    rows, cs = _bookings()
    report = {"checked": 0, "no_source_email": [], "findings": []}
    with _connection() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        for row in rows:
            src = _source(cur, row)
            base = {"booking_id": row.get("id"), "candidate": row.get("name"), "date": row.get("date"),
                    "time": row.get("time"), "time_end": row.get("time_end"),
                    "company": row.get("interview_company"), "round": row.get("interview_round"),
                    "source": cs.interview_booking_source(row),
                    "attendance": cs.row_interview_attendance_status(row),
                    "payment": row.get("payment"), "expected_payment": row.get("expected_payment")}
            if not src:
                report["no_source_email"].append(base)
                continue
            report["checked"] += 1
            found = _findings(row, src)
            if found:
                report["findings"].append({**base, "email_subject": src["message"]["subject"],
                                           "sender": src["message"]["sender_email"], **found})
        conn.rollback()
    report["totals"] = {key: sum(1 for f in report["findings"] if key in f)
                        for key in ("false_positive", "company", "round", "schedule")}
    report["totals"]["no_source_email"] = len(report["no_source_email"])
    json.dump(report, sys.stdout, indent=1, default=str)
    return 0


def cmd_explain(args) -> int:
    rows, cs = _bookings()
    needle = args.candidate.lower()
    picked = [r for r in rows if needle in str(r.get("name") or "").lower()
              and (not args.date or str(r.get("date") or "")[:10] == args.date)]
    with _connection() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        out = []
        for row in picked:
            src = _source(cur, row)
            out.append({
                "booking": {k: row.get(k) for k in ("id", "name", "date", "time", "time_end", "interview_company",
                                                    "interview_round", "interview_role", "interview_booking_source",
                                                    "interview_source_message_id", "interview_calendar_uid")},
                "source_email": src["message"] if src else None,
                "ai_reading": {"analysis": src["analysis"], "evidence": src["reading"].get("evidence"),
                               "calendar": src["reading"].get("calendar"), "interview": src["reading"].get("interview"),
                               "classification_source": src["reading"].get("classification_source")} if src else None,
                "rules_now": _findings(row, src) if src else "no linked source email",
            })
        conn.rollback()
    json.dump(out, sys.stdout, indent=1, default=str)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("report")
    explain = sub.add_parser("explain")
    explain.add_argument("--candidate", required=True)
    explain.add_argument("--date", default="")
    args = parser.parse_args(argv)
    return {"report": cmd_report, "explain": cmd_explain}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())

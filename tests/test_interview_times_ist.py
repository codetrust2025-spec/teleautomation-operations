"""Every interview time is booked in IST, whatever zone the invite was written in.

P0, 7 Dec 2026. A TCS invite read "Tue Dec 8, 2026
7am - 7:30am (UTC)". The Slot Booking form, filled from the invite screenshot,
offered 8 Dec 2026, 07:00 AM - 07:30 AM IST. It is 12:30 PM - 1:00 PM IST.

These drive the real entry points -- the screenshot route, the mail agent and
its automatic booking, calendar invitations, the plain-text invitation reader,
the booking save -- with only the model and storage faked. The conversion is
`services/interview_timezones.py`, the one every path goes through.

Only modules the old code also had are imported at the top, so this file runs
against 7b76d2f and shows which of these failed there.
"""
from __future__ import annotations

import json
from copy import deepcopy
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.public_slot_api import install_public_slot_routes
from features import candidate_store as cs
from features import ollama_invite_extract as invite_extract
from services import interview_auto_booking as booking
from services import recruitment_mail_agent as agent
from services.calendar_invite_parser import trusted_interview_result
from tests.test_backend_entailment_clears_stale_review import model_result
from tests.test_interview_auto_booking import install_store_fakes, slot_writer
from tests.test_public_slot_booking_flow import _client, _subscribe

# Two weeks out, so nothing here turns into a past interview with the calendar.
DAY = date.today() + timedelta(days=14)
NEXT_DAY = DAY + timedelta(days=1)


# ── The invite screenshot: /public/slots/extract-invite-ai ─────────────────

def _read_screenshot(monkeypatch, **reply):
    """The booking form's own request, with the vision model's answer faked.

    AI-only, as production runs it (OCR is off there). The model is told to
    copy the clock and the zone exactly as written, and that is what it did
    for the TCS invite -- including the schema's "timezone": "Asia/Kolkata",
    which is a default, not a reading.
    """
    monkeypatch.delenv("INVITE_EXTRACTION_MODE", raising=False)
    monkeypatch.setenv("OCR_ENABLED", "false")
    monkeypatch.setattr(invite_extract, "_is_ollama_available", lambda: True)
    answer = {
        "interview_date": DAY.isoformat(), "start_time": "07:00 AM", "end_time": "07:30 AM",
        "timezone": "Asia/Kolkata", "timezone_written": "UTC",
        "interview_round": "L1", "company": "Tata Consultancy Services",
        "candidate_name": "Ira Testwala", "confidence_score": 92,
        "missing_fields": [], "warnings": [],
        "looks_like_interview_invite": True, "is_payment_screenshot": False,
        **reply,
    }
    monkeypatch.setattr(invite_extract, "call_ollama_vision_model", lambda *_a, **_k: json.dumps(answer))
    app = FastAPI()
    install_public_slot_routes(app)
    response = TestClient(app).post(
        "/public/slots/extract-invite-ai", files={"file": ("invite.png", b"png-bytes", "image/png")},
    )
    assert response.status_code == 200
    return response.json()["data"]


def test_the_tcs_invite_in_utc_fills_the_form_with_its_ist_time(monkeypatch):
    data = _read_screenshot(monkeypatch)
    assert (data["interview_date"], data["start_time"], data["end_time"]) == (DAY.isoformat(), "12:30 PM", "01:00 PM")
    assert data["timezone"] == "Asia/Kolkata"
    assert data["timezone_status"] == "converted"
    # Still filled on its own: a converted reading is a confident one.
    assert data["auto_booking_safe"] is True and data["manual_fields_required"] is False
    # The invite's own time is kept beside the IST one.
    assert (data["source_interview_date"], data["source_start_time"], data["source_end_time"]) == (
        DAY.isoformat(), "07:00 AM", "07:30 AM")
    assert data["source_timezone"] == "UTC"
    evidence = data["time_evidence"]
    assert (evidence["source_start"], evidence["source_end"], evidence["source_timezone"]) == ("07:00", "07:30", "UTC")
    assert (evidence["ist_date"], evidence["ist_start"], evidence["ist_end"]) == (DAY.isoformat(), "12:30", "13:00")
    assert "7:00 AM – 7:30 AM UTC" in data["timezone_note"]


@pytest.mark.parametrize(("written", "start", "end", "ist_start", "ist_end"), [
    # GMT is UTC+0, whatever London's clocks do in summer.
    ("GMT", "07:00 AM", "07:30 AM", "12:30 PM", "01:00 PM"),
    # Gmail and Outlook write the offset in the label.
    ("GMT-05:00", "09:00 AM", "10:00 AM", "07:30 PM", "08:30 PM"),
    # A place with its own rules: Singapore, UTC+8.
    ("SGT", "10:00 AM", "11:00 AM", "07:30 AM", "08:30 AM"),
    ("Singapore Standard Time", "10:00 AM", "11:00 AM", "07:30 AM", "08:30 AM"),
    # Outlook's display name for New York; the date decides the offset.
    ("(UTC-05:00) Eastern Time (US & Canada)", "09:00 AM", "09:45 AM", "07:30 PM", "08:15 PM"),
])
def test_an_invite_in_another_zone_is_converted_once(monkeypatch, written, start, end, ist_start, ist_end):
    day = date(DAY.year + 1, 1, 13)  # January: New York on EST, no summer time anywhere
    data = _read_screenshot(monkeypatch, interview_date=day.isoformat(), start_time=start,
                            end_time=end, timezone_written=written)
    assert (data["interview_date"], data["start_time"], data["end_time"]) == (day.isoformat(), ist_start, ist_end)
    assert data["timezone_status"] == "converted"


@pytest.mark.parametrize("written", ["IST", "Asia/Kolkata", "GMT+05:30", "(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi"])
def test_an_invite_already_in_ist_is_not_converted_again(monkeypatch, written):
    data = _read_screenshot(monkeypatch, start_time="03:00 PM", end_time="03:45 PM", timezone_written=written)
    assert (data["start_time"], data["end_time"]) == ("03:00 PM", "03:45 PM")
    assert data["timezone_status"] == "already_ist"
    assert data["auto_booking_safe"] is True


def test_an_invite_that_crosses_midnight_in_ist_is_booked_on_the_next_day(monkeypatch):
    data = _read_screenshot(monkeypatch, start_time="07:00 PM", end_time="07:30 PM")
    assert (data["interview_date"], data["start_time"]) == (NEXT_DAY.isoformat(), "12:30 AM")
    assert data["end_time"] == "01:00 AM"
    assert data["time_evidence"]["day_shift"] == 1
    assert data["source_interview_date"] == DAY.isoformat()


def test_an_invite_whose_end_crosses_midnight_in_ist_leaves_the_end_for_a_person(monkeypatch):
    data = _read_screenshot(monkeypatch, start_time="06:00 PM", end_time="07:00 PM")
    assert (data["interview_date"], data["start_time"]) == (DAY.isoformat(), "11:30 PM")
    assert data["end_time"] == ""
    assert any("after midnight" in warning for warning in data["warnings"])


@pytest.mark.parametrize(("written", "problem"), [
    ("CST", "ambiguous"),   # Chicago, China or Cuba
    ("BST", "ambiguous"),   # British summer or Bangladesh
    ("Mars Standard", "unknown"),
])
def test_an_invite_whose_written_zone_is_not_known_is_flagged_not_guessed(monkeypatch, written, problem):
    data = _read_screenshot(monkeypatch, timezone_written=written)
    assert data["timezone_status"] == "needs_review"
    assert data["timezone_problem"] == problem
    # The form fills nothing from it on its own...
    assert data["auto_booking_safe"] is False and data["manual_fields_required"] is True
    assert data["timezone"] == ""
    # ...and says why, in words a person can act on.
    assert "Check the invite and enter the IST time" in data["warnings"][0]
    assert data["timezone_confirmable"] is False


# ── No zone written: IST by default (Phase 4, 12 Dec 2026) ─────────────────

@pytest.mark.parametrize("written", ["", "unknown", "Not specified", "N/A"])
def test_an_invite_with_no_zone_written_is_filled_as_ist(monkeypatch, written):
    data = _read_screenshot(monkeypatch, timezone_written=written, start_time="10:00 PM", end_time="10:45 PM")
    assert (data["interview_date"], data["start_time"], data["end_time"]) == (DAY.isoformat(), "10:00 PM", "10:45 PM")
    assert data["timezone"] == "Asia/Kolkata"
    assert data["timezone_status"] == "already_ist"
    assert data["auto_booking_safe"] is True and data["manual_fields_required"] is False
    assert data["timezone_confirmable"] is False
    assert data["time_evidence"]["zone_assumed"] is True
    assert data["time_evidence"]["source_timezone_written"] == ""
    assert "taken as IST" in data["timezone_note"]


def test_an_invite_that_writes_ist_is_not_marked_as_assumed(monkeypatch):
    data = _read_screenshot(monkeypatch, timezone_written="IST", start_time="10:00 PM", end_time="10:45 PM")
    assert data["timezone_status"] == "already_ist"
    assert data["time_evidence"]["zone_assumed"] is False


def test_a_zone_the_model_left_out_but_the_invite_text_writes_is_converted(monkeypatch):
    """The model reported no zone, but the invite's own text says UTC: that wins over the default."""
    data = _read_screenshot(monkeypatch, timezone_written="",
                            raw_detected_text=f"{DAY:%a %b} {DAY.day}, {DAY.year} 7am - 7:30am (UTC)")
    assert (data["start_time"], data["end_time"]) == ("12:30 PM", "01:00 PM")
    assert data["timezone_status"] == "converted"
    assert data["time_evidence"]["zone_assumed"] is False


def test_an_ambiguous_zone_in_the_invite_text_is_not_defaulted(monkeypatch):
    data = _read_screenshot(monkeypatch, timezone_written="",
                            raw_detected_text=f"{DAY:%a %b} {DAY.day}, {DAY.year} 7am - 7:30am CST")
    assert data["timezone_status"] == "needs_review"
    assert data["timezone_problem"] == "ambiguous"
    assert data["auto_booking_safe"] is False


WINTER, SUMMER = date(2099, 1, 15), date(2099, 7, 15)   # fixed: daylight saving decides offsets


@pytest.mark.parametrize(("day", "written", "clock", "expected"), [
    (WINTER, "EST", ("09:00 AM", "10:00 AM"), (WINTER, "07:30 PM", "08:30 PM")),      # New York, UTC-5
    (SUMMER, "EST", ("09:00 AM", "10:00 AM"), (SUMMER, "06:30 PM", "07:30 PM")),      # EST in July means EDT
    (SUMMER, "EDT", ("09:00 AM", "10:00 AM"), (SUMMER, "06:30 PM", "07:30 PM")),
    (WINTER, "PST", ("08:00 AM", "08:30 AM"), (WINTER, "09:30 PM", "10:00 PM")),      # Los Angeles, UTC-8
    (WINTER, "GMT", ("10:00 AM", "11:00 AM"), (WINTER, "03:30 PM", "04:30 PM")),
    (SUMMER, "Europe/London", ("05:00 PM", "05:30 PM"), (SUMMER, "09:30 PM", "10:00 PM")),  # BST, UTC+1
    (WINTER, "CET", ("10:00 AM", "10:30 AM"), (WINTER, "02:30 PM", "03:00 PM")),      # Paris, UTC+1
    (WINTER, "SGT", ("05:00 PM", "05:30 PM"), (WINTER, "02:30 PM", "03:00 PM")),      # Singapore, UTC+8
    (WINTER, "GST", ("09:00 AM", "09:30 AM"), (WINTER, "10:30 AM", "11:00 AM")),      # Dubai, UTC+4
    (WINTER, "AEDT", ("09:00 AM", "09:30 AM"), (WINTER, "03:30 AM", "04:00 AM")),     # Sydney summer, UTC+11
    (WINTER, "UTC+02:00", ("12:00 PM", "12:30 PM"), (WINTER, "03:30 PM", "04:00 PM")),
    (WINTER, "(UTC-05:00) Eastern Time (US & Canada)", ("09:00 AM", "09:30 AM"), (WINTER, "07:30 PM", "08:00 PM")),
    (WINTER, "PST", ("11:00 AM", "11:30 AM"), (WINTER + timedelta(days=1), "12:30 AM", "01:00 AM")),  # next India day
])
def test_a_foreign_zone_that_is_written_is_converted_exactly(monkeypatch, day, written, clock, expected):
    data = _read_screenshot(monkeypatch, interview_date=day.isoformat(), timezone_written=written,
                            start_time=clock[0], end_time=clock[1])
    assert data["timezone_status"] == "converted", data.get("timezone_note")
    assert (data["interview_date"], data["start_time"], data["end_time"]) == (expected[0].isoformat(), *expected[1:])
    assert data["time_evidence"]["zone_assumed"] is False


def test_israel_time_is_not_taken_for_india_time(monkeypatch):
    data = _read_screenshot(monkeypatch, timezone_written="IST (Israel)",
                            start_time="10:00 AM", end_time="11:00 AM")
    assert data["timezone_status"] != "already_ist"
    assert data["start_time"] != "10:00 AM" or data["auto_booking_safe"] is False


# ── A mail read by the model, then booked: the Gmail mail agent ────────────

TCS_SUBJECT = "#PERSONAL# - TCS INTERVIEW-EP2026CN0000001-TESTWALA IRA-AZURE DATA ENGINEER"


def _tcs_body(clock="7am – 7:30am (UTC)"):
    return (
        "Hi Ira, As discussed, please find the interview invite details below. "
        f"Your Client interview scheduled on {DAY:%A}, {DAY:%b} {DAY.day}, {DAY.year} {clock}. "
        "Microsoft Teams meeting Join: https://teams.microsoft.com/meet/111222333444555?p=test "
        "Meeting ID: 111 222 333 444 555"
    )


def _model_reading(time="07:00 AM", zone="Asia/Kolkata"):
    value = model_result("INTERVIEW_CONFIRMED", requires_review=False, risk_flags=[])
    value.update(
        company={"name": "Tata Consultancy Services", "domain": "tcs.com"},
        job={"title": "Azure Data Engineer", "employment_type": None, "location": None},
        candidate={"name": "Ira Testwala", "email": "candidate@test.invalid"},
        evidence=[{"source": "EMAIL_BODY", "text": "Your Client interview scheduled", "meaning": "INTERVIEW_CONFIRMED"}],
        interview={"date": DAY.isoformat(), "time": time, "timezone": zone, "mode": "Microsoft Teams",
                   "round": None, "location": None,
                   "meeting_link": "https://teams.microsoft.com/meet/111222333444555?p=test"},
        summary="Client interview scheduled.", reason="Explicit candidate interview schedule.",
    )
    return value


def _process_mail(monkeypatch, body, reading):
    monkeypatch.setenv("AI_INTERVIEW_AUTO_BOOKING_ENABLED", "true")
    monkeypatch.delenv("AI_INTERVIEW_DEFAULT_TIMEZONE_DOMAINS", raising=False)
    candidate, audits = install_store_fakes(monkeypatch)
    candidate["name"] = "Ira Testwala"
    writes, stamped = [], []
    monkeypatch.setattr(booking.candidate_store, "assign_interview_slot", slot_writer("tcs-slot", capture=writes))
    monkeypatch.setattr(booking.candidate_store, "record_interview_time_evidence",
                        lambda cid, evidence: stamped.append((cid, evidence)) or {"id": cid}, raising=False)
    relevance = {"decision": "ESTABLISHED", "message_kind": "RECIPIENT_HIRING_PROCESS", "confidence": 100,
                 "evidence": [{"source": "EMAIL_BODY", "text": "Your Client interview scheduled"}],
                 "reason": "Explicit interview."}
    outputs = iter([relevance, reading, deepcopy(reading)])
    monkeypatch.setattr(agent, "chat_structured", lambda **kw: SimpleNamespace(
        content=json.dumps(deepcopy(next(outputs))), model="replay", duration_ms=1))
    monkeypatch.setattr(agent, "_publish", lambda *a, **kw: None)
    monkeypatch.setattr(agent.store, "insert_message", lambda *a: ({"id": "mail-row"}, True))
    for name in ("is_duplicate_content", "is_duplicate_offer_attachment", "is_duplicate_thread_status"):
        monkeypatch.setattr(agent.store, name, lambda *a, **k: False)
    monkeypatch.setattr(agent.store, "mark_message_status", lambda *a, **kw: None)
    monkeypatch.setattr(agent.store, "record_analysis", lambda *a, **kw: {})
    monkeypatch.setattr(agent.store, "create_event", lambda cid, mid, value, **kw: {
        "id": "event", "mailbox_message_id": mid, "candidate_id": cid,
        "classification": value["classification"], "notification": {"id": "n1"}})
    monkeypatch.setattr("services.recruitment_notifications.notify_detection", lambda *a: None)
    message = {"provider_message_id": "tcs-invite", "provider_thread_id": "tcs-thread",
               "subject": TCS_SUBJECT, "body": body,
               "sender_email": "recruitment@tcs.com", "recipient_email": "candidate@test.invalid",
               "message_direction": "INBOUND", "sent_at": datetime.now(ZoneInfo("UTC")).isoformat()}
    event = agent.process_message({"id": "mb1", "candidate_id": "c1", "email_address": "candidate@test.invalid"}, message, [])
    return event, writes, stamped


def test_the_tcs_mail_in_utc_is_booked_at_its_ist_time_even_when_the_model_says_kolkata(monkeypatch):
    event, writes, stamped = _process_mail(monkeypatch, _tcs_body(), _model_reading())
    assert event["auto_booking"]["automation_state"] == "AUTO_BOOKED"
    assert len(writes) == 1
    assert (writes[0]["date"], writes[0]["time"], writes[0]["time_end"]) == (DAY.isoformat(), "12:30", "13:00")
    # The invite's own time is kept beside the booking.
    assert len(stamped) == 1
    evidence = stamped[0][1]
    assert evidence["status"] == "converted"
    assert (evidence["source_start"], evidence["source_timezone"]) == ("07:00", "UTC")
    assert (evidence["ist_start"], evidence["ist_end"]) == ("12:30", "13:00")
    assert "7am – 7:30am (UTC)" in evidence["source_text"]


def test_a_mail_with_a_bare_time_is_booked_as_ist(monkeypatch):
    event, writes, stamped = _process_mail(monkeypatch, _tcs_body("at 7:00 AM"), _model_reading())
    assert event["auto_booking"]["automation_state"] == "AUTO_BOOKED"
    assert writes[0]["time"] == "07:00"
    assert stamped[0][1]["status"] == "already_ist"
    assert stamped[0][1]["zone_assumed"] is True


def test_a_mail_with_a_bare_time_is_ist_whatever_zone_the_model_names(monkeypatch):
    """Nothing is written beside the clock, so a model's "America/New_York" is not taken: IST."""
    event, writes, stamped = _process_mail(monkeypatch, _tcs_body("at 7:00 PM"),
                                           _model_reading(time="07:00 PM", zone="America/New_York"))
    assert event["auto_booking"]["automation_state"] == "AUTO_BOOKED"
    assert writes[0]["time"] == "19:00"
    assert stamped[0][1]["zone_assumed"] is True


def test_a_mail_with_an_ambiguous_zone_is_still_not_booked(monkeypatch):
    event, writes, _stamped = _process_mail(monkeypatch, _tcs_body("7am – 7:30am (CST)"), _model_reading())
    assert writes == []
    assert event["auto_booking"]["failure_code"] == "AMBIGUOUS_TIMEZONE"


def test_a_mail_in_ist_is_booked_as_written(monkeypatch):
    event, writes, stamped = _process_mail(monkeypatch, _tcs_body("3:00 PM – 3:30 PM IST"),
                                           _model_reading(time="03:00 PM"))
    assert event["auto_booking"]["automation_state"] == "AUTO_BOOKED"
    assert (writes[0]["time"], writes[0]["time_end"]) == ("15:00", "15:30")
    assert stamped[0][1]["status"] == "already_ist"


# ── Calendar invitations (.ics) and the plain-text invitation reader ───────

def _ics(start: str, end: str, *, tzid: str | None):
    # RFC 5545 quotes a parameter value holding ":", as Outlook's display names do.
    param = f'"{tzid}"' if tzid and ":" in tzid else tzid
    stamp = (lambda v: f"DTSTART;TZID={param}:{v}") if tzid else (lambda v: f"DTSTART:{v}")
    stop = (lambda v: f"DTEND;TZID={param}:{v}") if tzid else (lambda v: f"DTEND:{v}")
    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "METHOD:REQUEST", "BEGIN:VEVENT",
        "UID:tcs-ep2026cn0000001@tcs.com", "SEQUENCE:0",
        stamp(start), stop(end),
        "SUMMARY:TCS INTERVIEW - AZURE DATA ENGINEER",
        "ORGANIZER;CN=TCS Recruitment:mailto:recruitment@tcs.com",
        "ATTENDEE;CN=Ira:mailto:candidate@test.invalid",
        "DESCRIPTION:Join https://teams.microsoft.com/l/meetup-join/room",
        "END:VEVENT", "END:VCALENDAR", "",
    ])


def _tcs_mail(**changes):
    value = {
        "sender_name": "TCS Recruitment", "sender_email": "recruitment@tcs.com",
        "recipient_email": "candidate@test.invalid", "subject": TCS_SUBJECT,
        "authentication_results": "mx.google.com; spf=pass smtp.mailfrom=tcs.com; dkim=pass header.d=tcs.com; dmarc=pass header.from=tcs.com",
        "provider_message_id": "tcs-ics", "provider_thread_id": "tcs-thread",
        "sent_at": datetime.now(ZoneInfo("UTC")),
    }
    value.update(changes)
    return value


def _book(monkeypatch, result, message):
    monkeypatch.setenv("AI_INTERVIEW_AUTO_BOOKING_ENABLED", "true")
    install_store_fakes(monkeypatch)
    writes = []
    monkeypatch.setattr(booking.candidate_store, "assign_interview_slot", slot_writer("cal-slot", capture=writes))
    outcome = booking.execute_auto_booking(
        mailbox={"id": "mb1", "candidate_id": "c1", "email_address": "candidate@test.invalid"},
        message=message, event={"mailbox_message_id": "mm1", "notification": {"id": "n1", "email_analysis_id": "ma1"}},
        result=result, correlation_id="corr-ist",
    )
    return outcome, writes


@pytest.mark.parametrize(("tzid", "start", "end", "ist"), [
    # Exchange's UTC, written as a trailing Z.
    (None, f"{DAY:%Y%m%d}T070000Z", f"{DAY:%Y%m%d}T073000Z", ("12:30", "13:00")),
    # Outlook's own display name, which is not an IANA zone.
    ("(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi", f"{DAY:%Y%m%d}T150000", f"{DAY:%Y%m%d}T153000", ("15:00", "15:30")),
    ("Singapore Standard Time", f"{DAY:%Y%m%d}T100000", f"{DAY:%Y%m%d}T110000", ("07:30", "08:30")),
])
def test_a_calendar_invitation_is_booked_at_its_ist_time(monkeypatch, tzid, start, end, ist):
    message = _tcs_mail()
    result = trusted_interview_result(message, [{"filename": "invite.ics", "text": _ics(start, end, tzid=tzid)}])
    assert result is not None and result["classification_source"] == "ICALENDAR_VERIFIED"
    outcome, writes = _book(monkeypatch, result, message)
    assert outcome["status"] == "Auto Booked"
    assert (writes[0]["date"], writes[0]["time"], writes[0]["time_end"]) == (DAY.isoformat(), *ist)


def test_a_plain_text_invitation_in_india_time_written_as_an_offset_is_not_read_as_utc(monkeypatch):
    """"GMT+05:30" used to match GMT, so the reader said UTC and booked a
    10:00 AM IST interview at 3:30 PM."""
    body = (f"Interview invitation. Your interview is on {DAY.day} {DAY:%B} {DAY.year} at 10:00 AM GMT+05:30. "
            "Please join https://teams.microsoft.com/l/meetup-join/room")
    message = _tcs_mail(subject="Interview invitation - TCS", body=body)
    result = trusted_interview_result(message, [])
    assert result is not None and result["classification_source"] == "STRUCTURED_EMAIL_VERIFIED"
    outcome, writes = _book(monkeypatch, result, message)
    assert outcome["status"] == "Auto Booked"
    assert (writes[0]["date"], writes[0]["time"]) == (DAY.isoformat(), "10:00")


def test_a_plain_text_invitation_in_utc_is_booked_at_its_ist_time(monkeypatch):
    body = (f"Interview invitation. Your interview is on {DAY.day} {DAY:%B} {DAY.year} at 7:00 AM "
            "Coordinated Universal Time. Please join https://teams.microsoft.com/l/meetup-join/room")
    message = _tcs_mail(subject="Interview invitation - TCS", body=body)
    result = trusted_interview_result(message, [])
    assert result is not None
    outcome, writes = _book(monkeypatch, result, message)
    assert (writes[0]["date"], writes[0]["time"]) == (DAY.isoformat(), "12:30")


# ── The booking save: /bookings/confirm keeps the invite's own time ─────────

def _confirm(monkeypatch, tmp_path, **fields):
    client = _client(monkeypatch, tmp_path)
    _subscribe()
    booking_fields = {
        "name": "Abilash Perla", "service_type": "profile_service", "interview_round": "L1",
        "company": "Tata Consultancy Services", "date": DAY.isoformat(), "time": "12:30", "time_end": "13:00",
        "idempotency_key": f"tcs-{DAY}", "source_date": DAY.isoformat(), "source_time": "07:00 AM",
        "source_time_end": "07:30 AM", "source_timezone": "UTC",
        "source_text": f"{DAY.day} {DAY:%b %Y}, 7:00 AM – 7:30 AM UTC", "timezone_status": "converted",
        **fields,
    }
    response = client.post("/bookings/confirm", data=booking_fields,
                           files={"file": ("invite.jpg", b"invite", "image/jpeg")})
    assert response.status_code == 200, response.text
    rows = [row for row in cs.list_candidates(stage="all", month="all") if row.get("slot_confirmed")]
    assert len(rows) == 1
    return rows[0]


def test_a_booking_keeps_the_invites_own_time_beside_the_ist_one(monkeypatch, tmp_path):
    row = _confirm(monkeypatch, tmp_path)
    assert (row["date"], row["time"], row["time_end"]) == (DAY.isoformat(), "12:30", "13:00")
    evidence = row["interview_time_evidence"]
    assert evidence["origin"] == "booking_form"
    assert evidence["status"] == "converted"
    assert (evidence["source_date"], evidence["source_start"], evidence["source_end"]) == (DAY.isoformat(), "07:00", "07:30")
    assert evidence["source_timezone"] == "UTC"
    assert (evidence["ist_start"], evidence["ist_end"]) == ("12:30", "13:00")
    assert evidence["booked_matches_conversion"] is True


def test_a_booking_at_the_invites_unconverted_clock_is_marked(monkeypatch, tmp_path):
    row = _confirm(monkeypatch, tmp_path, time="07:00", time_end="07:30")
    assert row["interview_time_evidence"]["booked_matches_conversion"] is False


def test_a_bare_time_booked_from_the_form_is_ist_by_default_and_says_so(monkeypatch, tmp_path):
    row = _confirm(monkeypatch, tmp_path, time="07:00", time_end="07:30", source_timezone="",
                   timezone_status="already_ist")
    evidence = row["interview_time_evidence"]
    assert evidence["status"] == "already_ist"
    assert evidence["zone_assumed"] is True
    assert evidence["booked_matches_conversion"] is True


def test_a_bare_time_booked_at_a_different_clock_is_still_marked(monkeypatch, tmp_path):
    row = _confirm(monkeypatch, tmp_path, time="12:30", time_end="13:00", source_timezone="",
                   timezone_status="already_ist")
    assert row["interview_time_evidence"]["booked_matches_conversion"] is False


# ── Readers that only show a time: the AI-outage fallback and assessments ──

def test_the_ai_outage_reader_keeps_an_hour_only_start_and_its_zone():
    from services.recruitment_semantics import extract_interview_schedule

    schedule = extract_interview_schedule(TCS_SUBJECT, f"{DAY:%a %b} {DAY.day}, {DAY.year} 7am – 7:30am (UTC)")
    assert (schedule["time"], schedule["end_time"], schedule["timezone"]) == ("07:00 AM", "07:30 AM", "UTC")


def test_an_assessment_window_written_in_utc_opens_at_its_ist_time():
    from services import assessment_schedule

    window = assessment_schedule.parse_window(
        "Assessment", "Start time 15-Sep-2026 01:35 PM (UTC) End time 16-Sep-2026 03:00 AM (UTC) Time limit 60 min(s)")
    assert window.start.isoformat() == "2026-09-15T19:05:00+05:30"
    assert window.deadline.isoformat() == "2026-09-16T08:30:00+05:30"

"""Onboarding, document collection, laptop collection and unrelated meetings are not interviews (8 Dec 2026).

They arrive as calendar invitations with a date, a time and a meeting link,
exactly like an interview, and the model's "interview_confirmed" was enough
for the mail agent to put them on the Daily Ops roster. A booking now needs
the invitation's own words -- subject, calendar title, body, or the model's
quotes from them -- to name an interview; a non-interview purpose naming the
meeting blocks it, and so does an invitation that never says interview.

These drive the real entry point, `execute_auto_booking`, with the same store
fakes the rest of the booking suite uses.
"""
from __future__ import annotations

import pytest

from features import interview_round_evidence as evidence
from services import booking_block_reasons
from services import interview_auto_booking as booking
from tests.test_interview_auto_booking import install_store_fakes, result, slot_writer


def _execute(value, *, subject="", body=""):
    return booking.execute_auto_booking(
        mailbox={"id": "mb1", "candidate_id": "c1", "email_address": "candidate@test.invalid"},
        message={"provider_message_id": "gm1", "provider_thread_id": "gt1", "subject": subject, "body_text": body},
        event={"mailbox_message_id": "mm1", "notification": {"id": "n1", "email_analysis_id": "ma1"}},
        result=value, correlation_id="corr1",
    )


def _ai_reading(*quotes, summary="Confirmed interview"):
    """What the model returned: an interview, with its quotes from the mail."""
    value = result()
    value["evidence"] = [{"meaning": "INTERVIEW_CONFIRMED", "text": quote} for quote in quotes]
    value["summary"] = summary
    return value


@pytest.fixture
def bookable(monkeypatch):
    monkeypatch.setenv("AI_INTERVIEW_AUTO_BOOKING_ENABLED", "true")
    _candidate, audits = install_store_fakes(monkeypatch)
    written = []
    monkeypatch.setattr(booking.candidate_store, "assign_interview_slot", slot_writer("slot1", capture=written))
    return audits, written


@pytest.mark.parametrize(("subject", "body", "purpose"), [
    ("Onboarding session - Day 1", "Please join the onboarding session using the link below.", "onboarding"),
    ("Induction programme for new joiners", "Welcome! The induction starts at 12:45 PM IST.", "onboarding"),
    ("Document collection", "Please bring your original documents for verification.", "document collection"),
    ("Pending documents", "Kindly submit your educational certificates and payslips on the call.", "document collection"),
    ("Laptop collection", "Your laptop will be handed over at the reception between 12:45 and 12:55.", "laptop or asset collection"),
    ("Asset handover - ID card and laptop", "Collect your access card.", "laptop or asset collection"),
    ("Town Hall", "Quarterly all-hands for the team.", "an internal meeting"),
])
def test_a_non_interview_meeting_is_not_auto_booked(bookable, subject, body, purpose):
    audits, written = bookable
    # The model called it an interview, at high confidence, with a full schedule.
    outcome = _execute(_ai_reading(subject), subject=subject, body=body)

    assert outcome.get("status") != "Auto Booked"
    assert written == [], "nothing may be written to the roster"
    assert outcome["failure_code"] == "NOT_AN_INTERVIEW_INVITATION"
    assert purpose in outcome["message"]
    assert audits[-1]["auto_booked"] is False


def test_an_invitation_that_never_says_interview_is_not_auto_booked(bookable):
    audits, written = bookable
    outcome = _execute(
        _ai_reading("Meeting scheduled"),
        subject="Catch-up", body="Let's connect tomorrow at 12:45 PM IST. Teams link below.",
    )

    assert written == []
    assert outcome["failure_code"] == "MISSING_EVIDENCE"
    assert audits[-1]["auto_booked"] is False


@pytest.mark.parametrize(("subject", "body"), [
    ("Interview Scheduled - Java Developer", "Your technical interview is confirmed."),
    ("L1 Technical Discussion | Capgemini", "Please join on time."),
    ("Round 2 - React Developer", "Panel details below."),
    # A title that calls the meeting an interview stays one, whatever else the body mentions.
    ("Interview invitation - HCLTech", "After the interview HR will explain the onboarding process and documents."),
])
def test_a_real_interview_invitation_still_books(bookable, subject, body):
    _audits, written = bookable
    outcome = _execute(_ai_reading(subject), subject=subject, body=body)

    assert outcome["status"] == "Auto Booked"
    assert len(written) == 1


def test_the_models_own_summary_is_not_evidence(bookable):
    """Only the mail's words count: a summary the model wrote saying
    "interview" does not make a laptop collection one."""
    _audits, written = bookable
    outcome = _execute(
        _ai_reading("Laptop collection at reception", summary="Interview confirmed for the candidate"),
        subject="Laptop collection", body="Collect your laptop at 12:45 PM.",
    )
    assert written == []
    assert outcome["failure_code"] == "NOT_AN_INTERVIEW_INVITATION"


@pytest.mark.parametrize(("subject", "body", "purpose"), [
    ("Career Consultation with our advisor", "Your session is confirmed.", "a career consultation"),
    ("BGV Verification | Test Candidate | QA | Example Systems",
     "Kindly join the document verification call as discussed.", "a background verification"),
])
def test_career_consultations_and_bgv_calls_are_no_longer_auto_booked(bookable, subject, body, purpose):
    """Owner, 15 Dec 2026, reversing 23 Nov: they are not interviews. One can still be booked by hand."""
    _audits, written = bookable
    outcome = _execute(_ai_reading(subject), subject=subject, body=body)
    assert written == []
    assert outcome["failure_code"] == "NOT_AN_INTERVIEW_INVITATION"
    assert purpose in outcome["message"]


def test_a_blocked_invitation_reads_plainly_in_mail_alerts():
    assert booking_block_reasons.reason_code_for("NOT_AN_INTERVIEW_INVITATION") == booking_block_reasons.INCOMPLETE_EVIDENCE
    described = booking_block_reasons.describe("NOT_AN_INTERVIEW_INVITATION", interview={}, classification="interview_confirmed")
    assert "not an interview" in str(described).lower()


@pytest.mark.parametrize(("sources", "status"), [
    ([("email.subject", "Onboarding"), ("email.body", "")], "not_an_interview"),
    ([("email.subject", "Interview - onboarding team"), ("email.body", "")], "interview"),
    ([("email.subject", "Update"), ("email.body", "Please share your documents for verification.")], "not_an_interview"),
    ([("email.subject", "Update"), ("email.body", "Technical interview at 4 PM. Keep your documents ready.")], "interview"),
    ([("email.subject", "Catch-up"), ("email.body", "See you then.")], "insufficient"),
    ([], "insufficient"),
])
def test_invitation_purpose_reads_only_the_original_words(sources, status):
    assert evidence.invitation_purpose(sources)["status"] == status


def test_the_8_dec_onboarding_invite_replayed_is_not_booked(bookable):
    """The production false positive of 8 Dec 2026, replayed (candidate anonymised).

    An employer's HR sent a 10-minute Teams `invite.ics` titled "Welcome To
    Hitachi HR Connect - <candidate>" whose body booked time "on your first day
    to enable smooth onboarding". No model judged it: the trusted-calendar path
    (ICALENDAR_VERIFIED, `rfc5545-authenticated`) labels any authenticated
    invite naming the candidate as an attendee `interview_confirmed`, and it
    was auto-booked at 12:45-12:55 IST. Its own words never say interview.
    """
    audits, written = bookable
    value = result()
    value.update({
        "classification_source": "ICALENDAR_VERIFIED", "calendar_validation_status": "TRUSTED",
        "validation_status": "VALIDATED", "ai_validation_status": "NOT_REQUIRED", "confidence": 0.99,
        "company": {"name": None, "domain": "hitachidigital.example"},
        "job": {"title": "Welcome To Hitachi HR Connect - Asha Rao"},
        "calendar": {"method": "REQUEST", "summary": "Welcome To Hitachi HR Connect - Asha Rao", "sequence": 0},
        "evidence": [{"text": "Welcome To Hitachi HR Connect - Asha Rao — 2099-07-20T15:00:00+05:30",
                      "source": "ATTACHMENT", "meaning": "INTERVIEW_CONFIRMED"}],
        "summary": "Trusted calendar invite: Welcome To Hitachi HR Connect - Asha Rao",
    })
    value["interview"]["round"] = None
    outcome = booking.execute_auto_booking(
        mailbox={"id": "mb1", "candidate_id": "c1", "email_address": "candidate@test.invalid"},
        message={"provider_message_id": "gm1", "provider_thread_id": "gt1",
                 "subject": "Welcome To Hitachi HR Connect - Asha Rao",
                 "sender_email": "hr@hitachidigital.example",
                 "body": "Hi Asha, Scheduling time to connect with you on your first day to enable smooth "
                         "onboarding and also help should you have any queries. Look forward to welcoming you aboard!"},
        event={"mailbox_message_id": "mm1", "notification": {"id": "n1", "email_analysis_id": "ma1"}},
        result=value, correlation_id="corr1",
    )
    assert written == []
    assert outcome["failure_code"] == "NOT_AN_INTERVIEW_INVITATION"
    assert "onboarding" in outcome["message"]
    assert audits[-1]["auto_booked"] is False


@pytest.mark.parametrize(("subject", "body", "purpose"), [
    # Production, 3 Sep 2026: booked and marked attended as an L1 interview.
    ("TRIAL CALL", "This is just a trial call before the interview to check the audio and video connections.",
     "a trial or test call"),
    # Production, 27 Nov 2026: an agency's test call ahead of a Brillio interview.
    ("Test Call - Service now AI developer - Brillio", "Please join the call.", "a trial or test call"),
    # Production, 3 Dec 2026: booked as an HR round.
    ("Asha - Offer Acceptance Guidance", "Please join. Microsoft Teams meeting", "an offer discussion"),
])
def test_calls_around_an_interview_are_not_the_interview(bookable, subject, body, purpose):
    _audits, written = bookable
    outcome = _execute(_ai_reading(subject), subject=subject, body=body)
    assert written == []
    assert outcome["failure_code"] == "NOT_AN_INTERVIEW_INVITATION"
    assert purpose in outcome["message"]


def test_an_employment_verification_call_is_a_bgv_booking_not_an_interview():
    """Production, 18 Nov 2026: a background-check vendor's "Online PF passbook
    validation ... Previous Employment Verification" call was booked as an HR
    round. It is a BGV call: Daily Ops shows a hand-booked one as that type, and
    since 15 Dec 2026 the mail agent no longer books one at all."""
    title = "Online PF passbook validation -VHSPSPL-TCSBA-05-11-2026-42-Asha Rao-Previous Employment Verification 1"
    assert evidence.non_interview_type_from_title(title)[0] == evidence.BGV_VERIFICATION

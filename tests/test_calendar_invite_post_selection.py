"""A meeting that only follows selection is not an interview.

Four authenticated invitations were auto-booked as interviews in production.
Each came from the employer's own domain, to the monitored candidate alone, as
a short Teams meeting, so each had exactly the employer shape the parser
accepts when a title carries no interview word:

* the HR onboarding team's call for the candidate's first day, titled
  "Welcome To <Company> HR Connect - <candidate>", whose note spoke of "your
  first day", "smooth onboarding" and "welcoming you aboard";
* an "Offer Acceptance Guidance" call, the day the offer letter arrived;
* a "BGV Verification" call, whose note asked the candidate to "join the
  document verification call";
* an "Online PF passbook validation ... Previous Employment Verification" call.

The relevance model was asked whether the mail belonged to the candidate's
hiring process, and onboarding does, so it answered ESTABLISHED and the invite
booked. These tests drive what `process_message` runs and pin the four shapes,
and also the invitations that must keep booking: a role named after the
activity, an invite that says "joining the discussion", and Teams' own
"Joining video calls made simpler". Every person, company and address here is
invented, at reserved domains.
"""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from services import interview_auto_booking as booking
from services import recruitment_mail_agent as agent
# Only what the old parser also had is imported here, so this file runs against
# it and shows which of these cases it booked.
from services.calendar_invite_parser import trusted_interview_result
from tests.test_backend_entailment_clears_stale_review import model_result
from tests.test_interview_auto_booking import install_store_fakes, slot_writer

CANDIDATE = "test.candidate@example.com"
HR = "hr.onboarding@employer.example"
TEAMS_JOIN = "https://teams.microsoft.com/meet/000000000000000?p=synthetic"
TEAMS_BOILERPLATE = (
    "________________ Microsoft Teams meeting Join: " + TEAMS_JOIN
    + " Meeting ID: 000 000 000 000 Passcode: test ________________"
)
FIRST_DAY_NOTE = (
    "Hello Test, I am from the HR Onboarding team of Example Systems. Scheduling time to "
    "connect with you on your first day to enable smooth onboarding and also help should "
    "you have any queries. Look forward to welcoming you aboard! Thanks, HR Team "
)


def exchange_invite(*, summary, description=TEAMS_BOILERPLATE, method="REQUEST",
                    organizer=HR, attendee=CANDIDATE):
    """An Exchange Teams invitation, one attendee, ten minutes on a future day."""
    return "\r\n".join([
        "BEGIN:VCALENDAR", f"METHOD:{method}", "PRODID:Microsoft Exchange Server 2010",
        "VERSION:2.0",
        "BEGIN:VTIMEZONE", "TZID:India Standard Time",
        "BEGIN:STANDARD", "DTSTART:16010101T000000", "TZOFFSETFROM:+0530",
        "TZOFFSETTO:+0530", "END:STANDARD", "END:VTIMEZONE",
        "BEGIN:VEVENT",
        f"ORGANIZER;CN=HR Team:mailto:{organizer}",
        f"ATTENDEE;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE;CN={attendee}:mailto:{attendee}",
        f"DESCRIPTION;LANGUAGE=en-US:{description}",
        "UID:SYNTHETICPOSTSELECTION0000000000000000000000000000000000000001",
        f"SUMMARY;LANGUAGE=en-US:{summary}",
        "DTSTART;TZID=India Standard Time:20991208T124500",
        "DTEND;TZID=India Standard Time:20991208T125500",
        "STATUS:CONFIRMED", "SEQUENCE:0",
        "LOCATION;LANGUAGE=en-US:Microsoft Teams Meeting",
        "END:VEVENT", "END:VCALENDAR", "",
    ])


def mail(*, subject, body=TEAMS_BOILERPLATE, summary=None, description=None, method="REQUEST"):
    """The decoded message and attachments as `process_message` holds them."""
    decoded = {
        "subject": subject, "body": body, "html_body": "",
        "sender_name": "HR Team", "sender_email": HR, "recipient_email": CANDIDATE,
        "message_direction": "INBOUND",
        "authentication_results": "mx.google.com; spf=pass smtp.mailfrom=employer.example; "
                                  "dkim=pass header.d=employer.example; dmarc=pass header.from=employer.example",
        "provider_message_id": "post-selection-invite", "provider_thread_id": "post-selection-thread",
        "sent_at": datetime(2099, 12, 8, 7, 2, tzinfo=ZoneInfo("UTC")).isoformat(),
    }
    ics = exchange_invite(
        summary=summary or subject,
        description=TEAMS_BOILERPLATE if description is None else description,
        method=method,
    )
    return decoded, [{"filename": "invite.ics", "mime_type": "text/calendar", "text": ics}]


WELCOME = dict(subject="Welcome To Example Systems HR Connect - Test Candidate",
               body=FIRST_DAY_NOTE + TEAMS_BOILERPLATE,
               description=FIRST_DAY_NOTE + TEAMS_BOILERPLATE)
OFFER_GUIDANCE = dict(subject="Test - Offer Acceptance Guidance")
BGV_CALL = dict(subject="BGV Verification | Test Candidate | QA Automation | Example Systems",
                body="Hi Test, Kindly join the document verification call as discussed. " + TEAMS_BOILERPLATE)
EMPLOYMENT_CHECK = dict(subject="Online PF passbook validation - EXAMPLE-01 - Test Candidate - "
                                "Previous Employment Verification 1")


class TestTheFourInvitationsThatWereBooked:
    @pytest.mark.parametrize("case", [WELCOME, OFFER_GUIDANCE, BGV_CALL, EMPLOYMENT_CHECK],
                             ids=["first-day onboarding", "offer acceptance", "BGV call", "PF verification"])
    def test_none_is_an_interview(self, case):
        assert trusted_interview_result(*mail(**case)) is None

    def test_a_first_day_call_is_refused_on_its_note_even_under_a_plain_title(self):
        # "HR Connect - <name>" alone could be anything; the note says whose first day it is.
        case = dict(WELCOME, subject="HR Connect - Test Candidate")
        assert trusted_interview_result(*mail(**case)) is None

    def test_cancelling_one_is_not_an_interview_cancellation_either(self):
        decoded, safe = mail(**OFFER_GUIDANCE, method="CANCEL")
        assert trusted_interview_result(decoded, safe) is None


class TestTheEntryPointNoLongerBooksIt:
    """`process_message`, with the model answering as it did in production."""

    def _process(self, monkeypatch, case):
        monkeypatch.setenv("AI_INTERVIEW_AUTO_BOOKING_ENABLED", "true")
        install_store_fakes(monkeypatch)
        writes = []
        monkeypatch.setattr(booking.candidate_store, "assign_interview_slot", slot_writer("slot", capture=writes))
        # The relevance gate: onboarding *is* the candidate's hiring process.
        relevance = {"decision": "ESTABLISHED", "message_kind": "RECIPIENT_HIRING_PROCESS", "confidence": 100,
                     "evidence": [{"source": "EMAIL_BODY", "text": "Look forward to welcoming you aboard!"}],
                     "reason": "The email mentions onboarding, indicating an established hiring process."}
        monkeypatch.setattr(agent, "chat_structured", lambda **kw: SimpleNamespace(
            content=json.dumps(deepcopy(relevance)), model="replay", duration_ms=1))
        # What the whole-mail reading makes of it once the invite is not taken as a round.
        reading = model_result("POST_SELECTION_ONBOARDING", requires_review=False, risk_flags=[])
        reading.update(interview={key: None for key in reading["interview"]},
                       evidence=[{"source": "EMAIL_BODY", "meaning": "POST_SELECTION_ONBOARDING",
                                  "text": "Scheduling time to connect with you on your first day"}])
        analysed = []
        monkeypatch.setattr(agent, "analyze", lambda decoded, attachments: (
            analysed.append(decoded["subject"]) or deepcopy(reading), "replay", 1))
        monkeypatch.setattr(agent, "_publish", lambda *a, **kw: None)
        monkeypatch.setattr(agent.store, "insert_message", lambda *a: ({"id": "mail-row"}, True))
        for name in ("is_duplicate_content", "is_duplicate_offer_attachment", "is_duplicate_thread_status"):
            monkeypatch.setattr(agent.store, name, lambda *a, **k: False)
        self.statuses = []
        monkeypatch.setattr(agent.store, "mark_message_status",
                            lambda row_id, status, **kw: self.statuses.append((status, kw.get("reason"))))
        monkeypatch.setattr(agent.store, "save_attachment", lambda mid, attachment: attachment)
        monkeypatch.setattr(agent.store, "record_analysis", lambda *a, **kw: {})
        monkeypatch.setattr(agent.store, "create_event", lambda cid, mid, value, **kw: {
            "id": "event", "mailbox_message_id": mid, "candidate_id": cid,
            "classification": value["classification"], "notification": {"id": "n1"}})
        monkeypatch.setattr("services.recruitment_notifications.notify_detection", lambda *a: None)
        decoded, safe = mail(**case)
        mailbox = {"id": "mb1", "candidate_id": "c1", "email_address": CANDIDATE}
        event = agent.process_message(mailbox, decoded, safe)
        return event, writes, analysed

    @pytest.mark.parametrize("case", [WELCOME, OFFER_GUIDANCE, BGV_CALL, EMPLOYMENT_CHECK],
                             ids=["first-day onboarding", "offer acceptance", "BGV call", "PF verification"])
    def test_no_slot_is_written_and_the_mail_is_read_as_a_whole(self, monkeypatch, case):
        event, writes, analysed = self._process(monkeypatch, case)
        assert writes == []
        # It leaves the calendar shortcut for the ordinary whole-mail reading,
        # which validates the model's answer against the mail as for any other.
        assert analysed == [case["subject"]]
        assert not any(str(status).startswith("INTERVIEW") for status, _reason in self.statuses)
        if event is not None:
            assert not str(event.get("classification") or "").startswith("interview")
            assert (event.get("auto_booking") or {}).get("automation_state") != "AUTO_BOOKED"

    def test_a_real_invitation_on_the_same_path_still_books(self, monkeypatch):
        event, writes, analysed = self._process(monkeypatch, dict(subject="Screening call with Test Candidate"))
        assert analysed == []
        assert len(writes) == 1
        assert (writes[0]["date"], writes[0]["time"], writes[0]["time_end"]) == ("2099-12-08", "12:45", "12:55")


class TestNothingThatBookedBeforeStopsBooking:
    @pytest.mark.parametrize("subject", [
        "Screening call with Test Candidate",
        "HR Discussion : Test Candidate : Data Engineer L2",
        "Technical Discussion || Test || Java React Full stack Developer",
        "Test Candidate-TR1",
        "Example Systems",
        # A role named after the activity is a job, not the activity.
        "Onboarding Specialist - Test Candidate",
        "Customer Onboarding Analyst | Test Candidate",
        "Background Verification Executive - Test Candidate",
    ])
    def test_role_and_name_titled_invitations(self, subject):
        result = trusted_interview_result(*mail(subject=subject))
        assert result is not None and result["classification"] == "interview_confirmed"

    @pytest.mark.parametrize("body", [
        "Hi, Please find the link below for joining the discussion. " + TEAMS_BOILERPLATE,
        TEAMS_BOILERPLATE + " For organizers: Meeting options Joining video calls made simpler "
                            "with One Touch Join.",
        "The role includes onboarding new clients and documentation. " + TEAMS_BOILERPLATE,
    ])
    def test_ordinary_words_in_the_note_do_not_refuse(self, body):
        result = trusted_interview_result(*mail(subject="Connect - Test", body=body, description=body))
        assert result is not None and result["classification"] == "interview_confirmed"

    def test_the_interview_word_still_accepts_on_its_own(self):
        result = trusted_interview_result(*mail(subject="Interview - Offer Letter Team - Test Candidate"))
        assert result is not None and result["classification"] == "interview_confirmed"


@pytest.mark.parametrize("titles,texts,expected", [
    (("Welcome To Example HR Connect",), (), True),
    (("Induction programme - Test",), (), True),
    (("Pre-joining formalities",), (), True),
    (("Joining formalities call",), (), True),
    (("Offer discussion | Test",), (), True),
    (("Document verification - Test",), (), True),
    (("New joiner orientation",), (), True),
    (("HR Connect - Test",), ("Please complete your onboarding documents before the call.",), True),
    (("Welcome call",), (), True),
    (("Java Developer - Immediate Joining",), (), False),
    (("Onboarding Specialists - Test",), (), False),
    (("Connect - Test",), ("Kindly confirm by joining the call on time.",), False),
])
def test_what_names_a_post_selection_meeting(titles, texts, expected):
    from services.calendar_invite_parser import names_a_post_selection_meeting

    assert names_a_post_selection_meeting(titles, texts) is expected

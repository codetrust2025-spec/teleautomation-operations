"""An auto-booked interview records the company its own invitation proves (21 Dec 2026).

A trusted calendar invitation is booked without the model, and that path named
no company at all: nearly every auto-booked interview reached Daily Ops as
"Company not specified", though the event's title, the mail or the sender's
verified domain said who it was with. These tests drive the real path -- the
calendar reader, then `execute_auto_booking` -- and read what is stored.

Every mail here is invented. Kforce (a recruiting agency) and iOPEX
Technologies (an employer) are named because the rule must get both right.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from core.company_directory import recruiter_named
from core.mail_alert_company import Evidence, company_finding, verified_sender_domain
from services import assessment_auto_booking, interview_auto_booking as booking
from services.calendar_invite_parser import FREE_MAIL_DOMAINS, trusted_interview_result
from tests.test_interview_auto_booking import install_store_fakes, result, slot_writer

CANDIDATE = "candidate@test.invalid"


def invitation(title, sender, *, body="Please join on time.", subject=None, organizer=None, sender_name="Meera Shah"):
    """An authenticated calendar invitation, as Gmail delivers it: (message, attachments)."""
    organizer = organizer or sender
    domain = sender.split("@")[1]
    start = (datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=3)).replace(hour=15, minute=0, second=0, microsecond=0)
    ics = "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "METHOD:REQUEST", "BEGIN:VEVENT", "UID:invented-event@example.com", "SEQUENCE:0",
        f"DTSTART;TZID=Asia/Kolkata:{start:%Y%m%dT%H%M%S}", f"DTEND;TZID=Asia/Kolkata:{start + timedelta(hours=1):%Y%m%dT%H%M%S}",
        f"SUMMARY:{title}", f"ORGANIZER;CN={sender_name}:mailto:{organizer}", f"ATTENDEE;CN=Guest:mailto:{CANDIDATE}",
        f"ATTENDEE;CN=Host:mailto:{organizer}", "DESCRIPTION:Join https://meet.google.com/tst-fake-mtg",
        "END:VEVENT", "END:VCALENDAR", ""])
    message = {
        "provider_message_id": "gm1", "provider_thread_id": "gt1", "sender_name": sender_name, "sender_email": sender,
        "recipient_email": CANDIDATE, "body": body,
        "subject": subject or f"Invitation: {title} @ Mon {start:%b %d, %Y} 3pm - 4pm (IST) ({CANDIDATE})",
        "authentication_results": f"mx.google.com; spf=pass smtp.mailfrom={domain}; dmarc=pass header.from={domain}",
        "received_spf": f"pass (google.com: domain of {sender} designates 203.0.113.4)",
    }
    return message, [{"filename": "invite.ics", "mime_type": "text/calendar", "text": ics}]


@pytest.fixture
def book(monkeypatch):
    """Invitation in, stored `interview_company` out."""
    monkeypatch.setenv("AI_INTERVIEW_AUTO_BOOKING_ENABLED", "true")

    def run(message, attachments):
        install_store_fakes(monkeypatch)
        written = []
        monkeypatch.setattr(booking.candidate_store, "assign_interview_slot", slot_writer("slot1", capture=written))
        reading = trusted_interview_result(message, attachments)
        assert reading and reading["classification"] == "interview_confirmed", "the calendar reader takes this mail, not the model"
        outcome = booking.execute_auto_booking(
            mailbox={"id": "mb1", "candidate_id": "c1", "email_address": CANDIDATE}, message=message,
            event={"mailbox_message_id": "mm1", "notification": {"id": "n1", "email_analysis_id": "ma1"}},
            result=reading, correlation_id="corr1")
        assert outcome["status"] == "Auto Booked", outcome
        return written[0]["interview_company"]

    return run


@pytest.mark.parametrize(("why", "title", "sender", "extra", "expected"), [
    # The employer's own invitation
    ("the title names it and its domain agrees", "iOPEX Technologies | L1 Interview | Java Developer", "hr@iopex.com", {}, "iOPEX Technologies"),
    ("only its domain names it: iOPEX", "L1 Interview", "hr@iopex.com", {}, "iOPEX Technologies"),
    ("only the footer names it", "L1 Interview", "hr@fabrikam.com",
     {"body": "Regards,\nMeera Shah\nFabrikam Technologies\nThis mail is confidential."}, "Fabrikam Technologies"),
    ("only its domain names it", "Technical Interview - Round 1", "meera.shah@capgemini.com", {}, "Capgemini"),
    ("a subsidiary mail host", "Technical Interview", "meera@in.capgemini.com", {}, "Capgemini"),
    ("a small employer writes its own name", "L1 Interview - Data Engineer", "careers@tailspin-toys.com",
     {"body": "Tailspin Toys Private Limited is an equal opportunity employer."}, "Tailspin Toys Private Limited"),
    ("a customer's name in the title is not the employer", "KPMG L1 Interview for Wipro account", "hr@kpmg.com", {}, "KPMG"),
    ("nor when the title names only the customer", "L1 Interview | Citi", "hr@altimetrik.com", {}, "Altimetrik"),
    # A scheduling platform carries it: the organiser is who sent it
    ("relayed by a platform", "Technical Interview", "noreply@zohocalendar.com", {"organizer": "meera@virtusa.com"}, "Virtusa"),
    # A recruiting agency names its client
    ("the agency's title ends with the client", "Kforce Discussion - Java Developer Interview - JP Morgan Chase", "meera@kforce.com", {}, "JPMorgan Chase"),
    ("the agency's body states the client", "Interview - Java Developer", "meera@kforce.co.in",
     {"body": "I am writing on behalf of Northwind Traders, for the Java role."}, "Northwind Traders"),
    ("the agency quotes the client", "Interview - Java Developer", "meera@kforce.com",
     {"body": "Your interview with “Fabrikam Realty” is scheduled for Monday."}, "Fabrikam Realty"),
    ("the client's line runs on into the next", "JD and invite", "meera@tailspin-toys.com",
     {"body": "Interview details. Payroll: Tailspin Toys Client: NTT Data Java Developer - 3 years"}, "NTT DATA"),
    # The agency names nobody: no company, never the agency
    ("the agency names no client", "Interview - Java Developer", "meera@kforce.co.in", {"body": "Regards,\nMeera Shah\nKforce India"}, ""),
    ("the agency only names itself", "Kforce | Java Developer Interview", "meera@kforce.com", {}, ""),
    ("an agency nobody listed says it has a client", "Client Interview", "meera@tailspin-toys.com",
     {"body": "Our client will join. Regards, Tailspin Toys"}, ""),
    # Nothing is spelled out of a domain or a skill
    ("an unknown domain and no name anywhere", "Technical Interview", "meera@tailspin-toys.com", {}, ""),
    ("a skill that is also a company", "L1 Interview | ServiceNow", "meera@tailspin-toys.com", {}, ""),
    ("a personal mailbox", "L1 Interview | Java Developer", f"meera@{sorted(FREE_MAIL_DOMAINS)[0]}", {}, ""),
])
def test_an_invitation_books_the_company_it_proves(book, why, title, sender, extra, expected):
    assert book(*invitation(title, sender, **extra)) == expected, why


def test_another_companys_guest_means_the_sender_may_only_be_placing(book):
    """Tailspin Toys invites someone from Fabrikam: whose interview it is, only a person can say."""
    message, attachments = invitation("Interview Discussion", "meera@tailspin-toys.com", body="Tailspin Toys is inviting you.")
    guests = [{**attachments[0], "text": attachments[0]["text"].replace(
        "DESCRIPTION:", "ATTENDEE;CN=Panel:mailto:ravi@fabrikam.com\r\nDESCRIPTION:")}]
    assert book(message, attachments) == "Tailspin Toys"
    assert book(message, guests) == ""
    finding = company_finding(trusted_interview_result(message, guests), message)
    assert finding["reason"] == "people from another company are invited too (fabrikam.com)"
    # The same, from Google's own list of guests, for a mail read before the reader kept them.
    listed = {**message, "body": "Tailspin Toys is inviting you. Guests meera@tailspin-toys.com ravi@fabrikam.com View all guest info"}
    assert company_finding(trusted_interview_result(message, attachments), listed)["company"] == ""


def test_a_sender_known_to_place_people_is_never_the_employer(book, monkeypatch):
    """One of its mails wrote for a client, so its next bare invitation names nobody."""
    import core.interview_company_review as review

    monkeypatch.setattr(review, "known_companies", lambda: Evidence(
        [("hr@tailspin-toys.com", "Tailspin Toys"), ("hr@tailspin-toys.com", "Fabrikam")], agencies={"tailspin-toys.com"}))
    assert book(*invitation("Screening call", "meera@tailspin-toys.com", body="Regards, Tailspin Toys")) == ""
    # A client it was once booked for is still a company a title may name.
    assert book(*invitation("Screening call | Fabrikam", "meera@tailspin-toys.com")) == "Fabrikam"


def test_a_sender_the_team_already_knows_is_named_without_asking_again(book, monkeypatch):
    """A person's earlier answer in AI Mail Review, or an alert that named it, is evidence for its domain."""
    import core.interview_company_review as review

    monkeypatch.setattr(review, "known_companies", lambda: Evidence([("reviewed@tailspin-toys.com", "Tailspin Toys")]))
    assert book(*invitation("Technical Interview", "meera@tailspin-toys.com")) == "Tailspin Toys"


def test_an_unverified_sender_proves_nothing_by_its_domain():
    """The From line is only a claim until Gmail's checks pass for that domain."""
    message = {"sender_email": "hr@capgemini.com", "subject": "Technical Interview", "body": "See you.",
               "authentication_results": "mx.google.com; spf=fail; dkim=fail; dmarc=fail header.from=capgemini.com"}
    assert verified_sender_domain({}, message) == ""
    finding = company_finding({}, message)
    assert finding["company"] == "" and finding["reason"] == "the sender could not be verified and the email names no company"
    passed = {**message, "authentication_results": "mx.google.com; dkim=pass header.d=capgemini.com; dmarc=pass header.from=capgemini.com"}
    assert company_finding({}, passed)["company"] == "Capgemini"


def test_an_unresolved_finding_says_who_wrote_and_where_to_look():
    message, attachments = invitation("Kforce _ Java Developer Interview _ Fabrikam Realty", "meera@kforce.com")
    finding = company_finding(trusted_interview_result(message, attachments), message)
    assert (finding["company"], finding["recruiter"]) == ("", "Kforce")
    assert finding["reason"] == "sent by Kforce, a recruiting agency, which does not name its client"
    assert finding["suggestions"] == ["Fabrikam Realty"], "a hint for the person, never stored on its own"


def test_a_hint_never_names_the_candidate():
    """"Priya/Asha" beside an agency's name is two people, not its client."""
    reading = {**result(), "company": {}, "candidate": {"name": "Asha Sample"}}
    message = {"subject": "Screening - Priya/Asha - Data Science - Kforce", "sender_email": "meera@kforce.com", "body": "See you."}
    assert company_finding(reading, message)["suggestions"] == []
    message["subject"] = "Screening - Priya/Asha - Data Engineer - Fabrikam Realty"
    assert company_finding(reading, message)["suggestions"] == ["Fabrikam Realty"]


@pytest.mark.parametrize(("written", "agency"), [
    ("InsightGlobalStaffing Solutions (IG)", "Insight Global"), ("Insight  Global India Pvt Ltd", "Insight Global"),
    ("Hays", "Hays"), ("Haystack Labs", ""), ("Mastechno Systems", ""), ("Insight Partners", ""),
])
def test_an_agency_is_known_however_its_name_is_run_together(written, agency):
    assert recruiter_named(written) == agency


def test_two_companies_in_one_title_are_left_to_a_person():
    message, attachments = invitation("Interview | Wipro | Infosys", "meera@tailspin-toys.com")
    finding = company_finding(trusted_interview_result(message, attachments), message)
    assert finding["company"] == "" and sorted(finding["suggestions"]) == ["Infosys", "Wipro"]


def test_the_model_naming_the_agency_does_not_make_it_the_employer():
    reading = {**result(), "company": {"name": "Kforce"}}
    assert company_finding(reading, {"subject": "Interview", "body": "Join us.", "sender_email": "m@kforce.com"})["company"] == ""


@pytest.mark.parametrize(("read", "message", "expected"), [
    # The model read the agency's signature; the title names whom it screens for.
    ("Tailspin Toys Pvt Ltd", {"subject": "Screening call - Java Developer - PwC", "sender_email": "m@tailspin-toys.com"}, "PwC"),
    ("Tailspin Toys Pvt Ltd", {"subject": "Client interview", "sender_email": "m@tailspin-toys.com"}, ""),
    ("Tailspin Toys Pvt Ltd", {"subject": "L1 Interview", "sender_email": "m@tailspin-toys.com"}, "Tailspin Toys Pvt Ltd"),
    # Read off a Teams link, or off the role.
    ("Microsoft", {"subject": "L1 Interview", "sender_email": "m@fabrikam.com", "body": "Microsoft Teams meeting"}, ""),
    ("ServiceNow", {"subject": "L1 Interview", "sender_email": "m@fabrikam.com"}, ""),
])
def test_what_the_model_read_is_weighed_not_copied(read, message, expected):
    assert company_finding({**result(), "company": {"name": read}}, message)["company"] == expected


def test_an_html_only_mail_is_read_as_its_words():
    message, attachments = invitation("L1 Interview", "hr@iopex.com", body="")
    message["html_body"] = "<style>.x{}</style><p>Regards,</p><p>iOPEX&nbsp;<b>Technologies</b></p>"
    assert company_finding(trusted_interview_result(message, attachments), message)["company"] == "iOPEX Technologies"


def _reschedule(monkeypatch, company):
    monkeypatch.setenv("AI_INTERVIEW_AUTO_BOOKING_ENABLED", "true")
    old = {"id": "slot1", "name": "Rahul", "slot_confirmed": True, "date": "2026-07-19", "time": "14:00",
           "interview_company": "Contoso Bank"}
    install_store_fakes(monkeypatch, rows=[old])
    written = []
    monkeypatch.setattr(booking.candidate_store, "update_interview_slot", slot_writer("slot1", capture=written))
    outcome = booking.execute_auto_booking(
        mailbox={"id": "mb1", "candidate_id": "c1", "email_address": CANDIDATE},
        message={"provider_message_id": "gm1", "provider_thread_id": "gt1"},
        event={"mailbox_message_id": "mm1", "notification": {"id": "n1", "email_analysis_id": "ma1"}},
        result={**result("interview_rescheduled"), "company": {"name": company}}, correlation_id="corr1")
    assert outcome["status"] == "Rescheduled"
    return written[0]


def test_moving_an_interview_does_not_erase_its_company(monkeypatch):
    """The revised mail says less than the first did: the recorded company stays."""
    assert "interview_company" not in _reschedule(monkeypatch, None)


def test_moving_an_interview_records_a_company_the_new_mail_proves(monkeypatch):
    assert _reschedule(monkeypatch, "Capgemini")["interview_company"] == "Capgemini"


def test_an_assessment_does_not_record_a_name_spelled_from_a_domain(monkeypatch):
    """"glider.ai" once became the company "Glider"."""
    message = {"sender_email": "assistant@glider.ai", "subject": "Invitation for assessment", "body": "Automation test."}
    assert assessment_auto_booking._hiring_company({"company": {"name": None}}, message) == ""
    assert assessment_auto_booking._hiring_company({"company": {"name": "Contoso Bank"}}, message) == "Contoso Bank"
    # The key that tells one assessment from another is unchanged.
    assert assessment_auto_booking._company({"company": {"name": None}}, message) == "Glider"


def test_a_resolver_fault_never_costs_the_booking(monkeypatch, caplog):
    import core.interview_company_review as review

    monkeypatch.setattr(review, "known_companies", lambda: (_ for _ in ()).throw(RuntimeError("storage")))
    assert booking._company_from_evidence(result(), {"subject": "Interview"}) == ""

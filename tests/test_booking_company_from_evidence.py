"""The company a new booking records comes from its own mail, never a guess (8 Dec 2026).

A booking used to store only the company the model read, and nothing when it
read none, so Daily Ops showed a blank for interviews whose mail named the
employer plainly. It also stored the agency or background-check vendor that
wrote, when the model named that. Now the booking records the client an agency
states it writes for, else the model's reading when it can be a company, else
what the mail itself proves (`core.mail_alert_company.company_finding`; the
calendar and sender-domain cases are in `test_interview_company_evidence.py`),
else nothing -- and Daily Ops shows "Company not specified".
"""
from __future__ import annotations

import pytest

from core.mail_alert_company import booking_company
from services import interview_auto_booking as booking
from tests.test_interview_auto_booking import install_store_fakes, result, slot_writer


def _reading(company):
    value = result()
    value["company"] = {"name": company} if company is not None else {}
    value["candidate"] = {"email": "candidate@test.invalid", "name": "Asha Rao"}
    return value


@pytest.mark.parametrize(("company", "message", "expected"), [
    # The model named it and it can be a company.
    ("Capgemini", {"subject": "Interview Scheduled", "body_text": "Technical interview."}, ("Capgemini", "invite")),
    # An agency writes on behalf of its client: the client is the employer.
    ("TalentBridge Staffing", {"subject": "Interview Scheduled",
                               "body_text": "We are writing on behalf of Infosys, for the Java Developer role."},
     ("Infosys", "stated client")),
    ("TalentBridge Staffing", {"subject": "L1 Interview", "body_text": "Client: Deloitte\nRole: Data Engineer"},
     ("Deloitte", "stated client")),
    # The model named nothing; the subject names the employer and the sender's own domain agrees.
    (None, {"subject": "Interview with Brillio for Data Engineer", "body_text": "See you there.",
            "sender_email": "talent@brillio.com"}, ("Brillio", "subject")),
    # The model named an interview platform, a placeholder or the candidate: no company.
    ("HirePro", {"subject": "Interview", "body_text": "Join the HirePro link."}, ("", "")),
    ("Not specified", {"subject": "Interview", "body_text": ""}, ("", "")),
    ("Asha Rao", {"subject": "Interview", "body_text": ""}, ("", "")),
    # A background-check vendor checks for an employer; it is never one.
    ("Digiverifier", {"subject": "Interview", "body_text": ""}, ("", "")),
    # A name the mail states but nothing corroborates is not stored.
    (None, {"subject": "Interview with Fabrikam for Data Engineer", "body_text": "",
            "sender_email": "recruiter@example.com"}, ("", "")),
    # Unless it is an employer everyone knows by that name (`core.company_directory`).
    (None, {"subject": "Interview with Brillio for Data Engineer", "body_text": "",
            "sender_email": "recruiter@example.com"}, ("Brillio", "subject")),
])
def test_booking_company_comes_from_evidence(company, message, expected):
    assert booking_company(_reading(company), message) == expected


def test_a_new_booking_stores_the_evidenced_employer(monkeypatch):
    """Through the real entry point: the agency's client is what Daily Ops gets."""
    monkeypatch.setenv("AI_INTERVIEW_AUTO_BOOKING_ENABLED", "true")
    install_store_fakes(monkeypatch)
    written = []
    monkeypatch.setattr(booking.candidate_store, "assign_interview_slot", slot_writer("slot1", capture=written))
    value = _reading("TalentBridge Staffing")
    value["candidate"] = {"email": "candidate@test.invalid"}
    outcome = booking.execute_auto_booking(
        mailbox={"id": "mb1", "candidate_id": "c1", "email_address": "candidate@test.invalid"},
        message={"provider_message_id": "gm1", "provider_thread_id": "gt1", "subject": "Interview Scheduled",
                 "body_text": "We are writing on behalf of Infosys, for the Java Developer role. Interview at 3 PM IST."},
        event={"mailbox_message_id": "mm1", "notification": {"id": "n1", "email_analysis_id": "ma1"}},
        result=value, correlation_id="corr1",
    )
    assert outcome["status"] == "Auto Booked"
    assert written[0]["interview_company"] == "Infosys"


def test_no_evidence_stores_no_company(monkeypatch):
    monkeypatch.setenv("AI_INTERVIEW_AUTO_BOOKING_ENABLED", "true")
    install_store_fakes(monkeypatch)
    written = []
    monkeypatch.setattr(booking.candidate_store, "assign_interview_slot", slot_writer("slot1", capture=written))
    value = _reading("Not visible")
    value["candidate"] = {"email": "candidate@test.invalid"}
    outcome = booking.execute_auto_booking(
        mailbox={"id": "mb1", "candidate_id": "c1", "email_address": "candidate@test.invalid"},
        message={"provider_message_id": "gm1", "provider_thread_id": "gt1", "subject": "Interview Scheduled",
                 "body_text": "Your interview is at 3 PM IST."},
        event={"mailbox_message_id": "mm1", "notification": {"id": "n1", "email_analysis_id": "ma1"}},
        result=value, correlation_id="corr1",
    )
    assert outcome["status"] == "Auto Booked"
    assert written[0]["interview_company"] == ""

"""The booking audit proposes, from the original email, what the new rules would change -- and writes nothing."""
from __future__ import annotations

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "audit_bookings", Path(__file__).resolve().parents[1] / "scripts" / "audit_bookings_against_evidence.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def _src(subject, body, *, company=None, quotes=(), sender="hr@example.com"):
    reading = {"classification": "interview_confirmed",
               "evidence": [{"text": quote} for quote in quotes],
               "company": {"name": company} if company else {}}
    return {"message": {"subject": subject, "body_text": body, "sender_email": sender, "sent_at": ""},
            "reading": reading, "analysis": {}}


def _row(**extra):
    return {"id": "b1", "name": "Asha Rao", "date": "2026-12-08", "time": "12:45", "time_end": "12:55",
            "interview_company": "", "interview_round": "", **extra}


def test_an_onboarding_booking_is_proposed_for_release():
    found = audit._findings(_row(), _src("Laptop collection", "Collect your laptop at the reception at 12:45 PM."))
    assert found["false_positive"]["purpose"] == "laptop or asset collection"
    assert "release" in found["false_positive"]["proposal"]


def test_a_real_interview_gets_its_company_and_round_proposed_from_the_email():
    found = audit._findings(
        _row(), _src("Round 1 Interview - Java Developer", "We are writing on behalf of Infosys, for the role."))
    assert "false_positive" not in found
    assert found["company"] == {"stored": "", "proposed": "Infosys", "evidence": "stated client"}
    assert found["round"]["proposed"] == "L1"


def test_nothing_proven_is_reported_as_not_specified_never_guessed():
    found = audit._findings(_row(), _src("Interview", "Your interview is at 12:45 PM IST."))
    assert found["company"]["proposed"] == ""
    assert "round" not in found


def test_a_correct_booking_has_no_findings():
    found = audit._findings(_row(interview_company="Infosys", interview_round="L1"),
                            _src("L1 Interview | Infosys", "Technical interview.", company="Infosys"))
    assert found == {}

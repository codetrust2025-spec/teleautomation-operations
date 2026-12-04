"""No resume, no status change (owner, 29 Nov).

Daily Ops holds a Profile service interview's status until the candidate has a
resume stored -- the same rule as Pending Works' Missing Resume: one resume per
person, counted across every slot row, Round-wise bookings exempt. The resume
is uploaded from the slot editor through the candidate's own resume route, so
it lands in the candidate data and clears the Pending Works task too.

Drives the real attendance and resume routes and the real store; only access
checks are replaced. Names are invented.
"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import candidates as route
from core import dashboard_access
from features import candidate_store as cs

MESSAGE = "Resume is missing. Upload the resume before changing the status."
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def booking(cid, **over):
    base = {
        "id": cid, "name": "Ravi Fakename", "phone": "9000000801",
        "service_type": "profile_service", "stage": "in_progress", "slot_confirmed": True,
        "date": "2026-11-10", "time": "12:30", "time_end": "13:00", "interview_round": "L1",
        "interview_attendee": "Bhavana", "technology": "React JS", "reference": "Referrer One",
        "logged_date": "2026-11-01", "created_at": "2026-11-01T10:00:00+00:00",
    }
    base.update(over)
    return base


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_FILE", str(tmp_path / "candidates.json"))
    monkeypatch.setattr(cs, "RESUMES_DIR", str(tmp_path / "resumes"))
    monkeypatch.setattr(cs, "_load_cache", None, raising=False)
    monkeypatch.setattr(cs, "_load_cache_at", 0.0, raising=False)
    monkeypatch.setattr(cs, "reconcile_resume_metadata", lambda: 0)
    monkeypatch.setattr("core.db.connection.use_postgres", lambda: False)
    monkeypatch.setattr(dashboard_access, "assert_candidate_row_access", lambda request, row: None)
    monkeypatch.setattr(dashboard_access, "operator_profile", lambda request: {"role": "admin", "username": "admin1"})
    monkeypatch.setattr(route, "_ops_by", lambda request: "admin1")
    app = FastAPI()
    app.include_router(route.router)
    return TestClient(app)


def seed(rows):
    with open(cs._FILE, "w", encoding="utf-8") as handle:
        json.dump({"candidates": rows, "updated_at": None}, handle)
    cs._load_cache = None


def stored(cid):
    cs._load_cache = None
    return next(r for r in cs._load(force=True)["candidates"] if r["id"] == cid)


def mark(client, cid, **body):
    return client.post(f"/candidates/{cid}/interview-attendance", json=body).json()


def upload_resume(client, cid):
    return client.post(
        f"/candidates/{cid}/resumes",
        files={"file": ("Ravi_Resume.docx", b"PK resume bytes", DOCX)},
    ).json()


def roster_flag(cid):
    rows = cs.daily_interview_roster("2026-11-10")["interviews"]
    return next(r for r in rows if r["id"] == cid)["resume_missing"]


@pytest.mark.parametrize("status", ["attended", "not_attended", "rescheduled", "cancelled", "technical_issue"])
def test_a_profile_interview_without_a_resume_keeps_its_status(client, status):
    seed([booking("c1")])
    before = stored("c1")
    out = mark(client, "c1", status=status, remark="note", attendee="Bhavana", feedback="good")
    assert out == {"status": "error", "code": "resume_missing", "message": MESSAGE}
    assert stored("c1") == before


def test_uploading_the_resume_from_the_slot_releases_the_status(client):
    seed([booking("c1")])
    assert roster_flag("c1") is True
    assert mark(client, "c1", status="attended", remark="x", attendee="Bhavana", feedback="good")["code"] == "resume_missing"

    assert upload_resume(client, "c1")["status"] == "ok"

    # The resume is the candidate's: Daily Ops and Pending Works both see it.
    assert roster_flag("c1") is False
    assert not [w for w in cs.pending_works(month="all")["works"]
                if w.get("kind") == "missing_resume" and w.get("candidate_id") == "c1"]
    assert mark(client, "c1", status="attended", remark="x", attendee="Bhavana", feedback="good")["status"] == "ok"
    assert stored("c1")["interview_attendance_status"] == "attended"


def test_a_resume_on_another_slot_of_the_same_person_counts(client):
    seed([booking("c1"), booking("c2", date="2026-11-08")])
    assert upload_resume(client, "c2")["status"] == "ok"
    assert roster_flag("c1") is False
    assert mark(client, "c1", status="attended", remark="x", attendee="Bhavana", feedback="good")["status"] == "ok"


def test_a_round_wise_booking_needs_no_resume(client):
    seed([booking("r1", service_type="round_wise", name="Client Fakename", phone="9000000802")])
    assert roster_flag("r1") is False
    assert mark(client, "r1", status="attended", remark="x", attendee="Bhavana", feedback="good")["status"] == "ok"


def test_a_note_alone_still_saves_without_a_resume(client):
    seed([booking("c1", interview_attendance_status="attended", interview_feedback="good")])
    out = mark(client, "c1", status="attended", remark="a corrected note")
    assert out["status"] == "ok"
    assert stored("c1")["interview_attendance_remark"] == "a corrected note"

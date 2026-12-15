"""Add / Edit candidate records the Technical Designation chosen in the form.

Through the real POST and PATCH routes and the real candidate store:

    - a new candidate's designation, stack and skills are recorded, provisional;
    - every operator may choose them; only an administrator verifies, and only
      an administrator changes a verified record (a handler's change is refused
      beside the saved candidate, never half-applied);
    - re-sending what the record already shows changes nothing, so a verified
      record saved unchanged stays verified -- also on a profile candidate's
      later slot, which shows the person's classification from another row;
    - an unknown designation stops the save before anything is written;
    - the technology as entered is kept as it was.

Names and numbers are invented (the 90000xxxxx block).
"""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from api.routers import candidates as route
from api.routers import designations
from core import dashboard_access
from features import candidate_classification as cc
from features import candidate_store as cs


def record(cid, name, phone, **over):
    base = {
        "id": cid, "name": name, "phone": phone, "service_type": "profile_service",
        "stage": "in_progress", "task": "in_progress", "slot_confirmed": True,
        "interview_attendee": "Bhavana", "interview_round": "L1", "date": "2026-11-10",
        "time": "15:00", "time_end": "15:30", "expected_payment": 20000, "payment": 0,
        "ctc_percentage": 12, "technology": "React JS", "reference": "Referrer One",
    }
    base.update(over)
    return base


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_FILE", str(tmp_path / "candidates.json"))
    monkeypatch.setattr(cs, "_load_cache", None, raising=False)
    monkeypatch.setattr(cs, "_load_cache_at", 0.0, raising=False)
    monkeypatch.setattr(cs, "reconcile_resume_metadata", lambda: 0)
    monkeypatch.setattr(dashboard_access, "assert_candidate_row_access", lambda request, row: None)
    monkeypatch.setattr(dashboard_access, "prepare_candidate_body", lambda request, body: dict(body))
    monkeypatch.setattr(route, "_viewer_reference", lambda request: None)
    from features import operator_tasks_store

    monkeypatch.setattr(operator_tasks_store, "list_tasks", lambda **kwargs: [])
    monkeypatch.setattr(cc, "_use_postgres", lambda: False)
    cc.set_file_for_tests(str(tmp_path / "classifications.json"))
    role = {"admin": False}
    monkeypatch.setattr(designations, "_can_edit", lambda request: role["admin"])
    monkeypatch.setattr(designations, "_actor", lambda request: "owner" if role["admin"] else "handler")
    yield role
    cc.set_file_for_tests(None)


def seed(rows):
    with open(cs._FILE, "w", encoding="utf-8") as handle:
        json.dump({"candidates": rows, "updated_at": None}, handle)
    cs._load_cache = None


def create(body):
    return asyncio.run(route.candidates_create(None, body))


def save(cid, body):
    return asyncio.run(route.candidates_update(cid, None, body))


FORM = {"designation_id": "react_js_developer", "stack_id": "react", "secondary_skills": ["Redux", "TypeScript"]}


def test_a_new_candidate_records_the_chosen_designation(store):
    seed([])
    result = create({**record("x", "Gita Example", "9000000301"), "id": None, "slot_confirmed": False,
                     "technology": "React.js Developer", "classification": FORM})
    assert result["status"] == "ok", result
    row = result["candidate"]
    assert row["technology"] == "React.js Developer"
    assert row["designation_id"] == "react_js_developer"
    assert row["technology_stack_id"] == "react"
    assert row["classification_status"] == "provisional"
    stored = cc.stored(row["id"])
    assert stored["secondary_skills"] == ["Redux", "TypeScript"]
    assert stored["evidence"] == {"source": "review"}
    assert cc.history(row["id"])[0]["changed_by"] == "handler"


def test_an_unknown_designation_stops_the_save_before_anything_is_written(store):
    seed([record("g1", "Gita Example", "9000000301")])
    result = save("g1", {"stage": "completed", "classification": {"designation_id": "cloud"}})
    assert result["status"] == "error" and "Unknown designation" in result["message"]
    assert cs._load(force=True)["candidates"][0]["stage"] == "in_progress"
    assert cc.stored("g1") is None


def test_a_handler_cannot_change_a_verified_record_but_the_rest_of_the_save_stands(store):
    seed([record("g1", "Gita Example", "9000000301", technology="Java")])
    cc.set_classification("g1", designation_id="java_full_stack_developer", stack_id="java_react_spring_boot",
                          status="verified", evidence={"source": "resume"}, by="owner")
    result = save("g1", {"stage": "completed", "classification": FORM})
    assert result["status"] == "ok"
    assert "only an administrator" in result["classification_error"]
    assert result["candidate"]["stage"] == "completed"
    assert cc.stored("g1")["designation_id"] == "java_full_stack_developer"
    assert cc.stored("g1")["status"] == "verified"
    # The technology as entered is never rewritten by a designation.
    assert cs._load(force=True)["candidates"][0]["technology"] == "Java"

    store["admin"] = True
    result = save("g1", {"classification": FORM})
    assert "classification_error" not in result
    assert cc.stored("g1")["designation_id"] == "react_js_developer"
    # Changed by the form it is provisional again: verifying is a separate decision.
    assert cc.stored("g1")["status"] == "provisional"


def test_saving_what_the_record_shows_changes_nothing(store):
    seed([record("g1", "Gita Example", "9000000301")])
    cc.set_classification("g1", designation_id="react_js_developer", stack_id="react",
                          secondary_skills=["Redux", "TypeScript"], status="verified",
                          evidence={"source": "resume"}, by="owner")
    before = cc.history("g1")
    result = save("g1", {"stage": "completed", "classification": FORM})
    assert "classification_error" not in result
    assert cc.stored("g1")["status"] == "verified"
    assert cc.history("g1") == before


def test_a_later_slot_of_a_verified_profile_candidate_is_not_re_recorded(store):
    """The person's classification is recorded on one slot row; a later slot
    shows it, and saving that slot unchanged must not record a provisional copy
    that would then outrank the verified one."""
    seed([
        record("h1", "Hema Example", "9000000302", date="2026-11-01"),
        record("h2", "Hema Example", "9000000302", date="2026-11-20"),
    ])
    cc.set_classification("h1", designation_id="react_js_developer", stack_id="react",
                          secondary_skills=["Redux", "TypeScript"], status="verified",
                          evidence={"source": "resume"}, by="owner")
    time.sleep(0.05)
    result = save("h2", {"stage": "completed", "classification": FORM})
    assert "classification_error" not in result
    assert cc.stored("h2") is None
    assert result["candidate"]["classification_status"] == "verified"

    # A handler changing it from the later slot is refused like on the first.
    result = save("h2", {"classification": {"designation_id": "angular_developer"}})
    assert "only an administrator" in result["classification_error"]
    assert cc.stored("h2") is None


def test_a_save_without_designation_fields_leaves_the_classification_alone(store):
    seed([record("g1", "Gita Example", "9000000301")])
    result = save("g1", {"stage": "completed"})
    assert result["status"] == "ok" and "classification_error" not in result
    assert cc.stored("g1") is None

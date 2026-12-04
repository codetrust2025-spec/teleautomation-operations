"""A detected offer marks a profile-wise candidate Selected -- by a click, or on its own when enabled.

The mail pipeline already moves candidate_job_status to "Offer Received" and
beyond on its own, but only for high-confidence, validated, monotonic
transitions. The candidate's stage stayed In progress until someone set
Selected by hand, so neither the profile-closure complimentary amounts nor the
placement fee followed.

Placement fees now lists those candidates with one-click Mark Selected, and
AI_OFFER_AUTO_SELECT_ENABLED=true lets detection select them itself. It is off
by default: Selected releases money, so the owner turns it on after checking
the list. Drives the real routes, the real store and finalize_detection; only
the database reads are replaced. Invented names and ids.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from api.routers import candidates as route
from core import dashboard_access
from core import recruitment_mail_store as mail_store
from features import candidate_store as cs
from features import placement_fee as pf


def candidate(cid, **over):
    base = {
        "id": cid, "name": "Ravi Fakename", "phone": "9000000901",
        "service_type": "profile_service", "stage": "in_progress",
        "ctc_percentage": 8.33, "payment": 20000, "expected_payment": 20000,
        "reference": "Referrer One", "date": "2026-11-10",
        "logged_date": "2026-11-01", "created_at": "2026-11-01T10:00:00+00:00",
        "updated_at": "2026-11-01T10:00:00+00:00",
    }
    base.update(over)
    return base


def status(cid, value="Offer Accepted", **over):
    base = {"candidate_id": cid, "status": value, "confidence": 0.96,
            "source_id": "ev1", "updated_at": "2026-11-25 10:00:00+00"}
    base.update(over)
    return base


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "_FILE", str(tmp_path / "candidates.json"))
    monkeypatch.setattr(cs, "_load_cache", None, raising=False)
    monkeypatch.setattr(cs, "_load_cache_at", 0.0, raising=False)
    monkeypatch.setattr(cs, "reconcile_resume_metadata", lambda: 0)
    monkeypatch.setattr("core.db.connection.use_postgres", lambda: False)
    monkeypatch.setattr(dashboard_access, "assert_candidate_row_access", lambda request, row: None)
    monkeypatch.setattr(dashboard_access, "operator_profile", lambda request: {"role": "admin", "username": "u1"})
    monkeypatch.setattr(route, "_ops_by", lambda request: "u1")
    monkeypatch.delenv("AI_OFFER_AUTO_SELECT_ENABLED", raising=False)
    state = {"offers": [], "statuses": []}
    monkeypatch.setattr(pf, "_offers", lambda: list(state["offers"]))
    monkeypatch.setattr(pf, "_offer_stage_rows", lambda: list(state["statuses"]))
    return state


def seed(rows):
    with open(cs._FILE, "w", encoding="utf-8") as handle:
        json.dump({"candidates": rows, "updated_at": None}, handle)
    cs._load_cache = None


def panel():
    out = asyncio.run(route.candidates_placement_fees(None))
    assert out["status"] == "ok", out
    return out


def test_an_offer_the_mail_pipeline_saw_is_listed_until_someone_marks_selected(env):
    seed([candidate("c1")])
    env["statuses"] = [status("c1")]
    out = panel()
    assert out["auto_select"] is False
    [waiting] = out["awaiting_selection"]
    assert waiting["candidate_id"] == "c1" and waiting["mail_status"] == "Offer Accepted"
    assert out["items"] == []                       # not placed yet: no fee

    # Mark Selected is the ordinary candidate update.
    assert asyncio.run(route.candidates_update("c1", None, {"stage": "completed"}))["status"] == "ok"
    out = panel()
    assert out["awaiting_selection"] == []
    [fee] = out["items"]
    assert fee["candidate_id"] == "c1" and fee["selected"] and fee["status"] == "needs_ctc"


def test_only_profile_wise_candidates_still_open_and_offer_stages_are_listed(env):
    seed([
        candidate("c1", stage="completed"),
        candidate("c2", name="Asha Fakename", phone="9000000902", stage="dropped"),
        candidate("c3", name="Round Fakename", phone="9000000903", service_type="round_wise"),
        candidate("c4", name="Mira Fakename", phone="9000000904"),
        candidate("c5", name="Dev Fakename", phone="9000000905"),
    ])
    env["statuses"] = [
        status("c1"), status("c2"), status("c3"),
        status("c4", "Selected"),                   # an employer's selection is not an offer
        status("alias-5", "Joined"),
    ]
    rows = pf.offers_not_selected(ids_for=lambda cid: {cid, "alias-5"} if cid == "c5" else {cid})
    assert [r["candidate_id"] for r in rows] == ["c5"]


def test_selecting_on_an_offer_is_off_unless_switched_on(env, monkeypatch):
    seed([candidate("c1")])
    assert pf.select_on_offer("c1", "Offer Received") is False
    assert cs.get_candidate("c1")["stage"] == "in_progress"

    monkeypatch.setenv("AI_OFFER_AUTO_SELECT_ENABLED", "true")
    assert pf.select_on_offer("c1", "Selected") is False          # not an offer stage
    assert pf.select_on_offer("c1", "Offer Received") is True
    row = cs.get_candidate("c1")
    assert row["stage"] == "completed" and row["closure_date"]
    assert cs.candidate_is_selected(row)
    assert pf.select_on_offer("c1", "Joined") is False            # already Selected


def test_round_wise_and_dropped_candidates_are_never_selected(env, monkeypatch):
    monkeypatch.setenv("AI_OFFER_AUTO_SELECT_ENABLED", "true")
    seed([
        candidate("r1", service_type="round_wise"),
        candidate("d1", name="Asha Fakename", phone="9000000902", stage="dropped"),
    ])
    assert pf.select_on_offer("r1", "Offer Received") is False
    assert pf.select_on_offer("d1", "Offer Received") is False
    assert cs.get_candidate("r1")["stage"] == "in_progress"
    assert cs.get_candidate("d1")["stage"] == "dropped"


def test_a_failure_never_breaks_the_mail_pipeline(env, monkeypatch):
    monkeypatch.setenv("AI_OFFER_AUTO_SELECT_ENABLED", "true")
    seed([candidate("c1")])

    def boom(*args, **kwargs):
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(cs, "update_candidate", boom)
    assert pf.select_on_offer("c1", "Offer Received") is False


class _Cursor:
    description = [type("D", (), {"name": n})() for n in ("id", "candidate_id", "mailbox_message_id", "confidence")]

    def execute(self, *args, **kwargs):
        pass

    def fetchall(self):
        return [("ev1", "c1", "m1", 0.96)]

    def fetchone(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Conn:
    def cursor(self):
        return _Cursor()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.mark.parametrize("enabled,accepted,expected_stage", [
    ("true", True, "completed"),
    ("false", True, "in_progress"),
    ("true", False, "in_progress"),     # a transition the pipeline refused selects nothing
])
def test_detection_selects_only_through_an_accepted_offer_transition(env, monkeypatch, enabled, accepted, expected_stage):
    monkeypatch.setenv("AI_OFFER_AUTO_SELECT_ENABLED", enabled)
    seed([candidate("c1")])

    monkeypatch.setattr(mail_store, "get_connection", lambda: _Conn())
    monkeypatch.setattr(mail_store, "record_analysis", lambda *a, **k: {"id": "an1"})
    monkeypatch.setattr(mail_store, "apply_candidate_job_status", lambda event, classification, status: accepted)
    monkeypatch.setattr(mail_store, "create_monitoring_notification", lambda event, analysis: None)

    event = {"id": "ev1", "candidate_id": "c1", "mailbox_message_id": "m1", "confidence": 0.96}
    result = {"classification": "offer_received", "candidate_status": "Offer Received",
              "validation_status": "AUTO_VALIDATED", "confidence": 0.96}
    out = mail_store.finalize_detection(event, result=result, model="test", duration_ms=1)
    assert out["candidate_status"] == "Offer Received"
    assert cs.get_candidate("c1")["stage"] == expected_stage

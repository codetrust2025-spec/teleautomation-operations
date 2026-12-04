"""Placement fee: % on CTC owed once a candidate is placed.

Owner, 4 Dec 2026: charged on top of the up-front service fee, due as soon as
the offer is confirmed, and the company's alone -- no referrer share. Placed
means Selected (profile-wise, stage Completed) or a VERIFIED offer case.

Drives the real routes (GET /candidates/placement-fees and the candidate
update) over the real JSON store; only access control and the offer-case
query are replaced. Invented names, ids and amounts throughout.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException

from api.routers import candidates as route
from core import dashboard_access
from features import candidate_store as cs
from features import placement_fee as pf


def candidate(cid, **over):
    base = {
        "id": cid, "name": "Ravi Fakename", "phone": "9000000801",
        "service_type": "profile_service", "stage": "completed",
        "ctc_percentage": 8.33, "payment": 20000, "expected_payment": 20000,
        "reference": "Referrer One", "date": "2026-11-10",
        "logged_date": "2026-11-01", "created_at": "2026-11-01T10:00:00+00:00",
        "updated_at": "2026-11-01T10:00:00+00:00",
    }
    base.update(over)
    return base


def offer(candidate_id, ctc, currency="INR", **over):
    base = {
        "candidate_id": candidate_id, "canonical_candidate_id": candidate_id,
        "company_name": "Example Systems", "job_title": "Engineer",
        "offered_ctc": ctc, "currency": currency,
        "offer_date": "2026-11-20", "joining_date": "2026-12-15",
        "verification_status": "VERIFIED",
        "reviewed_at": "2026-11-21 10:00:00+00", "updated_at": "2026-11-21 10:00:00+00",
    }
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
    state = {"role": "admin", "offers": []}
    monkeypatch.setattr(dashboard_access, "operator_profile", lambda request: {"role": state["role"], "username": "u1"})
    monkeypatch.setattr(route, "_ops_by", lambda request: "u1")
    monkeypatch.setattr(pf, "_offers", lambda: list(state["offers"]))
    monkeypatch.setattr(pf, "_offer_stage_rows", lambda: [])
    return state


def seed(rows):
    with open(cs._FILE, "w", encoding="utf-8") as handle:
        json.dump({"candidates": rows, "updated_at": None}, handle)
    cs._load_cache = None


def fees():
    out = asyncio.run(route.candidates_placement_fees(None))
    assert out["status"] == "ok", out
    return out


def update(cid, body):
    return asyncio.run(route.candidates_update(cid, None, body))


@pytest.mark.parametrize("value,currency,expected", [
    (1200000, "INR", 1_200_000),
    ("12,00,000", None, 1_200_000),
    (12, "INR", 1_200_000),          # 12 LPA
    (7.5, "LPA", 750_000),
    (45000, "INR", None),            # a monthly figure, or a typo: not guessed
    (90000, "USD", None),            # another currency: not converted
    (None, "INR", None),
    ("", "INR", None),
    (0, "INR", None),
])
def test_a_yearly_ctc_is_read_in_rupees_or_lakhs_and_never_guessed(value, currency, expected):
    assert pf.annual_ctc_rupees(value, currency) == expected


def test_a_verified_offer_makes_the_fee_due_at_percent_of_ctc_on_top_of_the_service_fee(env):
    seed([candidate("c1")])
    env["offers"] = [offer("c1", 1200000)]
    out = fees()
    [item] = out["items"]
    assert item["status"] == "due"
    assert item["ctc"] == 1_200_000 and item["ctc_source"] == "offer"
    assert item["due"] == 99_960            # 8.33% of ₹12,00,000
    assert item["outstanding"] == 99_960    # the ₹20,000 service fee is not deducted
    assert item["company"] == "Example Systems"
    assert out["totals"] == {"due": 99_960, "received": 0, "outstanding": 99_960, "needs_ctc": 0, "count": 1}


def test_nothing_is_due_before_the_candidate_is_placed(env):
    seed([candidate("c1", stage="in_progress")])
    assert fees()["items"] == []
    # An offer still awaiting review is not a placement either.
    env["offers"] = [offer("c1", 1200000, verification_status="PENDING_REVIEW")]
    assert fees()["items"] == []
    # A verified offer is, whatever the stage says.
    env["offers"] = [offer("c1", 1200000)]
    [item] = fees()["items"]
    assert item["status"] == "due" and item["offer_verified"] and not item["selected"]


def test_a_selected_candidate_owes_it_from_the_offer_the_ai_read_marked_unverified(env):
    # Nothing moves offer cases to VERIFIED today: Selected is what fires.
    seed([candidate("c1")])
    env["offers"] = [offer("c1", 1500000, verification_status="PENDING_REVIEW")]
    [item] = fees()["items"]
    assert item["selected"] and not item["offer_verified"]
    assert item["ctc"] == 1_500_000 and item["ctc_source"] == "offer_unverified"
    assert item["due"] == 124_950


def test_a_verified_offer_is_preferred_to_a_newer_unverified_one(env):
    seed([candidate("c1")])
    env["offers"] = [
        offer("c1", 1500000, verification_status="PENDING_REVIEW", updated_at="2026-11-30 10:00:00+00", reviewed_at=None),
        offer("c1", 1200000),
    ]
    [item] = fees()["items"]
    assert item["ctc"] == 1_200_000 and item["ctc_source"] == "offer"


def test_a_selected_candidate_with_no_offer_asks_an_admin_for_the_ctc(env):
    seed([candidate("c1")])
    [item] = fees()["items"]
    assert item["status"] == "needs_ctc" and item["company"] == ""
    assert update("c1", {"placement_ctc": 1000000})["status"] == "ok"
    [item] = fees()["items"]
    assert item["status"] == "due" and item["due"] == 83_300


def test_an_unreadable_ctc_asks_an_admin_and_the_admin_figure_wins(env):
    seed([candidate("c1")])
    env["offers"] = [offer("c1", None)]
    [item] = fees()["items"]
    assert item["status"] == "needs_ctc" and item["due"] == 0

    assert update("c1", {"placement_ctc": "9,00,000"})["status"] == "ok"
    [item] = fees()["items"]
    assert item["ctc_source"] == "admin" and item["ctc"] == 900_000
    assert item["due"] == 74_970


def test_the_offer_is_matched_through_linked_candidate_ids_only(env, monkeypatch):
    seed([candidate("c1", stage="in_progress"), candidate("c2", name="Asha Fakename", phone="9000000802", stage="in_progress")])
    env["offers"] = [offer("alias-9", 1000000, canonical_candidate_id="alias-9")]
    monkeypatch.setattr(pf, "_candidate_ids", lambda cid: {cid, "alias-9"} if cid == "c1" else {cid})
    [item] = fees()["items"]
    assert item["candidate_id"] == "c1"


def test_round_wise_and_rows_without_a_percentage_owe_no_placement_fee(env):
    seed([
        candidate("r1", service_type="round_wise", name="Round Fakename", phone="9000000803"),
        candidate("c1", ctc_percentage="", stage="dropped"),
    ])
    env["offers"] = [offer("r1", 1200000), offer("c1", 1200000)]
    assert fees()["items"] == []


def test_money_received_against_the_fee_settles_it_without_touching_service_payment_or_commission(env):
    seed([candidate("c1")])
    env["offers"] = [offer("c1", 1000000)]
    before = cs.get_candidate("c1")
    commission_before = cs.referrer_commission_amount(before)

    assert update("c1", {"placement_fee_received": 50000})["status"] == "ok"
    [item] = fees()["items"]
    assert item["status"] == "part_paid" and item["outstanding"] == 33_300

    assert update("c1", {"placement_fee_received": "83,300"})["status"] == "ok"
    [item] = fees()["items"]
    assert item["status"] == "paid" and item["outstanding"] == 0

    after = cs.get_candidate("c1")
    assert after["payment"] == before["payment"] == 20000
    assert after["expected_payment"] == before["expected_payment"]
    assert cs.referrer_commission_amount(after) == commission_before   # no referrer share


def test_only_an_admin_sees_or_changes_the_placement_fee(env):
    seed([candidate("c1")])
    env["role"] = "handler"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(route.candidates_placement_fees(None))
    assert exc.value.status_code == 403
    out = update("c1", {"placement_fee_received": 1000})
    assert out == {"status": "error", "message": "Only an admin can change the placement fee."}
    assert cs.get_candidate("c1").get("placement_fee_received") in (None, "")


def test_a_bad_amount_is_refused_not_guessed(env):
    seed([candidate("c1")])
    out = update("c1", {"placement_ctc": "twelve lakh"})
    assert out["status"] == "error" and "rupees" in out["message"]
    out = update("c1", {"placement_ctc": "-5"})
    assert out["status"] == "error"


def test_the_figures_follow_the_person_across_slot_rows(env):
    seed([
        candidate("c1", updated_at="2026-11-01T10:00:00+00:00"),
        candidate("c2", date="2026-11-12", updated_at="2026-11-02T10:00:00+00:00"),
    ])
    env["offers"] = [offer("c1", 1000000), offer("c2", 1000000)]
    assert update("c1", {"placement_fee_received": 10000})["status"] == "ok"
    # Both slot rows carry it, and the one displayed candidate is counted once.
    rows = {r["id"]: r for r in cs._load(force=True)["candidates"]}
    assert rows["c1"]["placement_fee_received"] == rows["c2"]["placement_fee_received"] == 10000
    out = fees()
    assert out["totals"]["count"] == 1
    assert out["totals"]["received"] == 10000

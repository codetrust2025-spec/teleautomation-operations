"""An opening balance carries the money the month itself showed, never a typed leftover.

A profile keeps one row per interview slot. The month views derive the
profile's money from its verified proofs; the carry-forward and all-time views
took the largest `payment` of any slot row instead. One old slot with a typed
30,000 and no proof therefore outranked the 20,000 verified on the slot beside
it, and the next month opened with 5,000 more commission than September showed.
"""
import pytest

from features import candidate_store as cs
from tests.test_handler_carry_forward import accounting  # noqa: F401  (fixture)


def _slot(cid, *, payment, proofs=(), controlled=False, day="10", month="2026-09", **extra):
    return {
        "id": cid, "name": "Asha Sample", "phone": "9000000301", "reference": "Thomas",
        "date": f"{month}-{day}", "logged_date": f"{month}-{day}", "stage": "in_progress",
        "service_type": "profile_service", "expected_payment": 20_000, "technology": "Java",
        "payment": payment, "payment_proofs": list(proofs), "payment_proof_controlled": controlled,
        "updated_at": f"{month}-{day}T00:00:00+00:00", **extra,
    }


def _proof(amount, pid, utr, state="VERIFIED_COMPANY_PAYMENT"):
    return {"id": pid, "attachment_type": "payment_proof", "verified_amount": amount,
            "verification_state": state, "utr_number": utr, "sha256": f"sha-{pid}", "filename": f"{pid}.jpg"}


TWENTY = _proof(20_000, "p20", "700000000101")


def _commission(month):
    (row,) = [p for p in cs.stats(month=month)["top_performers"] if p["ref_key"] == "thomas"]
    return row["base_commission_total"]


@pytest.mark.parametrize("typed_first", [True, False])
def test_a_typed_amount_on_an_old_slot_does_not_outrank_the_verified_one(accounting, typed_first):  # noqa: F811
    typed = _slot("s1", payment=30_000, day="05")
    verified = _slot("s2", payment=20_000, proofs=[TWENTY], controlled=True, day="20")
    accounting.write_candidates([typed, verified] if typed_first else [verified, typed])

    september = _commission("2026-09")
    assert september == 10_000
    opening = cs._carry_forward_balances("2026-10")["thomas"]
    assert opening["prior_commission"] == september
    assert opening["prior_balance"] == september
    assert _commission("all") == september


def test_two_receipts_on_two_slots_both_carry(accounting):  # noqa: F811
    # The other direction: money verified on different slots is all the profile's.
    ten = _proof(10_000, "p10", "700000000102")
    accounting.write_candidates([
        _slot("s1", payment=10_000, proofs=[ten], controlled=True, day="05"),
        _slot("s2", payment=20_000, proofs=[TWENTY], controlled=True, day="20"),
    ])
    assert _commission("2026-09") == 15_000
    assert cs._carry_forward_balances("2026-10")["thomas"]["prior_commission"] == 15_000


def test_one_receipt_copied_onto_two_slots_carries_once(accounting):  # noqa: F811
    accounting.write_candidates([
        _slot("s1", payment=20_000, proofs=[TWENTY], controlled=True, day="05"),
        _slot("s2", payment=20_000, proofs=[TWENTY], controlled=True, day="20"),
    ])
    assert cs._carry_forward_balances("2026-10")["thomas"]["prior_commission"] == 10_000


def test_a_typed_amount_with_no_proof_anywhere_still_carries(accounting):  # noqa: F811
    # Rows older than proof capture keep what was typed: no proof is not Rs 0.
    accounting.write_candidates([
        _slot("s1", payment=20_000, day="05"),
        _slot("s2", payment=20_000, day="20"),
    ])
    assert _commission("2026-09") == 10_000
    assert cs._carry_forward_balances("2026-10")["thomas"]["prior_commission"] == 10_000


def test_the_calculation_writes_nothing(accounting):  # noqa: F811
    rows = [_slot("s1", payment=30_000, day="05"),
            _slot("s2", payment=20_000, proofs=[TWENTY], controlled=True, day="20")]
    accounting.write_candidates(rows)
    before = repr(rows)
    cs._carry_forward_balances("2026-10")
    cs.stats()
    assert repr(rows) == before

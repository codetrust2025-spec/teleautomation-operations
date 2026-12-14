"""A verified payment short of the booking is refused for what it is.

A round-wise candidate's receipt was verified, and Confirm booking answered
"Attach the payment screenshot." The server was right to refuse -- round-wise
needs the round tariff, and that rule is unchanged here -- but its refusal did
not say *why* in a form the page could act on, so the page could not tell "no
receipt" from "receipts short of the booking", and asked for the receipt again.

Driven through the real endpoints: /public/slots/payment-proof, then
/bookings/confirm. Every value here is synthetic.
"""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.public_slot_api import install_public_slot_routes
from features import candidate_store as cs
from features import pending_slot_payment as pending

PHONE = "9876543210"
FIRST = b"synthetic-receipt-first"
REST = b"synthetic-receipt-rest"


def _verified(amount: int, utr: str) -> dict:
    return {
        "booking_eligible": True,
        "company_payment_verified": True,
        "verification_state": "VERIFIED_COMPANY_PAYMENT",
        "is_payment_screenshot": True,
        "status": "success",
        "amount": amount,
        "amount_sufficient": True,
        "confidence_score": 99,
        "utr_number": utr,
        "transaction_id": f"T{utr}",
        "receiver_type": "company",
        "receiver_upi_id": "company@ybl",
        "deterministic_reasons": [],
    }


VERIFICATIONS = {
    FIRST: _verified(2000, "700000000101"),
    REST: _verified(3000, "700000000102"),
}


def _client(monkeypatch, tmp_path) -> TestClient:
    candidate_file = tmp_path / "candidates.json"
    candidate_file.write_text(json.dumps({"candidates": []}), encoding="utf-8")
    monkeypatch.setattr(cs, "_FILE", str(candidate_file))
    monkeypatch.setattr(cs, "PROOFS_DIR", str(tmp_path / "proofs"))
    monkeypatch.setattr(cs, "_load_cache", None)
    monkeypatch.setattr(cs, "_load_cache_at", 0.0)
    monkeypatch.setattr(pending, "PENDING_PAYMENT_DIR", str(tmp_path / "pending"))
    monkeypatch.setattr(pending, "PENDING_PAYMENT_INDEX", str(tmp_path / "pending" / "index.json"))
    monkeypatch.setattr("core.db.connection.use_postgres", lambda: False)
    monkeypatch.setattr(
        "features.payment_verification_engine.verify_payment_screenshot",
        lambda image, *_args, **_kwargs: dict(VERIFICATIONS[image]),
    )
    monkeypatch.setattr(
        "features.ollama_payment_extract.generate_payment_narrative",
        lambda *_args, **_kwargs: "Verified payment",
    )
    monkeypatch.setattr(
        "features.payment_proof_validator.validate_interview_invite",
        lambda *_args, **_kwargs: (True, ""),
    )
    app = FastAPI()
    install_public_slot_routes(app)
    return TestClient(app)


def _upload(client, image, *, existing=()):
    return client.post(
        "/public/slots/payment-proof",
        data={
            "name": "Test Candidate", "service_type": "round_wise", "phone": PHONE,
            "technology": "Java", "interview_round": "L2",
            "existing_proof_ids": ",".join(existing),
        },
        files=[("files", ("pay.jpg", image, "image/jpeg"))],
    )


def _confirm(client, proof_ids):
    return client.post(
        "/bookings/confirm",
        data={
            "name": "Test Candidate", "service_type": "round_wise", "phone": PHONE,
            "technology": "Java", "interview_round": "L2",
            "company": "Example Systems", "date": "2026-09-02", "time": "03:00 PM", "time_end": "04:00 PM",
            "payment_proof_ids": ",".join(proof_ids),
            "idempotency_key": "test-candidate-short-payment",
        },
        files={"file": ("invite.jpg", b"interview-invite", "image/jpeg")},
    )


def test_a_verified_receipt_short_of_the_booking_is_refused_as_short_not_as_missing(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)

    upload = _upload(client, FIRST)
    assert upload.status_code == 200
    body = upload.json()
    assert body["verified_total"] == 2000
    assert body["payment_complete"] is False

    refused = _confirm(client, body["proof_ids"])
    assert refused.status_code == 400
    refusal = refused.json()
    assert refusal["payment_due"] is True
    # The reason the page acts on: the receipt is verified, the rest is missing.
    assert refusal["payment_reason"] == "verified_payment_short"
    assert refusal["verified_total"] == 2000
    # The rule itself is unchanged: round-wise still needs the round tariff.
    assert refusal["amount_due"] == cs.baseline_for_service("round_wise")
    assert not cs.list_candidates(stage="all", month="all")


def test_no_receipt_is_still_refused_as_missing(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)

    refused = _confirm(client, [])
    assert refused.status_code == 400
    assert refused.json()["payment_due"] is True
    assert refused.json()["payment_reason"] == "payment_proof_missing"


def test_the_remaining_payment_books_without_the_first_receipt_again(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)

    first = _upload(client, FIRST).json()
    second = _upload(client, REST, existing=first["proof_ids"])
    assert second.status_code == 200
    totals = second.json()
    assert totals["verified_total"] == 5000
    assert totals["payment_complete"] is True

    confirmed = _confirm(client, totals["proof_ids"])
    assert confirmed.status_code == 200, confirmed.json()
    assert confirmed.json()["candidate"]["payment"] == 5000


def test_the_same_receipt_again_still_adds_nothing(monkeypatch, tmp_path):
    # What the old message led to: uploading the verified receipt again. The
    # duplicate check is unchanged and still refuses it.
    client = _client(monkeypatch, tmp_path)

    first = _upload(client, FIRST).json()
    again = _upload(client, FIRST, existing=first["proof_ids"])
    assert again.status_code == 400
    assert "same transaction" in again.json()["message"]
    assert again.json()["verified_total"] == 2000

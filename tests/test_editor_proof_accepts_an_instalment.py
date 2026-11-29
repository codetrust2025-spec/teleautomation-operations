"""A part payment uploaded in the candidate editor is a verified payment (29 Nov).

A candidate owed ₹20,000 paid ₹8,000 to the company's own UPI. The editor held
the receipt as "Needs review -- the verified amount does not cover the required
₹20,000" and Received stayed at ₹0: the upload route checked each screenshot
against the whole outstanding fee, so no instalment could ever verify there.

The public booking form stopped doing this for the same reason (one instalment
of a split payment is a complete, genuine payment; the fee is checked on the
total). This drives the real editor route, the real verifier and the real
candidate store; only the receipt reading is stubbed. Names are invented.
"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import candidates as candidate_routes
from features import candidate_store as cs

PAYEE = "Example Payee"
PAYEE_UPI = "examplepayee@ybl"

RECEIPT = {
    "amount": 8000, "receiver_name": PAYEE, "receiver_upi_id": PAYEE_UPI,
    "receiver_phone": "", "receiver_account": "", "utr_number": "045841965490",
    "transaction_id": "T2611181636114440516119", "reference_number": "",
    "payment_date": "2026-11-18", "payment_time": "4:36 PM", "status": "success",
    "confidence_score": 98, "is_payment_screenshot": True, "primary_model": "test-model",
}

CANDIDATE = {
    "id": "cand-instalment", "name": "Asha Fakename", "phone": "9000000789",
    "technology": "Java", "service_type": "profile", "payment": 0,
    "expected_payment": 20000, "reference": "", "date": "2026-11-18",
}


@pytest.fixture
def client(monkeypatch, tmp_path):
    registry = tmp_path / "payment_receiver_accounts.json"
    registry.write_text('{"accounts":[]}', encoding="utf-8")
    monkeypatch.setenv("PAYMENT_RECEIVER_REGISTRY_FILE", str(registry))
    monkeypatch.setenv("REFERRER_REGISTRY_FILE", str(tmp_path / "referrers.json"))
    monkeypatch.setenv("PAYMENT_VERIFICATION_LEDGER_FILE", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("PAYMENT_RECALCULATION_AUDIT_FILE", str(tmp_path / "recalc.json"))
    monkeypatch.setenv("COMPANY_PAYMENT_UPI_IDS", PAYEE_UPI)
    monkeypatch.setenv("COMPANY_PAYMENT_RECEIVER_NAMES", PAYEE)
    candidate_file = tmp_path / "candidates.json"
    candidate_file.write_text(json.dumps({"candidates": [dict(CANDIDATE)]}), encoding="utf-8")
    monkeypatch.setattr(cs, "_FILE", str(candidate_file))
    monkeypatch.setattr(cs, "PROOFS_DIR", str(tmp_path / "proofs"))
    monkeypatch.setattr(cs, "_load_cache", None)
    monkeypatch.setattr(cs, "_load_cache_at", 0.0)
    monkeypatch.setattr("core.db.connection.use_postgres", lambda: False)
    monkeypatch.setattr("core.dashboard_access.assert_candidate_row_access", lambda request, row: None)
    monkeypatch.setattr(
        "features.ollama_payment_extract.extract_payment_with_ollama",
        lambda image, _mime, **_kw: dict(RECEIPT),
    )
    app = FastAPI()
    app.include_router(candidate_routes.router)
    return TestClient(app)


def test_an_instalment_short_of_the_fee_verifies_and_counts_as_received(client):
    response = client.post(
        f"/candidates/{CANDIDATE['id']}/proofs",
        data={"attachment_type": "payment_proof"},
        files={"file": ("phonepe.jpg", b"instalment-receipt", "image/jpeg")},
    )
    body = response.json()
    assert body["status"] == "ok", body

    extraction = body["ai_extraction"]
    assert extraction["verification_state"] == "VERIFIED_COMPANY_PAYMENT", extraction["deterministic_reasons"]
    assert "AMOUNT_INSUFFICIENT" not in extraction["reason_codes"]
    assert not any("does not cover" in r for r in extraction["deterministic_reasons"])

    [proof] = cs.list_proofs(CANDIDATE["id"])
    assert proof["verification_state"] == "VERIFIED_COMPANY_PAYMENT"
    assert proof["verified_amount"] == 8000

    summary = body["payment_summary"]
    assert summary["verified_proof_total"] == 8000
    assert summary["outstanding_amount"] == 12000

"""A profile's balance is not public (11 Dec 2026).

`/public/slots/candidates` hands every subscribed candidate's id and name to
anyone, and until now those two were all `/public/slots/profile-payment`,
`/public/slots/payment-requirement` and `/public/slots/payment-info` needed to
answer with that candidate's balance. Production confirmed it with the first
listed candidate. Now, through the real routes with sign-in switched on:

    - a signed-in operator sees exactly what they saw before, no phone asked;
    - a signed-out visitor is asked for a phone number on that profile, and
      sees the balance only once it matches (any common way of writing it);
    - wrong numbers are counted per address and per candidate, and after ten
      the check answers 429, the right number included;
    - a profile with no phone on file gives only the yes/no flags booking
      needs, never an amount;
    - a receipt cannot be uploaded against a profile by a signed-out visitor
      who has not passed the check -- before anything is read or stored;
    - round-wise prices are a published tariff and stay open;
    - the unused AI extraction route answers only signed-in operators.

Names and numbers are invented.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import dashboard_auth as auth
from core import public_slot_api
from core.attempt_limiter import AUTH_LIMITER
from core.public_slot_api import install_public_slot_routes
from features import candidate_store as cs

PROFILE = {"id": "c1", "name": "Probe Person", "technology": "Java", "phone": "9000000701",
           "service_type": "profile_service", "balance_due": 5000, "needs_payment_proof": True,
           "payment_blocked": True}
PHONES = {"Probe Person": {"9000000701"}, "Quiet Person": set()}


@pytest.fixture(autouse=True)
def signed_in_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "correct horse battery")
    monkeypatch.setenv("DASHBOARD_AUTH_SECRET", "test-secret-for-sessions")
    monkeypatch.setenv("OPERATIONS_DATA_DIR", str(tmp_path))
    AUTH_LIMITER.reset_all()
    yield
    AUTH_LIMITER.reset_all()


def app_client(monkeypatch, *, peer="203.0.113.9"):
    def eligible(name, candidate_id):
        if name == "Probe Person" and candidate_id == "c1":
            return dict(PROFILE)
        if name == "Quiet Person" and candidate_id == "c2":
            return {**PROFILE, "id": "c2", "name": "Quiet Person", "phone": ""}
        return None

    monkeypatch.setattr(cs, "eligible_profile_slot_candidate", eligible)
    monkeypatch.setattr(cs, "profile_phone_identities", lambda name, cid="": set(PHONES.get(name, set())))
    monkeypatch.setattr(cs, "public_booking_payment_requirement", lambda **kw: (
        {"service_type": "round_wise", "payment_required": True, "amount_due": 1500, "re_service": False}
        if kw.get("service_type") == "round_wise" else
        {"service_type": "profile_service", "payment_required": True, "amount_due": 5000, "re_service": False,
         "first_slot": False, "booking_blocked": True,
         "message": "₹5,000 payment is pending. Clear the balance to book another interview slot."}
    ))
    app = FastAPI()
    install_public_slot_routes(app)
    return TestClient(app, client=(peer, 50000))


def sign_in(client):
    client.cookies.set(auth.SESSION_COOKIE, auth.create_session_token("admin", role="admin"))
    return client


def payment(client, **params):
    return client.get("/public/slots/profile-payment", params={"name": "Probe Person", "candidate_id": "c1", **params})


def no_amount(body) -> bool:
    text = str(body)
    return "5000" not in text and "5,000" not in text and "balance_due" not in body and "amount_due" not in body


def test_signed_in_operators_see_the_balance_as_before(monkeypatch):
    response = payment(sign_in(app_client(monkeypatch)))
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "balance_due": 5000, "needs_payment_proof": True, "payment_blocked": True}


def test_a_signed_out_visitor_is_asked_for_the_phone_and_shown_no_amount(monkeypatch):
    body = payment(app_client(monkeypatch)).json()
    assert body["status"] == "ok" and body["verification_required"] is True
    assert "needs_payment_proof" not in body and "payment_blocked" not in body
    assert no_amount(body)


@pytest.mark.parametrize("written", ["9000000701", "+91 90000 00701", "090000-00701", "91 9000000701"])
def test_the_phone_on_the_profile_unlocks_it_however_it_is_written(monkeypatch, written):
    body = payment(app_client(monkeypatch), verify_phone=written).json()
    assert body == {"status": "ok", "balance_due": 5000, "needs_payment_proof": True,
                    "payment_blocked": True, "verified": True}


def test_a_wrong_phone_is_refused_and_counted_until_the_check_stops_answering(monkeypatch):
    client = app_client(monkeypatch)
    for n in range(10):
        body = payment(client, verify_phone=f"98765432{n:02d}").json()
        assert body["verification_failed"] is True and no_amount(body)
    blocked = payment(client, verify_phone="9000000701")
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 0
    assert no_amount(blocked.json())


def test_guesses_from_many_addresses_still_stop_at_the_candidate_limit(monkeypatch):
    for n in range(10):
        payment(app_client(monkeypatch, peer=f"198.51.100.{n + 1}"), verify_phone=f"98765432{n:02d}")
    assert payment(app_client(monkeypatch, peer="198.51.100.200"), verify_phone="9000000701").status_code == 429


def test_a_profile_with_no_phone_on_file_gets_only_the_flags_booking_needs(monkeypatch):
    body = app_client(monkeypatch).get("/public/slots/profile-payment",
                                       params={"name": "Quiet Person", "candidate_id": "c2"}).json()
    assert body == {"status": "ok", "needs_payment_proof": True, "payment_blocked": True, "balance_withheld": True}


def test_an_unknown_profile_is_still_a_404(monkeypatch):
    assert payment(app_client(monkeypatch), candidate_id="nope").status_code == 404


@pytest.mark.parametrize("route", ["/public/slots/payment-requirement", "/public/slots/payment-info"])
def test_the_requirement_routes_hide_a_profile_balance_from_signed_out_visitors(monkeypatch, route):
    params = {"service_type": "profile_service", "name": "Probe Person", "candidate_id": "c1"}
    client = app_client(monkeypatch)
    anonymous = client.get(route, params=params).json()
    assert anonymous["verification_required"] is True and no_amount(anonymous)
    verified = client.get(route, params={**params, "verify_phone": "9000000701"}).json()
    assert verified["amount_due"] == 5000
    operator = sign_in(app_client(monkeypatch)).get(route, params=params).json()
    assert operator["amount_due"] == 5000 and "verification_required" not in operator


@pytest.mark.parametrize("route", ["/public/slots/payment-requirement", "/public/slots/payment-info"])
def test_no_phone_on_file_requirement_keeps_flags_and_drops_figures(monkeypatch, route):
    body = app_client(monkeypatch).get(route, params={
        "service_type": "profile_service", "name": "Quiet Person", "candidate_id": "c2"}).json()
    assert body["payment_required"] is True and body["balance_withheld"] is True
    assert no_amount(body) and "message" not in body


def test_the_round_wise_tariff_stays_public(monkeypatch):
    body = app_client(monkeypatch).get("/public/slots/payment-requirement",
                                       params={"service_type": "round_wise", "name": "Anyone"}).json()
    assert body["amount_due"] == 1500 and "verification_required" not in body


def test_a_receipt_is_refused_before_anything_is_read_until_the_phone_matches(monkeypatch):
    client = app_client(monkeypatch)

    def must_not_run(**_kw):
        raise AssertionError("the receipt was processed for an unverified visitor")

    monkeypatch.setattr(cs, "public_booking_payment_requirement", must_not_run)
    response = client.post("/public/slots/payment-proof",
                           data={"name": "Probe Person", "candidate_id": "c1", "service_type": "profile_service"},
                           files={"files": ("receipt.png", b"not really an image", "image/png")})
    assert response.status_code == 400
    body = response.json()
    assert body["verification_required"] is True and no_amount(body)


def test_extraction_route_is_for_signed_in_operators_only(monkeypatch):
    from features import payment_evidence_store

    stored = []
    monkeypatch.setattr(payment_evidence_store, "store", lambda *a, **k: stored.append(1) or {})
    response = app_client(monkeypatch).post("/public/slots/extract-payment-ai",
                                            data={"candidate_name": "Probe Person"},
                                            files={"file": ("receipt.png", b"x", "image/png")})
    assert response.status_code == 401 and stored == []


def test_withheld_answers_mask_every_figure_at_every_depth():
    body = public_slot_api._withhold_amounts({
        "status": "error",
        "message": "The verified amount does not cover the required ₹5,000. Rs 5000 due.",
        "amount_due": 5000, "remaining_due": 3000, "verified_total": 2000,
        "ai_extraction": {"expected_amount": 5000, "narrative": "Expected ₹5,000", "reasons": ["needs ₹5,000"]},
        "rejected": [{"filename": "a.png", "message": "below the required ₹5,000"}],
        "payment_complete": False,
    })
    assert no_amount(body) and "2000" not in str(body) and "3000" not in str(body)
    assert body["payment_complete"] is False and body["balance_withheld"] is True
    assert "the amount due" in body["message"]


def test_the_profile_phone_lookup_reads_every_row_of_that_profile(monkeypatch):
    rows = [
        {"id": "a", "name": "Probe Person", "phone": "+91 90000 00701", "service_type": "profile_service"},
        {"id": "b", "name": "Probe Person", "phone": "9000000702", "service_type": "profile_service"},
        {"id": "c", "name": "Probe Person", "phone": "9000000799", "service_type": "round_wise"},
        {"id": "d", "name": "Someone Else", "phone": "9000000703", "service_type": "profile_service"},
    ]
    monkeypatch.setattr(cs, "list_candidates", lambda **_kw: [dict(r) for r in rows])
    monkeypatch.setattr(cs, "get_candidate", lambda cid: next((dict(r) for r in rows if r["id"] == cid), None))
    assert cs.profile_phone_identities("Probe Person", "a") == {"9000000701", "9000000702"}
    assert cs.profile_phone_identities("Nobody Here") == set()


def test_public_upi_only_offers_registered_company(monkeypatch):
    import hashlib
    from features import direct_upi
    client = app_client(monkeypatch)
    path = "/public/slots/company-upi"
    monkeypatch.setenv("COMPANY_PAYMENT_UPI_IDS", "another@upi")
    monkeypatch.setattr(direct_upi, "_APPROVED", hashlib.sha256(b"example@upi").hexdigest())
    assert client.get(path).json() == {}
    monkeypatch.setenv("COMPANY_PAYMENT_UPI_IDS", "another@upi,example@upi")
    monkeypatch.setattr(direct_upi, "_NAME_DIGEST", hashlib.sha256(b"TEST COMPANY").hexdigest())
    monkeypatch.setenv("COMPANY_PAYMENT_RECEIVER_NAMES", "Another company")
    assert client.get(path).json() == {}
    monkeypatch.setenv("COMPANY_PAYMENT_RECEIVER_NAMES", "Another company,Test Company")
    response = client.get(path)
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["id"] == "example@upi"
    assert data["uri"] == "upi://pay?pa=example@upi&pn=TEST%20COMPANY&mc=0000&mode=02&purpose=00"
    assert data["qr"].startswith("data:image/png;base64,iVBOR")
    monkeypatch.delenv("COMPANY_PAYMENT_UPI_IDS")
    assert client.get(path).json() == {}

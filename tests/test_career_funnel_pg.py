"""Run enquiry, booking and verified payment against a disposable Postgres schema."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from uuid import uuid4

import psycopg2
from psycopg2 import sql
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import career_funnel as api
from core.db.connection import is_disposable_test_database
from features import candidate_store, career_funnel as funnel, payment_verification_engine as payments


@pytest.fixture
def setup(monkeypatch, tmp_path):
    url = os.getenv("AUDIT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires disposable PostgreSQL")
    assert is_disposable_test_database(url)
    schema = sql.Identifier("career_funnel_" + uuid4().hex)
    migration = Path("core/migrations/042_career_funnel.sql").read_text()

    @contextmanager
    def connect():
        with psycopg2.connect(url) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(sql.SQL("SET search_path TO {}").format(schema))
                yield conn
            finally:
                if conn.closed:
                    raise RuntimeError("Unexpectedly closed test connection")

    with psycopg2.connect(url) as conn, conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(migration)
        monkeypatch.setattr(funnel, "get_connection", connect)
        monkeypatch.setattr(api, "use_postgres", lambda: True)
        monkeypatch.setattr(candidate_store, "_FILE", str(tmp_path / "candidates.json"))
        monkeypatch.setattr(candidate_store, "_load_cache", None)
        monkeypatch.setattr(candidate_store, "_load_cache_at", 0.0)
        monkeypatch.setenv("CAREER_FUNNEL_ENABLED", "true")
        monkeypatch.setenv("CAREER_BOOKING_SECRET", "disposable-secret-for-booking-only")
        monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "disposable-cross-service-test")
        monkeypatch.setenv("PAYMENT_VERIFICATION_LEDGER_FILE", str(tmp_path / "ledger.json"))
        monkeypatch.setenv("PAYMENT_RECEIVER_REGISTRY_FILE", str(tmp_path / "receivers.json"))
        monkeypatch.setenv("REFERRER_REGISTRY_FILE", str(tmp_path / "referrers.json"))
        monkeypatch.setenv("COMPANY_PAYMENT_UPI_IDS", "examplepayee@ybl")
        monkeypatch.setenv("COMPANY_PAYMENT_RECEIVER_NAMES", "Example Payee")
        monkeypatch.setenv("CAREER_APPROVED_OFFERS", '{"mock_interview":{"price_minor":2000000,"company_share_minor":1000000,"approval_reference":"fixture-only"},"interview_proxy":{"price_minor":1}}')
        app = FastAPI()
        app.include_router(api.router)
        yield TestClient(app), app, connect
    finally:
        with psycopg2.connect(url) as conn, conn.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def test_consented_enquiry_to_approved_quote_and_verified_revenue(setup, monkeypatch):
    client, app, connect = setup
    now = datetime.now(timezone.utc)
    slot = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    payload = {
        "id": uuid4().hex, "source": "referral", "source_code": "fixture",
        "consented_at": (now - timedelta(hours=1)).isoformat(),
        "qualified_at": now.isoformat(), "target_role": "Software engineer",
    }
    peer = "/internal/v1/career-enquiries"
    headers = {"X-Internal-Service-Token": "disposable-cross-service-test"}
    assert client.post(peer, json=payload).status_code == 403
    assert client.get("/career-funnel/dashboard", headers=headers).status_code == 403
    app.dependency_overrides[api.require_revenue_admin] = lambda: None
    assert client.post("/career-funnel/slots", json={
        "starts_at": slot.isoformat(), "meeting_url": "https://meet.google.com/test-only-room",
    }).status_code == 200
    token = client.post(peer, headers=headers, json=payload).json()["booking_token"]
    assert token == client.post(peer, headers=headers, json=payload).json()["booking_token"]
    other = client.post(peer, headers=headers, json={**payload, "id": uuid4().hex}).json()["booking_token"]
    public = "/public/career-consultation"
    assert client.post(public, json={"token": token[:-1] + ("1" if token[-1] == "0" else "0")}).status_code == 409
    assert len(client.post(public, json={"token": token}).json()["slots"]) == 1

    def reserve(key):
        return client.post(public, json={"token": key, "starts_at": slot.isoformat()})

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, [token, other]))
    assert sorted(result.status_code for result in results) == [200, 409]
    if results[0].status_code != 200:
        assert client.post(public, json={"token": other, "cancel": True}).status_code == 200
        assert reserve(token).status_code == 200
    assert client.post(peer, headers=headers, json=payload).json()["booked"]
    with connect() as conn, conn.cursor() as cur:
        cur.execute("UPDATE career_consultation_slots SET starts_at=NOW() - INTERVAL '1 hour' WHERE lead_id IS NOT NULL RETURNING starts_at")
        past = cur.fetchone()[0]
    assert client.post("/career-funnel/slots/complete", json={"starts_at": past.isoformat()}).status_code == 200

    candidate = candidate_store.create_candidate({
        "name": "Synthetic Career Test", "phone": "9000000456", "reference": "",
        "service_type": "round_wise",
    })
    route = f"/career-funnel/leads/{payload['id']}"
    assert client.post(route + "/quote", json={
        "candidate_id": candidate["id"], "offer": "interview_proxy",
    }).status_code == 409
    assert client.post(route + "/quote", json={
        "candidate_id": candidate["id"], "offer": "mock_interview",
    }).status_code == 200
    assert client.get("/career-funnel/dashboard").json()["totals"]["payers"] is None

    extracted = {
        "amount": 20000, "receiver_name": "Example Payee", "receiver_upi_id": "examplepayee@ybl",
        "receiver_phone": "", "receiver_account": "", "utr_number": "612300009945",
        "transaction_id": "T26120612000011112222", "reference_number": "",
        "payment_date": now.astimezone(funnel.IST).date().isoformat(), "payment_time": "11:00 AM",
        "status": "success", "confidence_score": 98, "is_payment_screenshot": True, "primary_model": "fixture",
    }
    monkeypatch.setattr("features.ollama_payment_extract.extract_payment_with_ollama", lambda *_a, **_kw: dict(extracted))
    files = {"file": ("test.jpg", b"isolated-receipt-test", "image/jpeg")}
    response = client.post(route + "/verify-receipt", files=files)
    assert response.status_code == 200 and response.json()["payment_status"] == "verified", response.text
    report = client.get("/career-funnel/dashboard").json()
    assert report["totals"]["qualified"] == 2
    assert report["totals"]["payers"] == 1
    assert report["totals"]["pending"] == 0
    assert report["totals"]["gross_minor"] == 2000000
    assert report["totals"]["approved_share_minor"] == 1000000
    assert report["totals"]["company_share_minor"] == payments.ledger_entries()[0]["company_share_minor"]
    assert report["by_source"]["referral"]["cohort_paid"] == 1

    ledger_id = payments.ledger_entries()[0]["ledger_entry_id"]
    assert client.post(route + "/receipt", json={"ledger_entry_id": ledger_id}).status_code == 200
    payments.reverse_ledger_entry(ledger_id, actor="fixture", reason="fixture reversal")
    totals = client.get("/career-funnel/dashboard").json()["totals"]
    assert totals["payers"] == 0 and totals["pending"] == 1 and totals["company_share_minor"] == 0

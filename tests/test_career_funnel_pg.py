"""End-to-end career funnel against a disposable Postgres schema and a simulated
payment gateway: enquiry → waitlist → booking → reminders → no-show/cancel →
consultation → approved quote → gateway-confirmed partial/full payment → refund →
settlement → month reporting, plus search, duplicates, erasure and delivery acks."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg2
from psycopg2 import sql
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import career_funnel as api
from core.db.connection import is_disposable_test_database
from features import career_funnel as funnel
from features import career_gateway as gateway

SERVICE = {"X-Internal-Service-Token": "disposable-cross-service-test"}
WEBHOOK_SECRET = "disposable-webhook-secret"
OFFERS = {
    "career_coaching": {"price_minor": 2000000, "referral_commission_minor": 400000,
                        "approval_reference": "fixture-approval", "accept_partial": True,
                        "first_min_partial_minor": 500000},
    "resume_review": {"price_minor": 300000, "approval_reference": "fixture-approval"},
    "interview_proxy": {"price_minor": 100, "approval_reference": "never"},
}


class FakeGateway:
    """Stands in for the gateway API: only what is stored here 'exists'."""

    def __init__(self):
        self.links, self.payments, self.refunds, self.recon = {}, {}, {}, []
        self.fail_create = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1")
        if request.method == "POST" and path == "/payment_links":
            if self.fail_create:
                return httpx.Response(502, json={})
            body = json.loads(request.content)
            link_id = f"plink_{uuid4().hex[:14]}"
            self.links[link_id] = {"id": link_id, "reference_id": body["reference_id"], "amount": body["amount"],
                                   "short_url": f"https://rzp.io/i/{link_id}", "status": "created",
                                   "order_id": f"order_{link_id}", "payments": [], "accept_partial": body["accept_partial"]}
            return httpx.Response(200, json=self.links[link_id])
        if path.startswith("/payment_links/"):
            link_id = path.split("/")[2]
            if path.endswith("/cancel"):
                self.links[link_id]["status"] = "cancelled"
            return httpx.Response(200, json=self.links[link_id]) if link_id in self.links else httpx.Response(404, json={})
        if path.startswith("/payments/"):
            return httpx.Response(200, json=self.payments[path.split("/")[2]])
        if path.startswith("/refunds/"):
            return httpx.Response(200, json=self.refunds[path.split("/")[2]])
        if path == "/refunds":
            items = [r for r in self.refunds.values() if r["created_at"] >= int(request.url.params["from"])]
            skip = int(request.url.params["skip"])
            return httpx.Response(200, json={"items": items[skip:skip + int(request.url.params["count"])]})
        if path == "/settlements/recon/combined":
            return httpx.Response(200, json={"items": self.recon if request.url.params["day"] == str(datetime.now(funnel.IST).day) else []})
        return httpx.Response(404, json={})

    def pay(self, link_id, amount, *, when=None, status="captured", fee=None):
        link = self.links[link_id]
        payment_id = f"pay_{uuid4().hex[:14]}"
        self.payments[payment_id] = {
            "id": payment_id, "amount": amount, "currency": "INR", "status": status,
            "order_id": link["order_id"], "fee": amount // 50 if fee is None else fee, "tax": 0, "method": "upi",
            "created_at": int((when or datetime.now(timezone.utc)).timestamp()),
        }
        if status == "captured":
            link["payments"].append({"payment_id": payment_id, "amount": amount, "status": "captured"})
            paid = sum(p["amount"] for p in link["payments"])
            link["status"] = "paid" if paid >= link["amount"] else "partially_paid"
        return payment_id


def webhook(client, event, entity_key, entity, *, secret=WEBHOOK_SECRET):
    raw = json.dumps({"event": event, "payload": {entity_key: {"entity": entity}}}).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post("/public/career-payments/razorpay-webhook", content=raw,
                       headers={"X-Razorpay-Signature": signature, "X-Razorpay-Event-Id": uuid4().hex,
                                "Content-Type": "application/json"})


@pytest.fixture
def setup(monkeypatch, tmp_path):
    url = os.getenv("AUDIT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires disposable PostgreSQL")
    assert is_disposable_test_database(url)
    schema = sql.Identifier("career_funnel_" + uuid4().hex)
    migration = Path("core/migrations/044_career_funnel.sql").read_text()

    @contextmanager
    def connect():
        conn = psycopg2.connect(url)
        try:
            with conn.cursor() as cur:
                cur.execute(sql.SQL("SET search_path TO {}").format(schema))
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    with psycopg2.connect(url) as conn, conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
    fake = FakeGateway()
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(migration)
        monkeypatch.setattr(funnel, "get_connection", connect)
        monkeypatch.setattr(api, "use_postgres", lambda: True)
        monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(fake.handler))
        for key, value in {
            "CAREER_FUNNEL_ENABLED": "true", "CAREER_BOOKING_SECRET": "disposable-secret-for-booking-only",
            "INTERNAL_SERVICE_TOKEN": "disposable-cross-service-test", "OPERATIONS_PUBLIC_URL": "https://ops.example.test",
            "RAZORPAY_KEY_ID": "rzp_test_fixture", "RAZORPAY_KEY_SECRET": "fixture", "RAZORPAY_WEBHOOK_SECRET": WEBHOOK_SECRET,
            "CAREER_APPROVED_OFFERS": json.dumps(OFFERS),
        }.items():
            monkeypatch.setenv(key, value)
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[api.require_revenue_admin] = lambda: None
        yield TestClient(app), fake, connect
    finally:
        with psycopg2.connect(url) as conn, conn.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def enquiry(client, *, source="whatsapp", role="Data analyst", **extra):
    now = datetime.now(timezone.utc)
    payload = {"id": str(uuid4()), "source": source, "source_code": "partner_a" if source == "referral" else "wa_ads",
               "consent_channel": "whatsapp", "consented_at": (now - timedelta(minutes=5)).isoformat(),
               "qualified_at": now.isoformat(), "target_role": role, "timeline": "within 30 days",
               "contact_slot": "slot1", "contact_user_id": abs(hash(now)) % 10**9, **extra}
    response = client.post("/internal/v1/career-enquiries", headers=SERVICE, json=payload)
    assert response.status_code == 200, response.text
    return payload, response.json()


def claim(client, limit=50):
    return client.post("/internal/v1/career-notifications/claim", headers=SERVICE, json={"limit": limit}).json()["notifications"]


def claim_all(client):
    claimed = []
    while batch := claim(client, 100):
        claimed.extend(batch)
    return claimed


def ack(client, note, outcome="delivered"):
    return client.post(f"/internal/v1/career-notifications/{note['id']}/ack", headers=SERVICE,
                       json={"claim_token": note["claim_token"], "outcome": outcome})


def next_half_hour(hours=1):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)


def add_slots(client, starts, host="Asha"):
    response = client.post("/career-funnel/slots", json={
        "host": host, "meeting_url": "https://meet.google.com/abc-defg-hij",
        "starts_at": [s.isoformat() for s in starts]})
    assert response.status_code == 200, response.text
    return response.json()


def move_slot_to_past(connect, lead_id):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE career_consultation_slots SET starts_at=NOW() - INTERVAL '1 hour'
            WHERE lead_id=%s AND cancelled_at IS NULL AND no_show_at IS NULL RETURNING id""", (lead_id,))
        return cur.fetchone()[0]


def book(client, token, starts_at):
    return client.post("/public/career-consultation", json={"token": token, "starts_at": starts_at.isoformat()})


def test_service_and_admin_boundaries(setup):
    client, _, _ = setup
    assert client.post("/internal/v1/career-enquiries", json={}).status_code == 403
    assert client.post("/internal/v1/career-notifications/claim", json={}).status_code == 403
    assert client.get("/internal/v1/career-funnel/contract", headers=SERVICE).json() == {"contract": 2}
    client.app.dependency_overrides.clear()
    assert client.get("/career-funnel/dashboard", headers=SERVICE).status_code == 403


def test_no_slots_does_not_lose_the_lead_and_opening_slots_notifies_it(setup):
    client, _, _ = setup
    _, state = enquiry(client)
    assert state["booking_token"] and not state["slots_available"]
    page = client.post("/public/career-consultation", json={"token": state["booking_token"]}).json()
    assert page["waitlisted"] and page["slots"] == []
    result = add_slots(client, [next_half_hour(30)])
    assert result["waitlist_notified"] == 1
    notes = claim(client)
    assert [n["kind"] for n in notes] == ["slots_available"]
    assert notes[0]["payload"]["booking_link"].startswith("https://ops.example.test/career-consultation#")
    assert ack(client, notes[0]).status_code == 200


def test_parallel_hosts_and_one_booking_per_time_per_host(setup):
    client, _, _ = setup
    start = next_half_hour(30)
    add_slots(client, [start], host="Asha")
    tokens = [enquiry(client)[1]["booking_token"] for _ in range(3)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda t: book(client, t, start).status_code, tokens))
    assert sorted(results) == [200, 409, 409]
    add_slots(client, [start], host="Ravi")
    loser = tokens[results.index(409)]
    assert book(client, loser, start).status_code == 200


def test_reminders_cancellation_and_no_show(setup):
    client, _, connect = setup
    payload, state = enquiry(client)
    start = next_half_hour(30)
    add_slots(client, [start, start + timedelta(hours=1)])
    assert book(client, state["booking_token"], start).status_code == 200
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT kind FROM career_notifications WHERE lead_id=%s
            AND outcome IS DISTINCT FROM 'superseded' ORDER BY not_before""", (payload["id"],))
        assert [r[0] for r in cur.fetchall()] == ["booking_confirmed", "booking_reminder_24h", "booking_reminder_1h"]
    assert [n["kind"] for n in claim(client)] == ["booking_confirmed"]  # reminders are not due yet
    slots = client.get("/career-funnel/dashboard").json()["slots"]
    booked = next(s for s in slots if s["lead_id"])
    assert client.post(f"/career-funnel/slots/{booked['id']}/cancel").status_code == 200
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT kind, outcome FROM career_notifications WHERE lead_id=%s AND kind LIKE 'booking_reminder%%'""",
                    (payload["id"],))
        assert {r[1] for r in cur.fetchall()} == {"superseded"}
    notes = claim(client)
    assert [n["kind"] for n in notes] == ["booking_cancelled"] and notes[0]["payload"]["booking_link"]
    # Rebook the other time, then mark the candidate absent.
    assert book(client, state["booking_token"], start + timedelta(hours=1)).status_code == 200
    slot_id = move_slot_to_past(connect, payload["id"])
    assert client.post(f"/career-funnel/slots/{slot_id}/no_show").status_code == 200
    kinds = [n["kind"] for n in claim(client)]
    assert "no_show_rebook" in kinds and "booking_reminder_1h" not in kinds
    report = client.get("/career-funnel/dashboard").json()
    assert report["totals"]["no_show"] == 1


def consulted_lead(client, connect, **kwargs):
    payload, state = enquiry(client, **kwargs)
    add_slots(client, [next_half_hour(30)], host=uuid4().hex[:8])
    starts = client.post("/public/career-consultation", json={"token": state["booking_token"]}).json()["slots"][0]
    assert book(client, state["booking_token"], datetime.fromisoformat(starts)).status_code == 200
    slot_id = move_slot_to_past(connect, payload["id"])
    assert client.post(f"/career-funnel/slots/{slot_id}/complete").status_code == 200
    return payload


def test_quote_partial_payment_full_payment_refund_and_settlement(setup):
    client, fake, connect = setup
    lead = consulted_lead(client, connect, source="referral")
    route = f"/career-funnel/leads/{lead['id']}/quote"
    assert client.post(route, json={"offer": "interview_proxy", "customer_name": "Test Person"}).status_code == 409
    response = client.post(route, json={"offer": "career_coaching", "customer_name": "Test Person"})
    assert response.status_code == 200, response.text
    quote_id = response.json()["quote_id"]
    assert client.post(route, json={"offer": "resume_review", "customer_name": "Test Person"}).status_code == 409
    link_id = next(iter(fake.links))
    assert fake.links[link_id]["reference_id"] == quote_id and fake.links[link_id]["accept_partial"]
    kinds = [n["kind"] for n in claim(client)]
    assert "quote" in kinds and "payment_reminder" not in kinds  # due in 48 hours

    # A forged event without the shared secret is refused outright.
    assert webhook(client, "payment_link.paid", "payment_link", fake.links[link_id], secret="wrong").status_code == 401
    # A signed event the gateway API does not back up records nothing.
    fake.pay(link_id, 500000, status="failed")
    assert webhook(client, "payment_link.partially_paid", "payment_link", fake.links[link_id]).status_code == 200
    assert client.get("/career-funnel/dashboard").json()["totals"]["gross_collected_minor"] == 0

    first = fake.pay(link_id, 500000)
    assert webhook(client, "payment_link.partially_paid", "payment_link", fake.links[link_id]).json()["outcome"] == "partially_paid"
    # Replaying the same event changes nothing.
    webhook(client, "payment_link.partially_paid", "payment_link", fake.links[link_id])
    report = client.get("/career-funnel/dashboard").json()
    assert report["totals"]["gross_collected_minor"] == 500000
    assert report["quotes"]["outstanding_minor"] == 1500000

    # The balance arrives but its webhook is lost: maintenance reconciliation finds it.
    second = fake.pay(link_id, 1500000)
    funnel.maintenance()
    totals = client.get("/career-funnel/dashboard").json()["totals"]
    assert totals["gross_collected_minor"] == 2000000
    assert totals["referral_commission_minor"] == 400000  # approved referral terms, prorated per payment
    assert totals["company_share_minor"] == 1600000
    assert totals["gateway_fees_minor"] == 40000
    assert totals["payers"] == 1 and totals["cohort_paid"] == 1
    assert totals["settled_minor"] == 0 and totals["awaiting_settlement_minor"] == 1960000
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT outcome FROM career_notifications WHERE kind='payment_reminder'")
        assert cur.fetchone()[0] == "superseded"

    fake.recon = [{"entity_id": first, "type": "payment", "settled": True, "settlement_id": "setl_1",
                   "settled_at": int(datetime.now(timezone.utc).timestamp())}]
    funnel.sync_settlements(days=1)
    totals = client.get("/career-funnel/dashboard").json()["totals"]
    assert totals["settled_minor"] == 490000 and totals["awaiting_settlement_minor"] == 1470000

    refund_id = "rfnd_fixture1"
    fake.refunds[refund_id] = {"id": refund_id, "payment_id": second, "amount": 1500000, "status": "processed",
                               "created_at": int(datetime.now(timezone.utc).timestamp())}
    assert webhook(client, "refund.processed", "refund", {"id": refund_id}).json()["outcome"] == "recorded"
    totals = client.get("/career-funnel/dashboard").json()["totals"]
    assert totals["net_collected_minor"] == 500000
    assert totals["referral_commission_minor"] == 100000
    assert totals["company_share_minor"] == 400000
    leads = client.get("/career-funnel/leads", params={"q": "Test Person"}).json()
    assert leads["total"] == 1 and leads["leads"][0]["status"] == "partially_paid"
    assert "refund_processed" in [n["kind"] for n in claim(client)]


def test_direct_sale_keeps_the_whole_price_and_month_uses_the_payment_date(setup):
    client, fake, connect = setup
    lead = consulted_lead(client, connect)
    quote_id = client.post(f"/career-funnel/leads/{lead['id']}/quote",
                           json={"offer": "resume_review", "customer_name": "Direct Buyer"}).json()["quote_id"]
    link_id = next(iter(fake.links))
    last_month = datetime.now(funnel.IST).replace(day=1) - timedelta(days=2)
    fake.pay(link_id, 300000, when=last_month)
    assert client.post(f"/career-funnel/quotes/{quote_id}/reconcile").json()["status"] == "paid"
    this_month = client.get("/career-funnel/dashboard").json()["totals"]
    assert this_month["gross_collected_minor"] == 0
    previous = client.get("/career-funnel/dashboard", params={"month": last_month.date().replace(day=1).isoformat()}).json()
    assert previous["totals"]["company_share_minor"] == 300000 and previous["totals"]["referral_commission_minor"] == 0


def test_gateway_failure_leaves_no_phantom_quote(setup):
    client, fake, connect = setup
    lead = consulted_lead(client, connect)
    fake.fail_create = True
    assert client.post(f"/career-funnel/leads/{lead['id']}/quote",
                       json={"offer": "resume_review", "customer_name": "Retry Buyer"}).status_code == 503
    fake.fail_create = False
    assert client.post(f"/career-funnel/leads/{lead['id']}/quote",
                       json={"offer": "resume_review", "customer_name": "Retry Buyer"}).status_code == 200
    assert client.get("/career-funnel/dashboard").json()["quotes"]["open"] == 1


def test_duplicates_search_pagination_erasure_and_delivery_outcomes(setup):
    client, _, connect = setup
    survivor_id = str(uuid4())
    duplicate, _ = enquiry(client, role="Duplicate role")
    pending = client.post("/internal/v1/career-enquiries", headers=SERVICE, json={**duplicate, "merged_into": survivor_id})
    assert pending.status_code == 409 and pending.json()["detail"]["code"] == "pending"
    enquiry(client, role="Survivor role", id=survivor_id)
    merged = client.post("/internal/v1/career-enquiries", headers=SERVICE, json={**duplicate, "merged_into": survivor_id})
    assert merged.json()["duplicate"] and merged.json()["booking_token"] is None
    for index in range(120):
        enquiry(client, role=f"Engineer {index}")
    report = client.get("/career-funnel/dashboard").json()
    assert report["totals"]["enquiries"] == 121 and report["totals"]["qualified"] == 121  # duplicate excluded
    page = client.get("/career-funnel/leads", params={"page_size": 50, "page": 3}).json()
    assert page["total"] == 122 and page["pages"] == 3 and len(page["leads"]) == 22
    assert client.get("/career-funnel/leads", params={"q": "engineer 11"}).json()["total"] == 11
    assert client.get("/career-funnel/leads", params={"status": "duplicate"}).json()["total"] == 1

    erased, _ = enquiry(client, role="Forget me")
    result = client.post("/internal/v1/career-enquiries", headers=SERVICE, json={**erased, "erase": True}).json()
    assert result["erased"] and result["booking_token"] is None
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT target_role, contact_user_id FROM career_funnel_leads WHERE id=%s", (erased["id"],))
        assert cur.fetchone() == ("", None)
        cur.execute("UPDATE career_funnel_leads SET consented_at=NOW()-INTERVAL '200 days', qualified_at=NULL WHERE target_role='Engineer 5'")
    assert funnel.purge_expired()["erased"] == 1

    add_slots(client, [next_half_hour(30)])
    waiting, state = enquiry(client)
    # The slot exists, so this lead was not waitlisted; withdrawing silences everything queued.
    assert book(client, state["booking_token"], next_half_hour(30)).status_code == 200
    note = next(n for n in claim_all(client) if n["lead"]["id"] == waiting["id"])
    assert ack(client, note, "failed").status_code == 200  # retried later
    with connect() as conn, conn.cursor() as cur:
        cur.execute("UPDATE career_notifications SET not_before=NOW() WHERE id=%s", (note["id"],))
    retry = next(n for n in claim_all(client) if n["id"] == note["id"])
    assert ack(client, retry, "window_closed").status_code == 200
    assert client.get("/career-funnel/leads", params={"needs_staff": "true"}).json()["total"] == 1
    client.post("/internal/v1/career-enquiries", headers=SERVICE, json={**waiting, "withdrawn": True})
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT COUNT(*) FROM career_notifications WHERE lead_id=%s AND finished_at IS NULL""",
                    (waiting["id"],))
        assert cur.fetchone()[0] == 0


def test_catalogue_rejects_unapproved_or_invalid_terms(monkeypatch):
    monkeypatch.setenv("CAREER_APPROVED_OFFERS", json.dumps({
        "career_coaching": {"price_minor": 1000050, "approval_reference": "x"},
        "resume_review": {"price_minor": 300000, "referral_commission_minor": 400000, "approval_reference": "x"},
        "mock_interview": {"price_minor": 200000, "approval_reference": "owner-approved 6 Dec"},
        "interview_proxy": {"price_minor": 100000, "approval_reference": "x"},
    }))
    assert list(funnel.approved_catalogue()) == ["mock_interview"]

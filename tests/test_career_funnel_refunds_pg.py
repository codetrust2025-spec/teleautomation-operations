"""Refunds the funnel must not lose: a refund on one sale while another quote is
open, and a refund whose webhook came too early or never came. Also: who is told
that new consultation times opened."""
from datetime import datetime, timezone

from features import career_funnel as funnel
from tests.test_career_funnel_pg import add_slots, consulted_lead, enquiry, next_half_hour, setup, webhook  # noqa: F401


def _quote(client, lead, offer):
    response = client.post(f"/career-funnel/leads/{lead['id']}/quote",
                           json={"offer": offer, "customer_name": "Test Person"})
    assert response.status_code == 200, response.text
    return response.json()["quote_id"]


def _refund(fake, payment_id, amount, refund_id="rfnd_fixture"):
    fake.refunds[refund_id] = {"id": refund_id, "payment_id": payment_id, "amount": amount, "status": "processed",
                               "created_at": int(datetime.now(timezone.utc).timestamp())}
    payment = fake.payments[payment_id]
    payment["amount_refunded"] = payment.get("amount_refunded", 0) + amount
    return refund_id


def _totals(client):
    return client.get("/career-funnel/dashboard").json()["totals"]


def test_a_partial_refund_is_recorded_while_another_quote_is_open(setup):
    client, fake, connect = setup
    lead = consulted_lead(client, connect)
    first = _quote(client, lead, "resume_review")
    link = next(iter(fake.links))
    payment = fake.pay(link, 300000)
    assert client.post(f"/career-funnel/quotes/{first}/reconcile").json()["status"] == "paid"
    _quote(client, lead, "career_coaching")
    refund = _refund(fake, payment, 100000)
    assert webhook(client, "refund.processed", "refund", {"id": refund}).status_code == 200
    assert _totals(client)["net_collected_minor"] == 200000


def test_a_refund_whose_webhook_beat_the_payment_is_still_found(setup):
    client, fake, connect = setup
    lead = consulted_lead(client, connect)
    _quote(client, lead, "resume_review")
    payment = fake.pay(next(iter(fake.links)), 300000)
    refund = _refund(fake, payment, 300000)
    webhook(client, "refund.processed", "refund", {"id": refund})
    funnel.maintenance()
    assert _totals(client)["net_collected_minor"] == 0


def test_a_refund_whose_webhook_never_came_is_found_by_maintenance(setup):
    client, fake, connect = setup
    lead = consulted_lead(client, connect)
    quote = _quote(client, lead, "resume_review")
    payment = fake.pay(next(iter(fake.links)), 300000)
    client.post(f"/career-funnel/quotes/{quote}/reconcile")
    _refund(fake, payment, 300000)
    funnel.maintenance()
    assert _totals(client)["net_collected_minor"] == 0


def test_a_part_paid_quote_still_blocks_another(setup):
    client, fake, connect = setup
    lead = consulted_lead(client, connect)
    quote = _quote(client, lead, "career_coaching")
    fake.pay(next(iter(fake.links)), 500000)
    assert client.post(f"/career-funnel/quotes/{quote}/reconcile").json()["status"] == "partially_paid"
    second = client.post(f"/career-funnel/leads/{lead['id']}/quote",
                         json={"offer": "resume_review", "customer_name": "Test Person"})
    assert second.status_code == 409


def test_a_refund_is_counted_once_however_often_it_is_seen(setup):
    client, fake, connect = setup
    lead = consulted_lead(client, connect)
    quote = _quote(client, lead, "resume_review")
    payment = fake.pay(next(iter(fake.links)), 300000)
    client.post(f"/career-funnel/quotes/{quote}/reconcile")
    refund = _refund(fake, payment, 100000)
    webhook(client, "refund.processed", "refund", {"id": refund})
    funnel.maintenance()
    funnel.maintenance()
    assert _totals(client)["refunds_minor"] == 100000


def test_times_beyond_a_candidates_window_are_not_announced(setup):
    client, _, _ = setup
    enquiry(client)
    assert add_slots(client, [next_half_hour(24 * 20)])["waitlist_notified"] == 0
    assert add_slots(client, [next_half_hour(30)])["waitlist_notified"] == 1

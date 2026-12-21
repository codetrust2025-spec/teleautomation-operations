"""AI Mail Review's queue of interviews without a company, on the real schema (21 Dec 2026).

Every migration is applied to a throwaway schema, bookings live in the real
`candidates_store`, and the queue, an answer and its undo run as the API runs
them. What must hold: a booking without a company is always listed with the
mail behind it, an answer changes that one field of that one booking and
nothing else, a recorded company is never overwritten, and the answer teaches
the resolver only what the mail itself proves.

Invented names, companies and mail only; Kforce is named as a known agency.
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace
from urllib.parse import quote, urlparse
import uuid

import pytest

from core import interview_company_review as review
from features import candidate_store


@pytest.fixture(scope="module")
def schema():
    """One throwaway schema holding every migration, dropped at the end."""
    url = os.getenv("AUDIT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Dedicated PostgreSQL tests run in CI")
    target = urlparse(url)
    assert target.hostname in {"localhost", "127.0.0.1"} and target.path == "/business_ci"
    import psycopg2
    from psycopg2 import sql

    from core.db import connection
    from core.migrations.runner import apply_migrations

    name = "company_review_" + uuid.uuid4().hex
    with psycopg2.connect(url) as conn, conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(connection, "_url_checked", True)
            patch.setattr(connection, "_database_url",
                          f"{url}{'&' if target.query else '?'}options={quote(f'-csearch_path={name}')}")
            apply_migrations()
            yield connection._database_url
    finally:
        assert name.startswith("company_review_") and len(name) == 47
        with psycopg2.connect(url) as conn, conn.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


@pytest.fixture
def db(schema, monkeypatch, tmp_path):
    from core.db import connection

    monkeypatch.setattr(connection, "_url_checked", True)
    monkeypatch.setattr(connection, "_database_url", schema)
    monkeypatch.setattr(candidate_store, "_load_cache", None)
    monkeypatch.setattr(candidate_store, "_load_cache_at", 0.0)
    monkeypatch.setattr(candidate_store, "PROOFS_DIR", str(tmp_path / "proofs"))
    with connection.get_connection() as conn, conn.cursor() as cur:
        for table in ("mail_monitoring_notifications", "candidate_mailboxes", "candidates_store", "recruitment_audit_log"):
            cur.execute(f"DELETE FROM {table}")
    return Data(connection.get_connection)


class Data:
    def __init__(self, connect):
        self.connect = connect
        self.run("INSERT INTO candidate_mailboxes(id, candidate_id, provider, email_address, connection_type) "
                 "VALUES ('mb1', 'c1', 'gmail', 'candidate@test.invalid', 'oauth')")

    def run(self, statement, params=()):
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall() if cur.description else None

    def booking(self, booking_id, *, name="Asha Rao", company="", date="2026-12-15", time="15:00", **fields):
        row = {"id": booking_id, "name": name, "slot_confirmed": True, "date": date, "time": time, "time_end": "",
               "interview_company": company, "interview_role": "Java Developer", "reference": "Owner", "payment": 5000,
               "notes": "keep me", "_store_updated_at": "2026-12-01T00:00:00+00:00", **fields}
        self.run("INSERT INTO candidates_store(id, payload) VALUES (%s, %s::jsonb)", (booking_id, json.dumps(row)))
        candidate_store._load_cache = None
        return row

    def mail(self, message_id, *, sender, subject="Java Developer Interview", body="Please join.", title="", candidate="c1",
             date="2026-12-15", time="03:00 PM", zone="Asia/Kolkata", verified=True):
        domain = sender.split("@")[1]
        self.run("""INSERT INTO mailbox_messages(id, mailbox_id, candidate_id, provider_message_id, provider_thread_id,
                      sender_name, sender_email, subject, sent_at, body_text, authentication_results)
                    VALUES (%s, 'mb1', %s, %s, 't1', 'Meera Shah', %s, %s, '2026-12-10T05:00:00Z', %s, %s)""",
                 (f"m-{message_id}", candidate, message_id, sender, subject, body,
                  f"mx.google.com; dmarc={'pass' if verified else 'fail'} header.from={domain}"))
        reading = {"classification": "interview_confirmed", "classification_source": "ICALENDAR_VERIFIED" if verified else "OLLAMA",
                   "company": {"name": None}, "calendar": {"summary": title},
                   "interview": {"date": date, "time": time, "timezone": zone, "start_date": date, "start_time": time}}
        self.run("""INSERT INTO interview_mail_analyses(id, mailbox_message_id, gmail_message_id, candidate_id, classification,
                      interview_date, interview_time, validation_status, processing_status, structured_result)
                    VALUES (%s, %s, %s, %s, 'interview_confirmed', %s, %s, 'PASSED', 'DONE', %s::jsonb)""",
                 (f"a-{message_id}", f"m-{message_id}", message_id, candidate, date, time, json.dumps(reading)))

    def stored(self, booking_id):
        return self.run("SELECT payload FROM candidates_store WHERE id = %s", (booking_id,))[0][0]

    def audits(self):
        return self.run("SELECT action, actor, previous_value, new_value FROM recruitment_audit_log "
                        "WHERE action LIKE 'INTERVIEW_COMPANY%%' ORDER BY created_at, id", ())


def _pending():
    return {item["booking_id"]: item for item in review.review()["pending"]}


def test_every_booking_without_a_company_is_listed_with_the_mail_behind_it(db):
    db.booking("agency", interview_source_message_id="gm-agency")
    db.mail("gm-agency", sender="meera@kforce.com", subject="Screening call - Java Developer")
    db.booking("proven", interview_source_message_id="gm-proven")
    db.mail("gm-proven", sender="hr@capgemini.com")
    db.booking("placeholder", company="Contract")
    db.booking("the-candidate", company="Asha Rao")
    db.booking("typed-agency", company="Kforce India", interview_booking_source="candidate_booked")
    db.booking("named", company="Contoso Bank")
    db.booking("unconfirmed", slot_confirmed=False)
    pending = _pending()
    assert set(pending) == {"agency", "proven", "placeholder", "the-candidate", "typed-agency"}, \
        "what Daily Ops shows as not specified, and an agency where the hiring company belongs"
    assert pending["typed-agency"]["stored_is"] == "a recruiting agency"
    agency = pending["agency"]
    assert (agency["recruiter"], agency["proposed"]) == ("Kforce", "")
    assert agency["reason"] == "sent by Kforce, a recruiting agency, which does not name its client"
    assert agency["email"]["subject"] == "Screening call - Java Developer" and agency["booked_from"] == "email"
    assert (pending["proven"]["proposed"], pending["proven"]["source"]) == ("Capgemini", "verified sender domain")
    assert pending["placeholder"]["stored"] == "Contract"
    assert pending["placeholder"]["reason"] == "no email is linked to this booking"


def test_a_form_booking_is_matched_only_to_its_own_persons_mail_at_its_own_time(db):
    db.booking("c1", interview_booking_source="candidate_booked")
    db.booking("other-person", name="Ravi Kumar", phone="9000000002")
    db.booking("other-time", time="16:30", canonical_candidate_id="c1")
    # 9:30 in London is 15:00 in India: the match is on the converted time.
    db.mail("gm1", sender="hr@capgemini.com", candidate="c1", time="09:30 AM", zone="Europe/London")
    pending = _pending()
    assert pending["c1"]["proposed"] == "Capgemini" and pending["c1"]["booked_from"] == "form"
    assert pending["other-person"]["email"] is None and pending["other-time"]["email"] is None


def test_two_different_mails_for_one_start_settle_nothing(db):
    db.booking("c1")
    db.mail("gm1", sender="hr@capgemini.com", subject="Interview A")
    db.mail("gm2", sender="hr@wipro.com", subject="Interview B")
    assert _pending()["c1"]["email"] is None


def test_an_answer_changes_one_field_of_one_booking_and_can_be_undone(db):
    db.booking("b1", interview_source_message_id="gm1")
    db.booking("b2", interview_source_message_id="gm1")
    db.mail("gm1", sender="meera@kforce.com")
    before, neighbour = db.stored("b1"), db.stored("b2")

    assert review.record_company("b1", "  Fabrikam   Realty ", actor="admin", evidence="recruiter's call") == {
        "booking_id": "b1", "company": "Fabrikam Realty", "previous": ""}

    after = db.stored("b1")
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert after["interview_company"] == "Fabrikam Realty"
    assert changed <= {"interview_company", "updated_at", "_store_updated_at"}, changed
    assert db.stored("b2") == neighbour
    answer = review.review()
    assert [i["booking_id"] for i in answer["pending"]] == ["b2"]
    assert (answer["recorded"][0]["company"], answer["recorded"][0]["can_undo"]) == ("Fabrikam Realty", True)

    review.undo_company("b1", actor="admin")
    assert db.stored("b1")["interview_company"] == ""
    assert set(_pending()) == {"b1", "b2"} and review.review()["recorded"] == []
    recorded, restored = db.audits()
    assert (recorded[0], recorded[1], recorded[2]) == ("INTERVIEW_COMPANY_RECORDED", "admin", {"company": ""})
    assert recorded[3] == {"company": "Fabrikam Realty", "sender_domain": "", "evidence": "recruiter's call"}
    assert (restored[0], restored[3]) == ("INTERVIEW_COMPANY_RESTORED", {"company": ""})
    with pytest.raises(LookupError):
        review.undo_company("b1", actor="admin")


def test_a_recorded_company_is_never_overwritten(db):
    db.booking("b1", company="Contoso Bank")
    with pytest.raises(review.ReviewError, match="already records Contoso Bank"):
        review.record_company("b1", "Fabrikam Realty", actor="admin")
    # Nor when it lands between the check and the write.
    with pytest.raises(ValueError, match="now records Contoso Bank"):
        candidate_store.set_interview_company("b1", "Fabrikam Realty", expected="")
    assert db.stored("b1")["interview_company"] == "Contoso Bank" and db.audits() == []


def test_an_agency_typed_on_the_form_gives_way_to_the_hiring_company_and_comes_back_on_undo(db):
    db.booking("b1", company="Kforce")
    review.record_company("b1", "Fabrikam Realty", actor="admin")
    assert db.stored("b1")["interview_company"] == "Fabrikam Realty" and _pending() == {}
    review.undo_company("b1", actor="admin")
    assert db.stored("b1")["interview_company"] == "Kforce" and set(_pending()) == {"b1"}


def test_an_answer_changed_since_is_not_undone_over(db):
    db.booking("b1")
    review.record_company("b1", "Fabrikam Realty", actor="admin")
    candidate_store.set_interview_company("b1", "Contoso Bank", expected="Fabrikam Realty")
    assert review.review()["recorded"][0]["can_undo"] is False
    with pytest.raises(ValueError, match="now records Contoso Bank"):
        review.undo_company("b1", actor="admin")
    assert db.stored("b1")["interview_company"] == "Contoso Bank"


@pytest.mark.parametrize(("typed", "why"), [
    ("Kforce India Pvt Ltd", "recruiting agency"), ("Digiverifier", "background checks"), ("Asha Rao", "Enter the hiring"),
    ("Not specified", "Enter the hiring"), ("", "Enter the hiring"),
])
def test_what_is_not_a_hiring_company_is_refused(db, typed, why):
    db.booking("b1")
    with pytest.raises(review.ReviewError, match=why):
        review.record_company("b1", typed, actor="admin")
    assert db.stored("b1")["interview_company"] == "" and db.audits() == []


def test_an_answer_that_is_the_senders_own_name_teaches_its_domain_until_undone(db):
    db.booking("b1", interview_source_message_id="gm1")
    db.mail("gm1", sender="meera@tailspin-toys.com")
    db.booking("b2", interview_source_message_id="gm2")
    db.mail("gm2", sender="ravi@tailspin-toys.com")
    assert _pending()["b2"]["proposed"] == ""
    review.record_company("b1", "Tailspin Toys", actor="admin")
    assert (_pending()["b2"]["proposed"], _pending()["b2"]["source"]) == ("Tailspin Toys", "verified sender domain")
    review.undo_company("b1", actor="admin")
    assert _pending()["b2"]["proposed"] == ""


@pytest.mark.parametrize("sender", ["meera@kforce.com", "meera@tailspin-toys.com"])
def test_a_clients_name_never_becomes_its_agencys(db, sender):
    """"Fabrikam Realty", learned for one booking an agency wrote about, says nothing about the agency's next mail."""
    db.booking("b1", interview_source_message_id="gm1")
    db.booking("b2", interview_source_message_id="gm2")
    db.mail("gm1", sender=sender)
    db.mail("gm2", sender=sender)
    review.record_company("b1", "Fabrikam Realty", actor="admin")
    assert db.audits()[0][3]["sender_domain"] == ""
    assert _pending()["b2"]["proposed"] == ""


def test_known_companies_come_from_what_alerts_stated_never_from_what_was_resolved(db):
    for number, (sender, company, source) in enumerate([
            ("hr@tailspin-toys.com", "Tailspin Toys", None), ("hr@fabrikam.com", "Fabrikam", "sender")]):
        db.run("""INSERT INTO mail_monitoring_notifications(id, candidate_id, candidate_name, sender_email, company_name,
                    company_source, classification, email_subject, gmail_message_id)
                  VALUES (%s, 'c1', 'Asha Rao', %s, %s, %s, 'interview_confirmed', 'Interview', %s)""",
               (f"n{number}", sender, company, source, f"gm{number}"))
    db.booking("b1", interview_source_message_id="gm-bare")
    db.mail("gm-bare", sender="hr@contoso-staff.com")
    db.mail("gm-agency", sender="hr@contoso-staff.com", body="Our client will interview you.")
    db.run("""INSERT INTO mail_monitoring_notifications(id, candidate_id, candidate_name, sender_email, company_name,
                classification, email_subject, gmail_message_id)
              VALUES ('n9', 'c1', 'Asha Rao', 'hr@contoso-staff.com', 'Contoso Staff', 'interview_confirmed', 'Interview', 'gm-agency')""")
    known = review.known_companies()
    assert known.domain_company("tailspin-toys.com") == "Tailspin Toys"
    assert known.domain_company("fabrikam.com") == ""
    # That alert's own mail writes for a client, so its sender is no employer.
    assert known.agencies == {"contoso-staff.com"} and known.domain_company("contoso-staff.com") == ""
    assert _pending()["b1"]["reason"] == "sent by a company that places people with its clients, and names none"


def test_without_a_database_nothing_is_known_and_nothing_fails(monkeypatch):
    from core.db import connection

    monkeypatch.setattr(connection, "use_postgres", lambda: False)
    assert review.known_companies().domain_company("tailspin-toys.com") == ""


# ── the API ─────────────────────────────────────────────────────────────────

@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from core import recruitment_mail_api as routes

    app = FastAPI()
    monkeypatch.setattr(routes, "_guard", lambda: None)
    routes.install_recruitment_mail_routes(app)
    return SimpleNamespace(client=TestClient(app), routes=routes)


def test_only_a_signed_in_operator_reads_or_answers(api, monkeypatch):
    from core import dashboard_auth_vps as auth

    monkeypatch.setattr(auth, "_refresh_dashboard_env_from_file", lambda: None)
    monkeypatch.setenv("DASHBOARD_PASSWORD", "test-password")
    monkeypatch.setenv("DASHBOARD_AUTH_SECRET", "test-secret")
    assert auth.auth_enabled(), "auth must be on or this proves nothing"
    base = "/api/mail-monitoring/company-review"
    assert api.client.get(base).status_code in {401, 403}
    assert api.client.post(f"{base}/b1", json={"company": "Fabrikam"}).status_code in {401, 403}
    assert api.client.post(f"{base}/b1/undo").status_code in {401, 403}


def test_the_api_lists_records_refuses_and_undoes(db, api, monkeypatch):
    monkeypatch.setattr(api.routes, "require_fleet_admin", lambda request: {"username": "owner", "role": "admin"})
    db.booking("b1")
    base = "/api/mail-monitoring/company-review"
    assert [i["booking_id"] for i in api.client.get(base).json()["pending"]] == ["b1"]
    refused = api.client.post(f"{base}/b1", json={"company": "Kforce"})
    assert refused.status_code == 409 and "recruiting agency" in refused.json()["detail"]
    assert api.client.post(f"{base}/nobody", json={"company": "Fabrikam Realty"}).status_code == 404
    assert api.client.post(f"{base}/b1", json={"company": "Fabrikam Realty"}).json()["booking"]["company"] == "Fabrikam Realty"
    assert db.audits()[0][1] == "owner"
    assert api.client.post(f"{base}/b1/undo").json()["booking"]["company"] == ""

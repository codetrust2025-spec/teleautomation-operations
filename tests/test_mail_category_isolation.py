"""Mail Alerts: one category per page (P0, 6 Dec 2026), without a database.

The history endpoint lists one category, the one the page asks for, and
refuses a request that names none: before, it returned a group's Selection and
Interview mail alike, and Selection Related showed fourteen interviews under a
candidate's "Company not identified". The SQL each filter builds is checked
here; the queries themselves run on Postgres in
test_mail_category_isolation_pg.
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import recruitment_mail_api
from core import recruitment_mail_store as store
from core.recruitment_mail_api import install_recruitment_mail_routes


def client(monkeypatch):
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setenv("AI_INTERVIEW_OFFER_TRACKING_ENABLED", "true")
    app = FastAPI()
    install_recruitment_mail_routes(app)
    return TestClient(app)


def test_the_history_endpoint_lists_the_category_the_page_asks_for(monkeypatch):
    asked = []
    monkeypatch.setattr(recruitment_mail_api.store, "list_group_emails",
                        lambda candidate_id, company_key, **kwargs: asked.append((candidate_id, company_key, kwargs)) or [])
    response = client(monkeypatch).get("/api/mail-monitoring/groups/emails?candidate_id=c1&company_key=~ab12&classification_group=Selection")
    assert response.status_code == 200 and response.json()["notifications"] == []
    assert asked == [("c1", "~ab12", {"classification_group": "selection", "filters": {
        "search": None, "classification": None, "priority": None, "is_read": None}})]


def test_the_history_endpoint_refuses_a_request_without_a_known_category(monkeypatch):
    monkeypatch.setattr(recruitment_mail_api.store, "list_group_emails",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not be read")))
    http = client(monkeypatch)
    assert http.get("/api/mail-monitoring/groups/emails?candidate_id=c1&company_key=acme").status_code == 422
    unknown = http.get("/api/mail-monitoring/groups/emails?candidate_id=c1&company_key=acme&classification_group=all")
    assert unknown.status_code == 400 and "selection" in unknown.json()["detail"]


def test_the_two_categories_split_every_tracked_classification():
    assert store.SELECTION_RELATED_CLASSIFICATIONS | store.INTERVIEW_RELATED_CLASSIFICATIONS == store.TRACKED_NOTIFICATION_CLASSIFICATIONS
    assert not store.SELECTION_RELATED_CLASSIFICATIONS & store.INTERVIEW_RELATED_CLASSIFICATIONS
    assert "recruitment_walkin" not in store.SELECTION_RELATED_CLASSIFICATIONS | store.INTERVIEW_RELATED_CLASSIFICATIONS


def test_a_status_filter_stays_inside_the_pages_category():
    clause, params, _ = store.notification_filter_sql({"classification_group": "selection", "classification": "interview_confirmed"})
    assert "classification=%s" in clause
    assert "interview_confirmed" in params
    # ...and the category's own list beside it, so the two together match nothing.
    assert set(store.SELECTION_RELATED_CLASSIFICATIONS) <= set(params)
    assert not set(store.INTERVIEW_RELATED_CLASSIFICATIONS) & (set(params) - {"interview_confirmed"})
    # Without a category the status alone decides, as before.
    _clause, alone, _ = store.notification_filter_sql({"classification": "interview_confirmed"})
    assert [p for p in alone if p in store.TRACKED_NOTIFICATION_CLASSIFICATIONS] == ["interview_confirmed"]


def test_a_mail_with_no_company_is_keyed_by_its_conversation_never_the_shared_empty_key():
    key = store._employer_key_sql("n")
    assert "CASE WHEN" in key and "'~' || left(md5(" in key
    for column in ("n.email_subject", "n.gmail_thread_id", "n.id::text"):
        assert column in key
    # Re:, Fwd: and Reminder: prefixes are one conversation with the mail they answer.
    assert "(re|fw|fwd|reminder)" in key

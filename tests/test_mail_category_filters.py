"""Mail Alerts: the page's filters reach its counters, card histories and download (6 Dec 2026).

The endpoints' contracts, without a database: what each passes to the store.
The queries themselves run on Postgres in test_mail_category_filters_pg,
which reads the downloaded Excel and JSON files back.
"""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import recruitment_mail_api
from core import recruitment_mail_store as store
from core.recruitment_mail_api import install_recruitment_mail_routes

PAGE = Path(__file__).resolve().parents[1] / "dashboard" / "src" / "components" / "MailCategoryPage.jsx"


def client(monkeypatch):
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setenv("AI_INTERVIEW_OFFER_TRACKING_ENABLED", "true")
    app = FastAPI()
    install_recruitment_mail_routes(app)
    return TestClient(app)


def test_the_counters_are_counted_under_the_pages_search_status_and_company(monkeypatch):
    asked = []
    monkeypatch.setattr(recruitment_mail_api.store, "category_counts",
                        lambda filters: asked.append(filters) or {"unread": 1, "opened": 14, "retry": 0, "booking": 0, "all": 15})
    http = client(monkeypatch)
    response = http.get("/api/mail-monitoring/category-counts?classification_group=Selection&company_key=hitachi&search=offer&classification=offer_received")
    assert response.status_code == 200 and response.json()["counts"]["all"] == 15
    assert asked == [{"search": "offer", "classification": "offer_received", "classification_group": "selection", "company_key": "hitachi"}]
    assert http.get("/api/mail-monitoring/category-counts?company_key=hitachi").status_code == 422
    assert http.get("/api/mail-monitoring/category-counts?classification_group=all").status_code == 400


def test_the_download_of_a_category_page_carries_its_company(monkeypatch):
    asked = []
    monkeypatch.setattr(recruitment_mail_api.store, "export_notifications",
                        lambda filters, **kwargs: asked.append((filters, kwargs)) or [])
    http = client(monkeypatch)
    response = http.get("/api/mail-monitoring/export?format=json&view=category&classification_group=selection"
                        "&company_key=hitachi&is_read=false&search=offer")
    assert response.status_code == 200 and response.json()["total_records"] == 0
    (filters, kwargs), = asked
    assert kwargs == {"category_view": True}
    assert (filters["company_key"], filters["classification_group"], filters["is_read"], filters["search"]) == (
        "hitachi", "selection", False, "offer")
    # The all-alerts page's download is unchanged, and a company key outside
    # the category view is refused rather than silently ignored.
    asked.clear()
    assert http.get("/api/mail-monitoring/export?format=json&classification_group=selection").status_code == 200
    assert asked[0][1] == {"category_view": False} and "company_key" not in asked[0][0]
    assert http.get("/api/mail-monitoring/export?format=json&company_key=hitachi").status_code == 400


def test_a_cards_history_is_read_under_the_pages_tab_search_and_status(monkeypatch):
    asked = []
    monkeypatch.setattr(recruitment_mail_api.store, "list_group_emails",
                        lambda candidate_id, company_key, **kwargs: asked.append(kwargs) or [])
    client(monkeypatch).get("/api/mail-monitoring/groups/emails?candidate_id=c1&company_key=hitachi&classification_group=selection"
                            "&is_read=false&search=offer&classification=offer_received&priority=retry_pending")
    assert asked == [{"classification_group": "selection", "filters": {
        "search": "offer", "classification": "offer_received", "priority": "retry_pending", "is_read": False}}]


def test_the_company_filter_is_one_clause_for_every_surface():
    clause, params, _ = store.category_filter_sql({"classification_group": "selection", "company_key": " Hitachi "})
    # The company's employment process (7 Dec 2026): the process it is the
    # key of, or one it takes part in -- picking a client lists its payroll
    # employer's mail too.
    process = store._employer_key_sql()
    assert clause.endswith(f"AND ({process} = %s OR EXISTS (SELECT 1 FROM alias pa WHERE pa.person_id = {store._person_sql()}"
                           f" AND pa.employer_key = %s AND pa.process_key = {process}))")
    assert params[-2:] == ["hitachi", "hitachi"]
    # Without a company it is exactly the page's other filters.
    bare = store.category_filter_sql({"classification_group": "selection", "search": "offer"})
    assert bare == store.notification_filter_sql({"classification_group": "selection", "search": "offer"})


def test_the_servers_tiles_are_the_screens_tiles():
    """`CATEGORY_TILE_FILTERS` counts what the screen's `CATEGORY_TILES` list."""
    source = PAGE.read_text(encoding="utf-8")
    block = re.search(r"export const CATEGORY_TILES = \[(.*?)\n\];", source, re.S).group(1)
    screen = {}
    for tile_id, params in re.findall(r'id: "(\w+)".*?params: \{([^}]*)\}', block):
        screen[tile_id] = {k: (v == "true") if v in ("true", "false") else v
                           for k, v in re.findall(r'(\w+): "([^"]*)"', params)}
    assert screen == store.CATEGORY_TILE_FILTERS



def test_flat_alert_list_can_return_all_tab_counts_in_one_response(monkeypatch):
    asked = []
    monkeypatch.setattr(store, "list_notifications", lambda **_kwargs: ([], 2))
    monkeypatch.setattr(store, "annotate_employment_processes", lambda rows: rows)
    monkeypatch.setattr(store, "notification_tab_counts",
                        lambda filters: asked.append(filters) or {"unread": 2, "retry": 3, "booking": 4, "all": 9})
    http = client(monkeypatch)
    response = http.get("/api/mail-monitoring/notifications", params={
        "search": "example", "classification_group": "selection",
        "is_read": "false", "include_tab_counts": "true",
    })
    assert response.status_code == 200
    assert response.json()["tab_counts"] == {"unread": 2, "retry": 3, "booking": 4, "all": 9}
    assert asked[0]["search"] == "example" and asked[0]["classification_group"] == "selection"
    assert "tab_counts" not in http.get("/api/mail-monitoring/notifications").json()

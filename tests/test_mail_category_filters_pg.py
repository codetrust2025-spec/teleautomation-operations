"""Mail Alerts: every active filter reaches the counters, the cards and the download (6 Dec 2026).

Production, Selection Related, company filter Hitachi: the list held 15
alerts while the counters, the Download menu and the Excel and JSON files
held 71 -- every Selection alert. The counters and the download were read by
`list_notifications` / `export_notifications`, which knew no company key and
searched the stored company name only, while the list read each alert's
company as its evidence proves it and filtered by employer key. And a card
under a tab, search or status filter still counted and listed its whole
history.

Now one clause, `category_filter_sql`, selects for the list, the group cards
and their history, the counters (`category_counts`) and the download
(`export_notifications(category_view=True)`). Checked here through the
endpoints the page calls -- the Excel and JSON files read back -- and over
every company, tab, status and search. Read-only; names are invented.
"""
from __future__ import annotations

import io
import itertools
import re
import xml.etree.ElementTree as ET
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import recruitment_mail_store as store
from core.recruitment_mail_api import install_recruitment_mail_routes
from tests.test_booking_result_filter_pg import MIGRATIONS
from tests.test_booking_result_filter_pg import alerts  # noqa: F401  (fixture)
from tests.test_mail_category_groups_pg import _fresh_company_resolution, schema  # noqa: F401  (fixtures)

SELECTION = sorted(store.SELECTION_RELATED_CLASSIFICATIONS)
INTERVIEW = sorted(store.INTERVIEW_RELATED_CLASSIFICATIONS)
# Stored without a company; its thread proves Hitachi (as `resolved_alert_companies` would).
RESOLVED = {"s-hit-15": ("Hitachi", "gmail_thread")}


def put(connect, alert_id, *, candidate, classification, company=None, subject="Mail", read=True, hours_ago=1,
        priority="normal", booking_status=None, dismissed=False):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO mail_monitoring_notifications(
                   id, candidate_id, candidate_name, gmail_message_id, classification, company_name, sender_email,
                   email_subject, is_read, read_at, dismissed_at, priority, booking_status, email_received_at, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() END, CASE WHEN %s THEN now() END,
                       %s,%s, now() - make_interval(hours => %s), now())""",
            (alert_id, candidate, candidate.title(), "gm-" + alert_id, classification, company, "hr@example.com",
             subject, read, read, dismissed, priority, booking_status, hours_ago),
        )


@pytest.fixture
def mails(schema, monkeypatch):  # noqa: F811
    """Production's shape: 71 Selection alerts, 15 of them Hitachi's -- one
    proven only by its thread -- beside Interview mail, a walk-in audit row
    and a dismissed alert."""
    with schema() as conn, conn.cursor() as cur:
        cur.execute(re.search(r"ALTER TABLE mailbox_messages ADD COLUMN IF NOT EXISTS rfc_message_id[^;]*;",
                              (MIGRATIONS / "014_recruitment_mail_ai_queue.sql").read_text()).group(0))
    monkeypatch.setattr(store, "resolved_alert_companies", lambda cur, **kwargs: dict(RESOLVED))
    hitachi = ["Hitachi", "Hitachi Ltd", "HITACHI"]
    for n in range(14):
        put(schema, f"s-hit-{n:02}", candidate="pooja" if n < 12 else "arun", company=hitachi[n % 3],
            classification=["offer_received", "joining_confirmed", "selection_needs_reading", "document_verification"][n % 4],
            subject=["Offer letter", "Joining date", "Documents pending", "BGV form"][n % 4],
            read=n % 3 != 0, hours_ago=n + 1,
            priority="retry_pending" if n == 5 else "booking_failed" if n == 6 else "normal")
    put(schema, "s-hit-15", candidate="pooja", company=None, classification="offer_received",
        subject="Re: Offer letter", read=False, hours_ago=20)
    others = [("Fractal Analytics", "meera"), ("Contoso", "ravi"), ("Fabrikam", "kiran"), (None, "sana"), ("Northwind", "pooja")]
    for n in range(56):
        company, who = others[n % len(others)]
        put(schema, f"s-oth-{n:02}", candidate=who, company=company, classification=SELECTION[n % len(SELECTION)],
            subject=["Offer letter", "Welcome aboard", "Hitachi referral", "Joining date"][n % 4],
            read=n % 4 != 0, hours_ago=30 + n, priority="retry_pending" if n % 9 == 0 else "normal",
            booking_status="Blocked" if n % 13 == 0 else None)
    for n in range(24):
        put(schema, f"i-{n:02}", candidate=["pooja", "meera", "arun"][n % 3],
            company=["Hitachi", "Fractal Analytics", None, "Contoso"][n % 4], classification=INTERVIEW[n % len(INTERVIEW)],
            subject=["Interview invite", "Re: Interview invite", "Offer discussion"][n % 3], read=n % 2 == 0,
            hours_ago=5 + n, priority="retry_pending" if n % 7 == 0 else "normal")
    put(schema, "w-1", candidate="pooja", company="Hitachi", classification="recruitment_walkin", read=False)
    put(schema, "s-gone", candidate="pooja", company="Hitachi", classification="offer_received", dismissed=True)
    return schema


def client(monkeypatch):
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setenv("AI_INTERVIEW_OFFER_TRACKING_ENABLED", "true")
    app = FastAPI()
    install_recruitment_mail_routes(app)
    return TestClient(app)


def xlsx_ids(content: bytes) -> list[str]:
    """The Notification ID column of the downloaded workbook, header excluded."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    sheet = ET.fromstring(zipfile.ZipFile(io.BytesIO(content)).read("xl/worksheets/sheet1.xml"))
    rows = sheet.findall(".//m:sheetData/m:row", ns)
    first = ["".join(t.text or "" for t in row.find("m:c", ns).iter(f"{{{ns['m']}}}t")) or (row.find("m:c/m:v", ns).text or "")
             for row in rows]
    assert first[0] == "Notification ID"
    return first[1:]


def stored(connect):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, company_name, classification, is_read, read_at, dismissed_at"
                    " FROM mail_monitoring_notifications ORDER BY id")
        return cur.fetchall()


def test_hitachi_lists_counts_and_downloads_the_same_15(mails, monkeypatch):
    """The reproduction, through the endpoints the page calls."""
    http = client(monkeypatch)
    page = "classification_group=selection&company_key=hitachi"
    hitachi = {f"s-hit-{n:02}" for n in range(14)} | {"s-hit-15"}
    listed = http.get(f"/api/mail-monitoring/emails?{page}&limit=100").json()
    assert listed["total"] == 15 and {r["id"] for r in listed["emails"]} == hitachi
    excel = http.get(f"/api/mail-monitoring/export?format=xlsx&view=category&sort=newest&{page}")
    assert excel.status_code == 200
    downloaded = xlsx_ids(excel.content)
    assert len(downloaded) == 15, f"the Excel file holds {len(downloaded)} rows"
    assert set(downloaded) == hitachi
    as_json = http.get(f"/api/mail-monitoring/export?format=json&view=category&sort=newest&{page}").json()
    assert as_json["total_records"] == 15 and {r["notification_id"] for r in as_json["records"]} == hitachi
    counts = http.get(f"/api/mail-monitoring/category-counts?{page}").json()["counts"]
    assert counts["all"] == 15
    cards = http.get(f"/api/mail-monitoring/groups?{page}&group_by=candidate&limit=100").json()["groups"]
    assert sum(int(g["total"]) for g in cards) == 15
    # The alert proven Hitachi by its thread is named as the page names it.
    assert next(r["company"] for r in as_json["records"] if r["notification_id"] == "s-hit-15") == "Hitachi"
    # Every tile of the page agrees with its own list.
    for tile, extra in store.CATEGORY_TILE_FILTERS.items():
        query = "&".join(f"{k}={str(v).lower()}" for k, v in extra.items())
        tile_list = http.get(f"/api/mail-monitoring/emails?{page}&limit=100&{query}").json()
        tile_file = http.get(f"/api/mail-monitoring/export?format=json&view=category&{page}&{query}").json()
        assert counts[tile] == tile_list["total"] == tile_file["total_records"], tile


def test_a_company_key_without_the_category_view_is_refused(mails, monkeypatch):
    response = client(monkeypatch).get("/api/mail-monitoring/export?format=json&classification_group=selection&company_key=hitachi")
    assert response.status_code == 400


def everything(group: str, filters: dict) -> dict:
    """Each surface the page shows or downloads, under one set of filters."""
    base = {k: v for k, v in filters.items() if k not in ("is_read", "priority")}
    tile = next(t for t, extra in store.CATEGORY_TILE_FILTERS.items()
                if extra == {k: filters[k] for k in ("is_read", "priority") if k in filters})
    listed = store.list_category_emails(filters=dict(filters), limit=100)
    assert listed["total"] <= 100
    cards = store.list_notification_groups(filters=dict(filters), by_candidate=True, limit=100)["groups"]
    history = []
    for card in cards:
        rows = store.list_group_emails(card["candidate_id"], card["company_key"], classification_group=group,
                                       filters={k: v for k, v in filters.items() if k not in ("classification_group", "company_key")})
        unread = sum(not r["is_read"] for r in rows)
        assert (int(card["total"]), int(card["unread"])) == (len(rows), unread), (filters, card["candidate_id"], card["company_key"])
        history += [r["id"] for r in rows]
    return {
        "listed": [r["id"] for r in listed["emails"]], "listed_total": listed["total"],
        "count": store.category_counts(base)[tile],
        "download": [r["notification_id"] for r in store.export_notifications(dict(filters), category_view=True)],
        "history": history, "cards_total": sum(int(c["total"]) for c in cards),
    }


@pytest.mark.parametrize("group", ["selection", "interview"])
def test_every_filter_the_page_has_reaches_every_count_list_and_download(mails, group):
    before = stored(mails)
    kinds = set(store.CLASSIFICATION_GROUPS[group])
    companies = [None] + [c["key"] for c in store.list_category_emails(filters={"classification_group": group})["companies"]]
    assert "hitachi" in companies
    statuses = [None, (SELECTION if group == "selection" else INTERVIEW)[0], "offer_received" if group == "selection" else "interview_confirmed"]
    cases = [dict(company=c, tile=t) for c, t in itertools.product(companies, store.CATEGORY_TILE_FILTERS)]
    cases += [dict(company=c, status=s, search=q) for c, s, q in itertools.product([None, "hitachi"], statuses, [None, "hitachi", "offer"])]
    seen_rows = 0
    for case in cases:
        filters = {"classification_group": group, **store.CATEGORY_TILE_FILTERS[case.get("tile", "all")]}
        for name, value in (("company_key", case.get("company")), ("classification", case.get("status")), ("search", case.get("search"))):
            if value:
                filters[name] = value
        got = everything(group, filters)
        ids = set(got["listed"])
        assert got["listed_total"] == got["count"] == len(got["download"]) == got["cards_total"] == len(got["history"]), (filters, {k: (len(v) if isinstance(v, list) else v) for k, v in got.items()})
        assert set(got["download"]) == ids == set(got["history"]), filters
        assert len(got["history"]) == len(set(got["history"])), filters  # one card per mail
        with mails() as conn, conn.cursor() as cur:
            cur.execute("SELECT classification FROM mail_monitoring_notifications WHERE id = ANY(%s)", (sorted(ids),))
            assert {row[0] for row in cur.fetchall()} <= kinds, filters
        seen_rows += len(ids)
    assert seen_rows > 100  # the cases select real rows, not empty sets
    assert stored(mails) == before  # read-only


def test_a_card_under_a_status_counts_and_lists_that_status_only(mails):
    """Before, a status chose the card and the card still counted its whole history."""
    filters = {"classification_group": "selection", "classification": "offer_received", "company_key": "hitachi"}
    cards = store.list_notification_groups(filters=dict(filters), by_candidate=True)["groups"]
    pooja = next(c for c in cards if c["candidate_id"] == "pooja")
    # Three offers stored at Hitachi and the one its thread proves; not her 13 Hitachi mails.
    assert int(pooja["total"]) == 4
    rows = store.list_group_emails("pooja", "hitachi", classification_group="selection",
                                   filters={"classification": "offer_received"})
    assert {r["classification"] for r in rows} == {"offer_received"}
    assert len(rows) == 4
    assert store.category_counts(filters)["all"] == sum(int(c["total"]) for c in cards)


def test_search_finds_the_company_its_evidence_proves_everywhere(mails):
    """Searching "hitachi" counts and downloads the alert stored without a
    company whose thread proves Hitachi, as the list shows it."""
    filters = {"classification_group": "selection", "search": "hitachi"}
    listed = {r["id"] for r in store.list_category_emails(filters=dict(filters), limit=100)["emails"]}
    assert "s-hit-15" in listed
    assert {r["notification_id"] for r in store.export_notifications(dict(filters), category_view=True)} == listed
    assert store.category_counts(filters)["all"] == len(listed)

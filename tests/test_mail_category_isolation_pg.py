"""Mail Alerts: one category per page, at the source (P0, 6 Dec 2026).

Production, Selection Related -> By Candidate -> one candidate -> "Company not
identified" listed 15 emails: 1 Selection and 14 Interview. Two causes, both
in the store, not the screen:

- a group's history and counts were the candidate's whole history with the
  company, Selection and Interview alike (`list_group_emails`, the `hist`
  CTE of `list_notification_groups`), so every Selection card carried the
  candidate's interviews and the other way round -- 46 foreign rows on
  Selection and 61 on Interview, walk-in audit rows among them;
- every mail with no company known shared the key '', so one "Company not
  identified" card held fourteen interviews with eleven employers.

Now a group's counts and history are the page's category only, a mail with
no company is grouped by its conversation, and a status filter of the other
category matches nothing. Read-only throughout: no row, company or read state
is written. Run as the real queries on the real schema (see
test_booking_result_filter_pg); names are invented.
"""
from __future__ import annotations

import random
import re

import pytest

from core import recruitment_mail_store as store
from tests.test_booking_result_filter_pg import MIGRATIONS
from tests.test_booking_result_filter_pg import alerts  # noqa: F401  (fixture)
from tests.test_mail_category_groups_pg import _fresh_company_resolution, schema  # noqa: F401  (fixtures)

SELECTION = store.SELECTION_RELATED_CLASSIFICATIONS
INTERVIEW = store.INTERVIEW_RELATED_CLASSIFICATIONS


@pytest.fixture(autouse=True)
def _no_booking_evidence(monkeypatch):
    monkeypatch.setattr(store, "_booking_companies", lambda: {})


def put(connect, alert_id, *, candidate, classification, company=None, subject=None, thread=None,
        hours_ago=1, read=True, dismissed=False, sender="recruiter@example.com"):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO mail_monitoring_notifications(
                   id, candidate_id, candidate_name, gmail_message_id, gmail_thread_id, classification, company_name,
                   sender_email, email_subject, is_read, read_at, dismissed_at, email_received_at, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() END, CASE WHEN %s THEN now() END,
                       now() - make_interval(hours => %s), now())""",
            (alert_id, candidate, candidate.title(), "gm-" + alert_id, thread, classification, company, sender,
             subject if subject is not None else "Mail " + alert_id, read, read, dismissed, hours_ago),
        )


def stored(connect):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, candidate_id, company_name, classification, is_read, read_at, dismissed_at"
                    " FROM mail_monitoring_notifications ORDER BY id")
        return cur.fetchall()


def history(candidate, key, group):
    return store.list_group_emails(candidate, key, classification_group=group)


@pytest.fixture
def pooja(schema):  # noqa: F811
    """The reproduction: one Selection mail and fourteen interviews, none with a company."""
    put(schema, "s-1", candidate="pooja", classification="selection_needs_reading",
        subject="Fwd: Change joining date request", read=True, hours_ago=100)
    for i in range(14):
        put(schema, f"i-{i:02}", candidate="pooja", classification=("interview_confirmed", "interview_needs_reading",
            "interview_cancelled")[i % 3], subject=f"Round {i} technical discussion", hours_ago=i + 1, read=i % 4 != 0)
    put(schema, "f-offer", candidate="pooja", classification="offer_received", company="Fabrikam", hours_ago=50, read=False)
    put(schema, "f-int", candidate="pooja", classification="interview_confirmed", company="Fabrikam", hours_ago=60, read=False)
    return schema


def test_the_reproduction_lists_the_one_selection_mail_and_none_of_the_fourteen_interviews(pooja):
    before = stored(pooja)
    groups = store.list_notification_groups(filters={"classification_group": "selection"}, by_candidate=True)["groups"]
    cards = {(g["company_name"] or "Company not identified"): g for g in groups if g["candidate_id"] == "pooja"}
    assert set(cards) == {"Fabrikam", "Company not identified"}
    unknown = cards["Company not identified"]
    assert unknown["company_key"].startswith("~")
    assert (unknown["total"], unknown["unread"], unknown["category_total"]) == (1, 0, 1)
    assert [r["id"] for r in history("pooja", unknown["company_key"], "selection")] == ["s-1"]
    assert (cards["Fabrikam"]["total"], cards["Fabrikam"]["unread"]) == (1, 1)
    assert [r["id"] for r in history("pooja", "fabrikam", "selection")] == ["f-offer"]
    # The old shared key holds nothing any more.
    assert history("pooja", "", "selection") == []
    # Interview Related: each interview on its own conversation's card, Fabrikam's on Fabrikam's;
    # the Selection mail on none of them.
    interview = [g for g in store.list_notification_groups(filters={"classification_group": "interview"}, by_candidate=True)["groups"]
                 if g["candidate_id"] == "pooja"]
    assert len(interview) == 15 and sum(g["total"] for g in interview) == 15
    listed = [r["id"] for g in interview for r in history("pooja", g["company_key"], "interview")]
    assert sorted(listed) == sorted([f"i-{i:02}" for i in range(14)] + ["f-int"])
    # Nothing was written: no company, no read state.
    assert stored(pooja) == before


def test_mail_with_no_company_is_grouped_by_its_conversation(schema):  # noqa: F811
    bgv = "Invitation - Digital Employment BGV_RH1001"
    put(schema, "b-1", candidate="sakthi", classification="selection_needs_reading", subject=bgv, thread="t-1", hours_ago=9)
    put(schema, "b-2", candidate="sakthi", classification="selection_needs_reading", subject="Reminder: " + bgv, thread="t-2", hours_ago=5)
    put(schema, "b-3", candidate="sakthi", classification="selection_needs_reading", subject="RE: " + bgv, thread="t-3", hours_ago=4)
    put(schema, "b-4", candidate="sakthi", classification="background_verification", subject="Fwd: Re: " + bgv, thread="t-4", hours_ago=3)
    put(schema, "o-1", candidate="sakthi", classification="offer_received", subject="Offer for Developer", thread="t-9", hours_ago=2)
    # No subject: the thread, then the alert itself.
    put(schema, "n-1", candidate="sakthi", classification="document_verification", subject="", thread="t-7", hours_ago=8)
    put(schema, "n-2", candidate="sakthi", classification="document_verification", subject="", thread="t-7", hours_ago=7)
    put(schema, "n-3", candidate="sakthi", classification="document_verification", subject="", hours_ago=6)
    put(schema, "n-4", candidate="sakthi", classification="document_verification", subject="  ", hours_ago=6)
    # Another candidate's mail with the same subject is that candidate's own card.
    put(schema, "x-1", candidate="meera", classification="selection_needs_reading", subject=bgv, hours_ago=1)
    groups = store.list_notification_groups(filters={"classification_group": "selection"}, by_candidate=True)["groups"]
    cards = sorted(sorted(r["id"] for r in history(g["candidate_id"], g["company_key"], "selection")) for g in groups)
    assert cards == [["b-1", "b-2", "b-3", "b-4"], ["n-1", "n-2"], ["n-3"], ["n-4"], ["o-1"], ["x-1"]]
    sakthi = {g["latest_subject"]: g for g in groups if g["candidate_id"] == "sakthi"}
    assert (sakthi["Fwd: Re: " + bgv]["total"], sakthi["Offer for Developer"]["total"]) == (4, 1)
    assert all(g["company_key"].startswith("~") and not g["company_name"] for g in groups)


def test_a_named_company_keeps_its_card_whatever_the_subject(schema):  # noqa: F811
    put(schema, "c-1", candidate="ravi", classification="offer_received", company="Contoso", subject="Offer letter", hours_ago=2)
    put(schema, "c-2", candidate="ravi", classification="joining_confirmed", subject="Re: Offer letter", hours_ago=1)
    groups = store.list_notification_groups(filters={"classification_group": "selection"}, by_candidate=True)["groups"]
    assert sorted((g["company_name"] or "", g["total"]) for g in groups) == [("", 1), ("Contoso", 1)]


def test_a_status_of_the_other_category_matches_nothing(pooja):
    other = {"classification_group": "selection", "classification": "interview_confirmed"}
    assert store.list_notification_groups(filters=dict(other))["groups"] == []
    assert store.list_category_emails(filters=dict(other))["total"] == 0
    assert store.count_notifications(dict(other)) == 0
    assert store.export_notifications(dict(other)) == []
    rows, total = store.list_notifications(filters=dict(other))
    assert (rows, total) == ([], 0)
    # The page's own status still finds its mail.
    own = {"classification_group": "selection", "classification": "offer_received"}
    assert [r["id"] for r in store.list_category_emails(filters=own)["emails"]] == ["f-offer"]
    assert store.count_notifications(dict(own)) == 1


@pytest.fixture
def everyone(schema):  # noqa: F811
    """Fifteen candidates, a seeded mix of every tracked kind, walk-in audit
    rows, dismissed alerts, name variants and mail with no company."""
    # The download also reads the mail's RFC id (migration 014).
    with schema() as conn, conn.cursor() as cur:
        cur.execute(re.search(r"ALTER TABLE mailbox_messages ADD COLUMN IF NOT EXISTS rfc_message_id[^;]*;",
                              (MIGRATIONS / "014_recruitment_mail_ai_queue.sql").read_text()).group(0))
    rng = random.Random(7)
    kinds = sorted(SELECTION | INTERVIEW) + ["recruitment_walkin"]
    companies = [None, None, "Contoso", "Contoso Pvt Ltd", "Fabrikam", "Northwind Traders", "northwind traders."]
    subjects = ["Round 1", "Re: Round 1", "Offer", "Reminder: BGV form", "BGV form", "Joining", "", "Fwd: Offer"]
    for c in range(15):
        for m in range(rng.randint(2, 12)):
            put(schema, f"e-{c:02}-{m:02}", candidate=f"cand{c:02}", classification=rng.choice(kinds),
                company=rng.choice(companies), subject=rng.choice(subjects), thread=rng.choice([None, f"t-{c}-{m % 3}"]),
                hours_ago=rng.randint(1, 900), read=rng.random() < 0.6, dismissed=rng.random() < 0.08)
    return schema


@pytest.mark.parametrize("group", ["selection", "interview"])
def test_every_candidates_every_group_holds_its_own_category_only(everyone, group):
    kinds = store.CLASSIFICATION_GROUPS[group]
    before = stored(everyone)
    with everyone() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, is_read FROM mail_monitoring_notifications WHERE dismissed_at IS NULL AND classification = ANY(%s)",
                    (sorted(kinds),))
        expected = dict(cur.fetchall())
        cur.execute("SELECT count(*) FROM mail_monitoring_notifications WHERE classification <> ALL(%s)", (sorted(kinds),))
        assert cur.fetchone()[0] > 20  # the other category and walk-in rows are there to leak
    result = store.list_notification_groups(filters={"classification_group": group}, by_candidate=True, limit=100)
    assert result["total"] == len({g["candidate_id"] for g in result["groups"]})
    seen: list[str] = []
    for g in result["groups"]:
        rows = history(g["candidate_id"], g["company_key"], group)
        assert rows, g
        assert {r["classification"] for r in rows} <= kinds, (g["candidate_id"], g["company_key"])
        unread = sum(not r["is_read"] for r in rows)
        assert (g["total"], g["unread"], g["read"]) == (len(rows), unread, len(rows) - unread)
        assert (g["category_total"], g["category_unread"], g["category_read"]) == (g["total"], g["unread"], g["read"])
        assert g["latest_classification"] in kinds
        seen += [r["id"] for r in rows]
    # Every visible mail of the category on exactly one card, and nothing else.
    assert sorted(seen) == sorted(expected)
    # The page's counters, its per-email list and its download agree with the cards.
    assert store.count_notifications({"classification_group": group}) == len(expected)
    emails = store.list_category_emails(filters={"classification_group": group}, limit=100)
    assert emails["total"] == len(expected) and {r["classification"] for r in emails["emails"]} <= kinds
    assert sorted(r["notification_id"] for r in store.export_notifications({"classification_group": group})) == sorted(expected)
    unread_tab = store.list_notification_groups(filters={"classification_group": group, "is_read": False}, by_candidate=True, limit=100)
    assert sum(g["unread"] for g in unread_tab["groups"]) == sum(not v for v in expected.values())
    # Reading writes nothing.
    assert stored(everyone) == before


@pytest.mark.parametrize("group", ["selection", "interview"])
def test_main_alert_tab_counts_match_each_flat_filtered_list(pooja, group):
    before = stored(pooja)
    base = {"classification_group": group, "search": "discussion"}
    tabs = {
        "unread": {"is_read": False},
        "retry": {"priority": "retry_pending"},
        "booking": {"priority": store.BOOKING_FAILED_PRIORITY},
        "all": {},
    }
    assert store.notification_tab_counts({**base, "is_read": True}) == {
        name: store.list_notifications(filters={**base, **extra}, limit=1)[1]
        for name, extra in tabs.items()
    }
    assert stored(pooja) == before

"""One employer is one company in Mail Alerts, however its mail spells it.

Name variants were joined per candidate and only by shared words or domain, so
"TCS" and "Tata Consultancy Services" stood as two cards for one candidate and
two entries in the company menu, and picking one listed half the mail. Run as
the real queries on the real schema.
"""
import re

from core import recruitment_mail_store as store
from tests.test_booking_result_filter_pg import MIGRATIONS
from tests.test_booking_result_filter_pg import alerts  # noqa: F401  (fixture)
from tests.test_employment_process_pg import ledger  # noqa: F401  (fixture)
from tests.test_mail_category_groups_pg import _fresh_company_resolution, add, schema  # noqa: F401  (fixtures)

FULL = "tata consultancy services"
INTERVIEW = {"classification_group": "interview"}


def _seed(schema):  # noqa: F811
    for alert_id, candidate, company in (
        ("t-1", "asha", "TCS"), ("t-2", "asha", "Tata Consultancy Services Limited"),
        ("t-3", "bala", "TCS"), ("t-4", "chitra", "Tata Consultancy Services"),
        ("o-1", "asha", "Northwind"),
    ):
        add(schema, alert_id, candidate=candidate, company=company, hours_ago=int(alert_id[-1]),
            classification="interview_confirmed")


def test_the_menu_names_each_employer_once(schema):  # noqa: F811
    _seed(schema)
    companies = store.list_notification_groups(filters=INTERVIEW)["companies"]
    assert {(c["key"], c["name"], c["count"]) for c in companies} == {
        (FULL, "Tata Consultancy Services", 4), ("northwind", "Northwind", 1)}


def test_a_candidates_two_spellings_are_one_card(schema):  # noqa: F811
    _seed(schema)
    cards = [g for g in store.list_notification_groups(filters=INTERVIEW)["groups"] if g["candidate_id"] == "asha"]
    assert {(g["company_key"], g["total"]) for g in cards} == {(FULL, 2), ("northwind", 1)}


def test_the_list_the_counter_and_the_download_agree_for_it(schema):  # noqa: F811
    with schema() as conn, conn.cursor() as cur:
        cur.execute(re.search(r"ALTER TABLE mailbox_messages ADD COLUMN IF NOT EXISTS rfc_message_id[^;]*;",
                              (MIGRATIONS / "014_recruitment_mail_ai_queue.sql").read_text()).group(0))
    _seed(schema)
    filters = {**INTERVIEW, "company_key": FULL}
    listed = store.list_category_emails(filters=filters, limit=50)
    assert {r["id"] for r in listed["emails"]} == {"t-1", "t-2", "t-3", "t-4"}
    assert listed["total"] == store.category_counts(filters)["all"] == 4
    assert len(store.export_notifications(filters=filters, category_view=True)) == 4


def test_a_name_the_directory_does_not_know_is_left_alone(schema):  # noqa: F811
    # Two unrelated companies that share a first letter run are never joined,
    # and a skill's name ("Oracle") is not taken for the employer.
    add(schema, "x-1", candidate="asha", company="Tessell", hours_ago=1, classification="interview_confirmed")
    add(schema, "x-2", candidate="asha", company="Tesco", hours_ago=2, classification="interview_confirmed")
    add(schema, "x-3", candidate="asha", company="Oracle", hours_ago=3, classification="interview_confirmed")
    keys = {c["key"] for c in store.list_notification_groups(filters=INTERVIEW)["companies"]}
    assert keys == {"tessell", "tesco", "oracle"}


def test_stored_names_are_not_rewritten(schema):  # noqa: F811
    _seed(schema)
    store.list_notification_groups(filters=INTERVIEW)
    with schema() as conn, conn.cursor() as cur:
        cur.execute("SELECT company_name FROM mail_monitoring_notifications WHERE id IN ('t-1','t-2') ORDER BY id")
        assert [r[0] for r in cur.fetchall()] == ["TCS", "Tata Consultancy Services Limited"]


def test_an_answer_given_under_an_old_spelling_still_applies(ledger):  # noqa: F811
    # An operator once said TCS belongs to Northwind's process. TCS now reads
    # under the employer's full name; the answer must not be lost with the key.
    add(ledger, "t-1", candidate="asha", company="TCS", hours_ago=1, classification="interview_confirmed")
    add(ledger, "o-1", candidate="asha", company="Northwind", hours_ago=2, classification="interview_confirmed")
    assert len(store.list_notification_groups(filters=INTERVIEW)["groups"]) == 2
    with ledger() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO employment_relationship_decisions(id, person_id, member_key, other_key, decision, decided_by)
                       VALUES ('d-1', 'asha', 'tcs', 'northwind', 'merge', 'admin')""")
    store.clear_resolved_companies()
    (card,) = store.list_notification_groups(filters=INTERVIEW)["groups"]
    assert card["total"] == 2


def test_joined_spelling_across_candidates_keeps_every_alert(schema):  # noqa: F811
    with schema() as conn, conn.cursor() as cur:
        cur.execute(re.search(r"ALTER TABLE mailbox_messages ADD COLUMN IF NOT EXISTS rfc_message_id[^;]*;",
                              (MIGRATIONS / "014_recruitment_mail_ai_queue.sql").read_text()).group(0))
    for i in range(5):
        add(schema, f"b-{i}", candidate="asha" if i < 3 else "bala",
            company="Bahwan Cybertek" if i < 3 else "BahwanCybertek", hours_ago=i + 1,
            classification="interview_confirmed")
    companies = store.list_notification_groups(filters=INTERVIEW)["companies"]
    assert [(c["key"], c["name"], c["count"]) for c in companies] == [
        ("bahwan cybertek", "Bahwan Cybertek", 5)]
    filters = {**INTERVIEW, "company_key": "bahwan cybertek"}
    emails = store.list_category_emails(filters=filters, limit=50)["emails"]
    assert {r["id"] for r in emails} == {f"b-{i}" for i in range(5)}
    assert store.category_counts(filters)["all"] == 5
    assert len(store.export_notifications(filters=filters, category_view=True)) == 5

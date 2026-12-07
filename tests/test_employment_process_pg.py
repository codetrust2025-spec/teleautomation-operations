"""Employment processes on Mail Alerts, through the real queries on the real schema (7 Dec 2026).

The owner's report, Selection Related -> By Candidate, one candidate:

    VHS Professional Services -- 7 emails   TCS -- 1 email
    Company not identified    -- 1 email    Tata Electronics -- 1 email
    Total: 4 companies, 10 emails

when the mail showed one employment process (payroll employer VHS, client
TCS, 9 emails, a joining date) and one mail from a company that only shares a
word with the client, to be merged only on evidence. The same shape here with
invented people, companies and domains: the cards, the card's history, the
counters, the company filter and the Excel/JSON download all read one
process; the namesake waits in AI Mail Review; a review merges or separates
and is audited; the ledger records the grouping and every change to it. No
alert, company or classification is ever written.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import recruitment_mail_store as store
from core.recruitment_mail_api import install_recruitment_mail_routes
from tests.test_booking_result_filter_pg import MIGRATIONS, _create_table
from tests.test_booking_result_filter_pg import alerts  # noqa: F401  (fixture)
from tests.test_mail_category_groups_pg import _fresh_company_resolution, schema  # noqa: F401  (fixtures)

T0 = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
PAYROLL = "Northwind Professional Services Pvt. Ltd"
NW = "northwind professional services"


@pytest.fixture(autouse=True)
def _no_booking_evidence(monkeypatch):
    monkeypatch.setattr(store, "_booking_companies", lambda: {})


@pytest.fixture
def ledger(schema):  # noqa: F811
    """The review answers, the process ledger (migration 042) and the audit log (001)."""
    with schema() as conn, conn.cursor() as cur:
        cur.execute(_create_table("001_recruitment_mail_tracking.sql", "recruitment_audit_log"))
        cur.execute((MIGRATIONS / "042_employment_processes.sql").read_text(encoding="utf-8"))
        cur.execute(_create_table("001_recruitment_mail_tracking.sql", "mailbox_attachments").replace(" ON DELETE CASCADE", ""))
        # The download reads each mail's RFC id and attachments too.
        cur.execute(re.search(r"ALTER TABLE mailbox_messages ADD COLUMN IF NOT EXISTS rfc_message_id[^;]*;",
                              (MIGRATIONS / "014_recruitment_mail_ai_queue.sql").read_text()).group(0))
    return schema


def put(connect, alert_id, *, candidate, classification, company=None, sender, subject, body, days, thread=None, read=True):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO mail_monitoring_notifications(
                   id, candidate_id, candidate_name, candidate_email, gmail_message_id, gmail_thread_id, classification,
                   company_name, sender_email, email_subject, is_read, email_received_at, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (alert_id, candidate, candidate.title() + " Kumar", candidate + "@example.com", "gm-" + alert_id,
             thread or "th-" + alert_id, classification, company, sender, subject, read,
             T0 + timedelta(days=days), T0 + timedelta(days=days)),
        )
        cur.execute(
            """INSERT INTO mailbox_messages(id, mailbox_id, candidate_id, provider_message_id, provider_thread_id,
                   sender_email, subject, body_text)
               VALUES (%s, 'mb-1', %s, %s, %s, %s, %s, %s)""",
            ("mm-" + alert_id, candidate, "gm-" + alert_id, thread or "th-" + alert_id, sender, subject, body),
        )


@pytest.fixture
def ravi(ledger):
    """Seven payroll-employer mails, the client's one, one naming no company, one from a namesake; and another
    candidate's own mail with the same client."""
    hr = "hr@northwindpro.example"
    rows = [
        ("n1", "offer_received", PAYROLL, hr, "Northwind Professional_ Offer of Employment_Ravi Kumar",
         "Hi Ravi Kumar, Congratulations! We are pleased to offer you employment in Northwind Professional Services "
         "Pvt. Ltd. You will be deployed at our client CCS, Pune. Your Date of Joining 10th Nov 2026.", 0, "th-n1"),
        ("n2", "joining_date_updated", PAYROLL, hr, "RE: Northwind Professional_ Offer of Employment_Ravi Kumar",
         "Hi Ravi, please consider the revised Date of Joining: 17th November 2026.", 1, "th-n1"),
        ("n3", "background_verification", PAYROLL, hr, "BGV Form Completion",
         "Hi Ravi, Please find attached BGV form.", 2, None),
        ("n4", "onboarding_started", PAYROLL, hr, "Onboarding documents",
         "Hi Ravi, as part of the onboarding please upload your documents.", 3, None),
        ("n5", "document_verification", PAYROLL, hr, "Documents received", "Hi Ravi, we have received your documents.", 4, None),
        ("n6", "hr_confirmation", PAYROLL, hr, "Joining formalities", "Hi Ravi, please carry your ID on day one.", 5, None),
        ("n7", "joining_confirmed", PAYROLL, hr, "Joining instructions",
         "Hi Ravi, report to the CCS client location on your date of joining.", 6, None),
        ("c1", "onboarding_started", "CCS", "onboarding@ccs.example", "Welcome to CCS - pre-onboarding",
         "Dear Ravi, welcome aboard. Contoso Consultancy Services Limited, Pune.", 7, None),
        ("u1", "joining_confirmed", None, "priya.recruits@example.com", "Joining date confirmation",
         "Hi Ravi, confirming your joining on 17 November 2026.", 8, None),
        ("t1", "job_selection_confirmed", "Contoso Electronics", "talent@contosoelectronics.example",
         "Your application at Contoso Electronics",
         "Dear Ravi, you have been selected for the next stage at Contoso Electronics.", 9, None),
    ]
    for alert_id, kind, company, sender, subject, body, days, thread in rows:
        put(ledger, alert_id, candidate="ravi", classification=kind, company=company, sender=sender,
            subject=subject, body=body, days=days, thread=thread, read=alert_id != "t1")
    put(ledger, "m1", candidate="meera", classification="offer_received", company="CCS", sender="offers@ccs.example",
        subject="Offer letter", body="Your offer letter from CCS is attached.", days=3)
    return ledger


def stored(connect):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id, candidate_id, company_name, company_source, classification, candidate_status, is_read
                         FROM mail_monitoring_notifications ORDER BY id""")
        return cur.fetchall()


def selection_cards(**filters):
    return store.list_notification_groups(filters={"classification_group": "selection", **filters}, by_candidate=True)["groups"]


def ravis(groups):
    return {g["company_key"]: g for g in groups if g["candidate_id"] == "ravi"}


def client(monkeypatch):
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setenv("AI_INTERVIEW_OFFER_TRACKING_ENABLED", "true")
    app = FastAPI()
    install_recruitment_mail_routes(app)
    return TestClient(app)


def test_one_process_of_nine_mails_and_one_unverified_association(ravi):
    before = stored(ravi)
    cards = ravis(selection_cards())
    assert set(cards) == {NW, "contoso electronics"}
    job = cards[NW]
    assert job["total"] == 9 and job["company_name"] == PAYROLL
    process = job["process"]
    assert process["merged"] and process["label"] == f"Payroll employer: {PAYROLL} · Client: CCS"
    assert process["joining_date"] == "2026-11-17"
    assert {(m["key"], m["role"], m["total"]) for m in process["members"]} == {
        (NW, "Payroll employer", 7), ("ccs", "Client", 1), (process["members"][-1]["key"], "Company not identified", 1)}
    assert process["evidence"] and not process["association"]
    namesake = cards["contoso electronics"]
    assert namesake["total"] == 1 and not namesake["process"]["merged"]
    assert namesake["process"]["association"]["process_key"] == NW
    assert any("Contoso" in e for e in namesake["process"]["association"]["evidence"])
    # The card's history is the process's nine mails, each with its company's role.
    history = store.list_group_emails("ravi", NW, classification_group="selection")
    assert sorted(r["id"] for r in history) == ["c1", "n1", "n2", "n3", "n4", "n5", "n6", "n7", "u1"]
    assert {r["id"]: r["process_role"] for r in history}["c1"] == "Client"
    # Meera's own mail with the client is her own card.
    assert [g["total"] for g in selection_cards() if g["candidate_id"] == "meera"] == [1]
    # Nothing was written.
    assert stored(ravi) == before


def test_the_company_filter_counters_and_download_read_the_same_processes(ravi, monkeypatch):
    # Picking the client lists the whole process it takes part in, and the other candidate's own mail with it.
    picked = selection_cards(company_key="ccs")
    assert sorted((g["candidate_id"], g["company_key"], g["total"]) for g in picked) == [("meera", "ccs", 1), ("ravi", NW, 9)]
    counts = store.category_counts({"classification_group": "selection", "company_key": "ccs"})
    assert counts["all"] == 10 and counts["unread"] == 0
    # The options are companies, each once.
    options = store.list_notification_groups(filters={"classification_group": "selection"})["companies"]
    assert {o["key"] for o in options} == {NW, "ccs", "contoso electronics"}
    http = client(monkeypatch)
    page = "classification_group=selection&company_key=ccs&view=category"
    payload = json.loads(http.get(f"/api/mail-monitoring/export?format=json&{page}").content)
    records = {r["notification_id"]: r for r in payload["records"]}
    assert len(records) == 10
    # The mail keeps its own company; its process says what it is part of.
    assert records["c1"]["company"] == "CCS"
    assert records["c1"]["employment_process"]["role"] == "Client"
    assert records["c1"]["employment_process"]["relationship"] == "Confirmed process"
    assert records["n1"]["employment_process"]["label"] == f"Payroll employer: {PAYROLL} · Client: CCS"
    assert records["m1"]["employment_process"] is None  # one company, nothing to group
    workbook = zipfile.ZipFile(io.BytesIO(http.get(f"/api/mail-monitoring/export?format=xlsx&{page}").content))
    shared = workbook.read("xl/sharedStrings.xml").decode() if "xl/sharedStrings.xml" in workbook.namelist() else ""
    sheet = workbook.read("xl/worksheets/sheet1.xml").decode() + shared
    assert "Employment Process" in sheet and "Payroll employer" in sheet


def test_the_namesake_waits_in_ai_mail_review_and_an_answer_is_audited(ravi, monkeypatch):
    http = client(monkeypatch)
    pending = http.get("/api/mail-monitoring/relationships").json()["pending"]
    assert [(p["person_id"], p["company_key"], p["process_key"], p["mails"], p["process_mails"]) for p in pending] == [
        ("ravi", "contoso electronics", NW, 1, 9)]
    before = stored(ravi)
    answer = {"person_id": "ravi", "member_key": "contoso electronics", "other_key": NW, "decision": "merge",
              "note": "Same requisition"}
    assert http.post("/api/mail-monitoring/relationships/decision", json=answer).json()["decision"]["decision"] == "merge"
    cards = ravis(selection_cards())
    assert set(cards) == {NW} and cards[NW]["total"] == 10
    assert any("AI Mail Review" in e for e in cards[NW]["process"]["evidence"])
    assert http.get("/api/mail-monitoring/relationships").json()["pending"] == []
    # Answering again replaces it: separate, and the namesake is not even suggested any more.
    http.post("/api/mail-monitoring/relationships/decision", json={**answer, "decision": "separate"})
    cards = ravis(selection_cards())
    assert set(cards) == {NW, "contoso electronics"} and not cards["contoso electronics"]["process"]["association"]
    with ravi() as conn, conn.cursor() as cur:
        cur.execute("SELECT action, candidate_id, new_value->>'decision' FROM recruitment_audit_log ORDER BY created_at, id")
        audit = cur.fetchall()
        cur.execute("SELECT decision, decided_by FROM employment_relationship_decisions ORDER BY decided_at")
        decided = cur.fetchall()
    assert sorted(audit) == [("EMPLOYMENT_RELATIONSHIP_DECIDED", "ravi", "merge"), ("EMPLOYMENT_RELATIONSHIP_DECIDED", "ravi", "separate")]
    assert [d[0] for d in decided] == ["merge", "separate"]
    assert stored(ravi) == before
    # Nonsense is refused.
    assert http.post("/api/mail-monitoring/relationships/decision", json={**answer, "decision": "maybe"}).status_code == 400
    assert http.post("/api/mail-monitoring/relationships/decision", json={**answer, "member_key": "nobody"}).status_code == 404


def test_the_ledger_records_the_history_once_and_audits_each_change(ravi):
    before = stored(ravi)
    dry = store.sync_employment_processes(dry_run=True)
    assert (dry["recorded"], dry["changed"], dry["released"]) == (4, 0, 0)
    with ravi() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM employment_process_members")
        assert cur.fetchone()[0] == 0  # a dry run writes nothing
    first = store.sync_employment_processes()
    assert first["recorded"] == 4
    with ravi() as conn, conn.cursor() as cur:
        cur.execute("SELECT member_key, process_key, role, relation FROM employment_process_members ORDER BY member_key")
        rows = cur.fetchall()
    assert [(r[1], r[2], r[3]) for r in rows if not r[0].startswith("~")] == [
        (NW, "Client", "member"), (NW, "Employer", "unverified"), (NW, "Payroll employer", "member")]
    # Again: nothing changed, nothing written.
    again = store.sync_employment_processes()
    assert (again["recorded"], again["changed"], again["released"], again["unchanged"]) == (0, 0, 0, 4)
    # A new mail that ties the namesake to the job: the change is audited.
    put(ravi, "t2", candidate="ravi", classification="offer_received", company="Contoso Electronics",
        sender="talent@contosoelectronics.example", subject="Offer for the CCS project",
        body="Dear Ravi, this offer is for the CCS project, deployed at our client CCS.", days=10)
    changed = store.sync_employment_processes()
    assert changed["changed"] == 1
    with ravi() as conn, conn.cursor() as cur:
        cur.execute("SELECT action FROM recruitment_audit_log ORDER BY created_at, id")
        actions = [r[0] for r in cur.fetchall()]
    assert actions.count("EMPLOYMENT_PROCESS_MEMBER_RECORDED") == 4
    assert actions.count("EMPLOYMENT_PROCESS_MEMBER_CHANGED") == 1
    assert [r for r in stored(ravi) if r[0] != "t2"] == before


def test_the_live_shape_through_the_store_a_vendor_mail_and_the_persons_own_name(ravi, monkeypatch):
    """Production, 7 Dec 2026: a vendor's DigiLocker request filed under the payroll employer, and interviews stored
    under the candidate's own name. The payroll employer showed as a background-check company that joined nothing,
    its client and the company-less mail as unverified, and AI Mail Review asked about every employer that
    interviewed the candidate ("mentions Ravi Kumar")."""
    extra = [
        ("n8", "document_verification", PAYROLL, "bgv.request@securitas-india.com", "Education Verification - DigiLocker",
         "Dear Ravi Kumar, please share your DigiLocker consent.", 6),
        ("p1", "interview_confirmed", "Ravi Kumar", "talent@questgadgets.example", "L1 Interview-ServiceNow-RAVI KUMAR",
         "Dear Ravi Kumar, your interview is confirmed.", -60),
        ("p2", "interview_confirmed", "Ravi Kumar", "hr@ananta.example", "Ravi Kumar- Screening",
         "Hi, screening call with Ravi Kumar at 3 PM.", -59),
        ("a1", "interview_confirmed", "Adatum", "hr@adatum.example", "Invitation: Interview with Ravi Kumar",
         "Interview with Ravi Kumar for the developer role.", -40),
        ("p3", "interview_confirmed", "Ravi Kumar", "hr@adatum.example", "Second round - Ravi Kumar",
         "Hi Ravi Kumar, your second round is confirmed.", -38),
    ]
    for alert_id, kind, company, sender, subject, body, days in extra:
        put(ravi, alert_id, candidate="ravi", classification=kind, company=company, sender=sender,
            subject=subject, body=body, days=days)
    before = stored(ravi)
    job = ravis(selection_cards())[NW]
    assert job["total"] == 10
    assert job["process"]["label"] == f"Payroll employer: {PAYROLL} · Client: CCS"
    assert {m["key"]: m["role"] for m in job["process"]["members"]}[NW] == "Payroll employer"
    # The payroll employer's offers are offers, not background checks.
    history = {r["id"]: r for r in store.list_group_emails("ravi", NW, classification_group="selection")}
    assert history["n1"].get("verified_status") != "Background Verification"
    # Only the namesake waits for a person; nobody is asked about the candidate's own name.
    http = client(monkeypatch)
    pending = http.get("/api/mail-monitoring/relationships").json()["pending"]
    assert [(p["company_key"], p["process_key"]) for p in pending] == [("contoso electronics", NW)]
    # The interviews stored under the candidate's name are mail with no company, or the company their own
    # evidence proves (p3 came from Adatum's own domain) -- never a company card named after the candidate.
    interviews = {g["company_key"]: g for g in store.list_notification_groups(
        filters={"classification_group": "interview"}, by_candidate=True)["groups"] if g["candidate_id"] == "ravi"}
    assert not [g for g in interviews.values() if "ravi" in (g.get("company_name") or "").lower()]
    assert interviews["adatum"]["total"] == 2
    assert sorted(g["total"] for k, g in interviews.items() if k.startswith("~")) == [1, 1]
    assert not [g for g in interviews.values() if (g.get("process") or {}).get("association")]
    emails = {r["id"]: r for r in store.list_category_emails(
        filters={"classification_group": "interview", "search": "Ravi"}, limit=50)["emails"]}
    assert (emails["p1"]["company_name"] or "", emails["p1"]["company_source"]) == ("", "candidate name")
    assert (emails["p3"]["company_name"], emails["p3"]["company_source"]) == ("Adatum", "sender")
    # The counter, the list and the download hold the same mail, with the company the page shows.
    page = "classification_group=interview&search=Ravi&view=category"
    records = {r["notification_id"]: r for r in json.loads(
        http.get(f"/api/mail-monitoring/export?format=json&{page}").content)["records"]}
    assert set(records) == set(emails) == {"p1", "p2", "p3", "a1"}
    assert store.category_counts({"classification_group": "interview", "search": "Ravi"})["all"] == 4
    assert (records["p1"]["company"] or "", records["p3"]["company"]) == ("", "Adatum")
    assert stored(ravi) == before


def interview(connect, alert_id, *, candidate, company, sender, subject, body, days, role=None, booking=None,
              on=None, at=None, kind="interview_confirmed"):
    put(connect, alert_id, candidate=candidate, classification=kind, company=company, sender=sender,
        subject=subject, body=body, days=days)
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE mail_monitoring_notifications
                          SET job_role = %s, booking_id = %s, interview_date = %s, interview_time = %s WHERE id = %s""",
                    (role, booking, on, at, alert_id))


def interview_cards(candidate):
    return {g["company_key"]: g for g in store.list_notification_groups(
        filters={"classification_group": "interview"}, by_candidate=True)["groups"] if g["candidate_id"] == candidate}


def test_a_company_read_off_the_job_title_takes_the_company_its_booking_records(ledger, monkeypatch):
    """Live, 7 Dec 2026, invented names: two reminders of a Cloudangles interview filed under "Microsoft" -- read off
    the job title "Microsoft Power Apps Tester" -- on the booking that records Cloudangles. AI Mail Review asked
    whether Cloudangles and Microsoft were one employment process; Microsoft was never a company in it."""
    monkeypatch.setattr(store, "_booking_companies", lambda: {"bk-1": "Cloudvale", "bk-2": "Litware"})
    title, relay = "Litware Power Apps Tester", "hire@talentrelay.example"
    rows = [
        ("i1", "Cloudvale", "[Interview Invitation] L1 Interview - Asha Kumar - Litware Power Apps Tester - Cloudvale",
         "Interview Scheduled. Litware Power Apps Tester at Cloudvale. Hello Asha Kumar, you are shortlisted for the "
         "L1 interview. Platform Microsoft Teams. From Cloudvale Recruiting Team.", 0, None, None, None),
        ("i2", "Cloudvale", "[Interview Rescheduled] Your interview time has changed",
         "Interview Rescheduled. Litware Power Apps Tester at Cloudvale. From Cloudvale Recruiting Team.",
         1, "bk-1", "2026-12-02", "17:00"),
        ("r1", "Litware", "Reminder: Your interview is in 2 hours – Litware Power Apps Tester",
         "Hi Asha Kumar, a reminder that your interview for Litware Power Apps Tester is coming up.",
         1, "bk-1", "2026-12-02", "16:00"),
        ("r2", "Litware", "Reminder: Your interview is in 30 minutes – Litware Power Apps Tester",
         "Hi Asha Kumar, a reminder that your interview for Litware Power Apps Tester is coming up.",
         1, "bk-1", "2026-12-02", "16:00"),
    ]
    for alert_id, company, subject, body, days, booking, on, at in rows:
        interview(ledger, alert_id, candidate="asha", company=company, sender=relay, subject=subject, body=body,
                  days=days, role=title, booking=booking, on=on, at=at)
    # Nothing proves another company for these: the stored name stands.
    interview(ledger, "k1", candidate="kiran", company="Litware", sender=relay, subject="Reminder: Litware Power Apps "
              "Tester", body="Your interview for Litware Power Apps Tester.", days=1, role=title)
    interview(ledger, "k2", candidate="kiran", company="Litware", sender=relay, subject="Reminder: your interview",
              body="Your interview.", days=1, role=title, booking="bk-2")
    before = stored(ledger)
    http = client(monkeypatch)
    assert [p for p in http.get("/api/mail-monitoring/relationships").json()["pending"]
            if p["candidate_name"] == "Asha Kumar"] == []
    cards = interview_cards("asha")
    assert set(cards) == {"cloudvale"} and cards["cloudvale"]["total"] == 4
    emails = {r["id"]: r for r in store.list_category_emails(
        filters={"classification_group": "interview", "search": "Asha"}, limit=50)["emails"]}
    assert {k: (r["company_name"], r["company_source"]) for k, r in emails.items()} == {
        "i1": ("Cloudvale", None), "i2": ("Cloudvale", None),
        "r1": ("Cloudvale", "booking"), "r2": ("Cloudvale", "booking")}
    page = "classification_group=interview&search=Asha&view=category"
    records = json.loads(http.get(f"/api/mail-monitoring/export?format=json&{page}").content)["records"]
    assert sorted((r["notification_id"], r["company"]) for r in records) == [
        ("i1", "Cloudvale"), ("i2", "Cloudvale"), ("r1", "Cloudvale"), ("r2", "Cloudvale")]
    assert store.category_counts({"classification_group": "interview", "search": "Asha"})["all"] == 4
    assert {k: g["total"] for k, g in interview_cards("kiran").items()} == {"litware": 2}
    assert stored(ledger) == before


def test_an_agency_call_on_the_day_of_the_companys_own_interview_is_one_process(ledger, monkeypatch):
    """Live, 7 Dec 2026, invented names: Mobilution IT Systems' "Test Call - Service now AI developer - Brillio" at
    11:00 and Brillio's own interview at 12:00 the same day waited in AI Mail Review as "mentions Brillio without
    stating how they are related". On another day the same mention still waits for a person."""
    teams = "Microsoft Teams meeting. Join the meeting now. Meeting ID: 000 000 000"
    interview(ledger, "g1", candidate="dev", company="Mobilux IT Systems Pvt Ltd", sender="sampath@mobiluxit.example",
              subject="Test Call - ServiceNow AI developer - Brightlane - 9000000000", body=teams, days=25,
              on="2026-11-27", at="11:00")
    interview(ledger, "b1", candidate="dev", company="Brightlane", sender="tejas@brightlane.example",
              subject="Interview with Brightlane", body=teams + " Brightlane confidential.", days=24,
              on="2026-11-27", at="12:00")
    interview(ledger, "h1", candidate="hari", company="Mobilux IT Systems Pvt Ltd", sender="sampath@mobiluxit.example",
              subject="Test Call - ServiceNow developer - Brightlane - 9000000001", body=teams, days=20,
              on="2026-11-20", at="11:00")
    interview(ledger, "h2", candidate="hari", company="Brightlane", sender="tejas@brightlane.example",
              subject="Interview with Brightlane", body=teams, days=24, on="2026-11-27", at="12:00")
    before = stored(ledger)
    http = client(monkeypatch)
    pending = http.get("/api/mail-monitoring/relationships").json()["pending"]
    assert [(p["candidate_name"], p["company_name"], p["process_name"]) for p in pending] == [
        ("Hari Kumar", "Brightlane", "Mobilux IT Systems Pvt Ltd")]
    card = interview_cards("dev")
    assert set(card) == {"brightlane"} and card["brightlane"]["total"] == 2
    process = card["brightlane"]["process"]
    assert process["label"] == "Employer: Brightlane · Recruitment agency: Mobilux IT Systems Pvt Ltd"
    assert any("the day of Brightlane's own interview" in e for e in process["evidence"])
    records = {r["notification_id"]: r for r in json.loads(http.get(
        "/api/mail-monitoring/export?format=json&classification_group=interview&search=Dev%20Kumar&view=category").content)["records"]}
    assert set(records) == {"g1", "b1"}
    assert records["g1"]["employment_process"]["role"] == "Recruitment agency"
    assert records["b1"]["employment_process"]["relationship"] == "Confirmed process"
    assert store.category_counts({"classification_group": "interview", "company_key": "brightlane",
                                  "search": "Dev Kumar"})["all"] == 2
    # The ledger records the grouping with its evidence, and the audit log each new member.
    assert store.sync_employment_processes()["recorded"] >= 2
    with ledger() as conn, conn.cursor() as cur:
        cur.execute("""SELECT member_key, role, relation FROM employment_process_members
                        WHERE process_key = 'brightlane' ORDER BY member_key""")
        assert cur.fetchall() == [("brightlane", "Employer", "member"), ("mobilux it systems", "Recruitment agency", "member")]
        cur.execute("SELECT count(*) FROM recruitment_audit_log WHERE action = 'EMPLOYMENT_PROCESS_MEMBER_RECORDED'")
        assert cur.fetchone()[0] >= 2
    assert stored(ledger) == before

"""Employment processes: the companies of one hiring process, grouped from mail evidence.

Regression scenarios from the owner's report (7 Dec 2026), with invented
people, companies and domains -- the rules must hold for anyone:

1. a payroll employer's seven mails, its client's one mail, one mail that
   names no company and one mail from a company that only shares a brand
   word with the client: one process of nine mails, its joining date, and
   the tenth mail as an unverified association, never merged;
2. a payroll company, its client, a background-check vendor and a
   recruitment agency for one job: one process, each in its role;
3. what must stay apart: an agency writing for two clients, two unrelated
   offers, a mail listing many companies, a vendor check while two offers
   were open.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from core.employment_process import (
    ROLE_AGENCY, ROLE_BGV, ROLE_CLIENT, ROLE_EMPLOYER, ROLE_PAYROLL, ROLE_UNIDENTIFIED,
    Decision, Mail, group_person, stated_joining_dates,
)

T0 = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
PAYROLL = "Northwind Professional Services Pvt. Ltd"


def mail(mail_id, key, name="", *, days=0, sender="", subject="", body="", thread="", kind="offer_received"):
    return Mail(id=mail_id, key=key, name=name, sender=sender, subject=subject, body=body,
                thread=thread or "th-" + mail_id, at=T0 + timedelta(days=days), classification=kind)


def gangadhar_shape():
    """Seven payroll-employer mails, one client mail, one with no company, one from a namesake."""
    hr = "hr@northwindpro.example"
    nw = "northwind professional services"
    return [
        mail("n1", nw, PAYROLL, days=0, sender=hr, subject="Northwind Professional_ Offer of Employment_Ravi Kumar",
             body="Hi Ravi Kumar, Congratulations! We are pleased to offer you employment in Northwind Professional "
                  "Services Pvt. Ltd. You will be deployed at our client CCS, Pune. Your Date of Joining 10th Nov 2026."),
        mail("n2", nw, PAYROLL, days=1, sender=hr, thread="th-n1", kind="joining_date_updated",
             subject="RE: Northwind Professional_ Offer of Employment_Ravi Kumar",
             body="Hi Ravi, please consider the revised Date of Joining: 17th November 2026. PFA offer with revised DOJ."),
        mail("n3", nw, PAYROLL, days=2, sender=hr, kind="background_verification",
             subject="BGV Form Completion and Required Documents Submission",
             body="Hi Ravi, Please find attached BGV form. Kindly fill in all the required details."),
        mail("n4", nw, PAYROLL, days=3, sender=hr, kind="onboarding_started", subject="Onboarding documents",
             body="Hi Ravi, as part of the onboarding please upload your documents."),
        mail("n5", nw, PAYROLL, days=4, sender=hr, kind="document_verification", subject="Documents received",
             body="Hi Ravi, we have received your documents."),
        mail("n6", nw, PAYROLL, days=5, sender="priya.recruits@example.com", kind="hr_confirmation",
             subject="Northwind - joining formalities", body="Hi Ravi, Northwind HR here. Please carry your ID."),
        mail("n7", nw, PAYROLL, days=6, sender=hr, kind="joining_confirmed", subject="Joining instructions",
             body="Hi Ravi, report to the CCS client location on your date of joining."),
        mail("c1", "ccs", "CCS", days=7, sender="onboarding@ccs.example", kind="onboarding_started",
             subject="Welcome to CCS - pre-onboarding",
             body="Dear Ravi, welcome aboard. Contoso Consultancy Services Limited, Pune."),
        mail("u1", "~a1b2", "", days=8, sender="priya.recruits@example.com", kind="joining_confirmed",
             subject="Joining date confirmation", body="Hi Ravi, confirming your joining on 17 November 2026."),
        mail("t1", "contoso electronics", "Contoso Electronics", days=9, sender="talent@contosoelectronics.example",
             kind="job_selection_confirmed", subject="Your application at Contoso Electronics",
             body="Dear Ravi, you have been selected for the next stage at Contoso Electronics."),
    ]


def test_the_owners_example_is_one_process_of_nine_mails_and_one_unverified_association():
    grouping = group_person(gangadhar_shape())
    nw = "northwind professional services"
    process = grouping.processes[nw]
    assert set(process.members) == {nw, "ccs", "~a1b2"}
    assert sum(grouping.members[k].count for k in process.members) == 9
    assert grouping.members[nw].role == ROLE_PAYROLL
    assert grouping.members["ccs"].role == ROLE_CLIENT
    assert grouping.members["~a1b2"].role == ROLE_UNIDENTIFIED
    # The revision supersedes the offer's date.
    assert process.joining_date == "2026-11-17"
    assert grouping.label(nw) == f"Payroll employer: {PAYROLL} · Client: CCS"
    # Every merge says why.
    assert any("names CCS" in e for e in process.evidence)
    # The namesake is not merged: its own process, an unverified association of the job.
    assert grouping.process_of("contoso electronics") == "contoso electronics"
    other = grouping.processes["contoso electronics"]
    assert other.association_of == nw
    assert any("Contoso" in e for e in other.association_evidence)
    assert not process.association_of


def test_one_job_through_payroll_client_vendor_and_agency_is_one_process():
    mails = [
        mail("a1", "proseware consultants", "Proseware Consultants", days=0, sender="jobs.desk@proseware.example",
             kind="post_interview_shortlisted", subject="Opportunity with Adatum",
             body="Greetings from Proseware Consultants! We are hiring for our client Adatum, on the payroll of "
                  "Fabrikam Workforce."),
        mail("f1", "fabrikam workforce", "Fabrikam Workforce", days=10, sender="hr@fabrikamworkforce.example",
             subject="Offer of Employment", body="We are pleased to offer you employment with Fabrikam Workforce. "
                                                 "You will be deployed at Adatum, Bengaluru."),
        mail("d1", "adatum", "Adatum", days=12, sender="welcome@adatum.example", kind="onboarding_started",
             subject="Your first day", body="Welcome! Your manager will meet you at the Adatum campus."),
        mail("v1", "first advantage", "First Advantage", days=14, sender="noreply@firstadvantage.com",
             kind="background_verification", subject="Background check invitation",
             body="Adatum has engaged First Advantage to complete your background check."),
    ]
    grouping = group_person(mails)
    assert len(grouping.processes) == 1
    (key, process), = grouping.processes.items()
    assert key == "fabrikam workforce"
    roles = {k: grouping.members[k].role for k in process.members}
    assert roles == {"fabrikam workforce": ROLE_PAYROLL, "adatum": ROLE_CLIENT,
                     "proseware consultants": ROLE_AGENCY, "first advantage": ROLE_BGV}


def test_an_agency_writing_for_two_clients_is_two_opportunities():
    mails = [
        mail("a1", "proseware consultants", "Proseware Consultants", sender="ravi.agent@proseware.example",
             kind="interview_confirmed", subject="Interview with Adatum", body="Your interview with Adatum is on Monday."),
        mail("a2", "proseware consultants", "Proseware Consultants", days=3, sender="ravi.agent@proseware.example",
             kind="interview_confirmed", subject="Interview with Litware", body="Your interview with Litware is on Friday."),
        mail("d1", "adatum", "Adatum", days=5, sender="hr@adatum.example", subject="Offer letter",
             body="Please find your offer letter attached."),
        mail("l1", "litware", "Litware", days=6, sender="hr@litware.example", subject="Offer letter",
             body="Please find your offer letter attached."),
    ]
    grouping = group_person(mails)
    assert grouping.process_of("adatum") != grouping.process_of("litware")
    assert grouping.process_of("proseware consultants") not in {grouping.process_of("adatum"), grouping.process_of("litware")}


def test_two_unrelated_offers_stay_two_processes_with_nothing_to_verify():
    mails = [
        mail("a1", "adatum", "Adatum", sender="hr@adatum.example", subject="Offer of Employment",
             body="Your Date of Joining is 1st December 2026."),
        mail("l1", "litware", "Litware", days=2, sender="hr@litware.example", subject="Offer of Employment",
             body="Your Date of Joining is 8th December 2026."),
    ]
    grouping = group_person(mails)
    assert set(grouping.processes) == {"adatum", "litware"}
    assert not any(p.association_of for p in grouping.processes.values())
    assert grouping.members["adatum"].role == ROLE_EMPLOYER


def test_a_mail_that_lists_many_companies_joins_nobody():
    mails = [
        mail("x1", "proseware consultants", "Proseware Consultants", sender="digest@proseware.example",
             kind="interview_shortlisted", subject="Openings",
             body="Openings this week at Adatum, Litware and Fabrikam."),
        mail("a1", "adatum", "Adatum", sender="hr@adatum.example"),
        mail("l1", "litware", "Litware", sender="hr@litware.example"),
        mail("f1", "fabrikam", "Fabrikam", sender="hr@fabrikam.example"),
    ]
    assert len(group_person(mails).processes) == 4


def test_a_check_that_names_nobody_joins_the_only_open_offer_and_no_other():
    offer = mail("a1", "adatum", "Adatum", sender="hr@adatum.example", subject="Offer of Employment")
    check = mail("v1", "~v", "", days=5, sender="noreply@firstadvantage.com", kind="background_verification",
                 subject="Background check invitation", body="Please complete your background check.")
    grouping = group_person([offer, check])
    assert grouping.process_of("~v") == "adatum"
    assert grouping.members["~v"].role == ROLE_BGV
    second = mail("l1", "litware", "Litware", days=1, sender="hr@litware.example", subject="Offer of Employment")
    grouping = group_person([offer, second, check])
    assert grouping.process_of("~v") == "~v"


def test_a_mail_with_no_company_and_no_evidence_is_only_an_association():
    offer = mail("a1", "adatum", "Adatum", sender="hr@adatum.example", subject="Offer of Employment")
    loose = mail("u1", "~u", "", days=2, sender="someone@example.com", kind="hr_confirmation",
                 subject="Documents", body="Please send your documents.")
    grouping = group_person([offer, loose])
    assert grouping.process_of("~u") == "~u"
    assert grouping.processes["~u"].association_of == "adatum"


def test_a_review_merges_or_separates_and_the_latest_answer_wins():
    shape = gangadhar_shape()
    merged = group_person(shape, [Decision("contoso electronics", "northwind professional services", "merge", "owner", "2026-12-07T10:00")])
    assert merged.process_of("contoso electronics") == "northwind professional services"
    assert any("AI Mail Review" in e for e in merged.processes["northwind professional services"].evidence)
    apart = group_person(shape, [
        Decision("contoso electronics", "northwind professional services", "merge", "owner", "2026-12-07T10:00"),
        Decision("contoso electronics", "northwind professional services", "separate", "owner", "2026-12-07T11:00"),
    ])
    assert apart.process_of("contoso electronics") == "contoso electronics"
    assert not apart.processes["contoso electronics"].association_of


def test_joining_dates_are_read_from_the_joining_wording_only():
    assert stated_joining_dates("Your Date of Joining 12th Nov 2026.") == ["2026-11-12"]
    assert stated_joining_dates("DOJ: 17/11/2026, reporting at 9 AM") == ["2026-11-17"]
    assert stated_joining_dates("Please join us on Monday, 1st December 2026") == ["2026-12-01"]
    assert stated_joining_dates("Interview on 12 Nov 2026 at 10 AM") == []

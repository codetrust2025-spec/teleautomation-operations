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


# Production, 7 Dec 2026: the owner's candidate showed four cards -- the payroll
# employer as a "Background verification" company, its client and the
# company-less BGV form as unverified associations -- and AI Mail Review asked
# about seven employers that "mention" the candidate. Two causes, each alone
# enough to stop the merge: a vendor's DigiLocker request filed under the payroll
# employer made it a vendor (attach-only, so its own client could not join it),
# and four interviews stored under the candidate's own name made the person a
# "company" every mail names. Invented names and domains, the live shape.

def live_shape():
    hr = "hr@northwindpro.example"
    nw = "northwind professional services"
    return [
        mail("n1", nw, PAYROLL, days=0, sender=hr, kind="interview_confirmed",
             subject="Virtual Technical Interview Scheduled_CCS", body="Hi Ravi Kumar, your interview is scheduled."),
        mail("n2", nw, PAYROLL, days=5, sender=hr, subject="Northwind Professional_ Conditional Offer of Employment_Ravi Kumar",
             body="Dear Ravi Kumar, we are pleased to offer you employment in Northwind Professional Services Pvt. Ltd."),
        mail("n3", nw, PAYROLL, days=8, sender="bgv.request@securitas-india.com", kind="joining_confirmed",
             subject="Education Verification - DigiLocker", body="Dear Ravi Kumar, please share your DigiLocker consent."),
        mail("n4", nw, PAYROLL, days=10, sender=hr, subject="Northwind Professional_ Offer of Employment_Ravi Kumar",
             body="Dear Ravi Kumar, please find your offer letter attached. You will be deployed at our client CCS."),
        mail("n5", nw, PAYROLL, days=15, sender="kiran.t@northwindpro.example", kind="joining_confirmed",
             subject="Induction details_17-Nov-2026", body="Hi Ravi Kumar, induction details are below."),
        mail("c1", "ccs", "CCS", days=16, sender="kiran.t@northwindpro.example", kind="joining_confirmed",
             subject="3370591\tRAVI KUMAR", body="Dear Ravi Kumar, your CCS employee number is 3370591."),
        mail("u1", "~bgvform", "", days=12, sender=hr, kind="background_verification",
             subject="BGV Form Completion and Required Documents Submission",
             body="Hi Ravi Kumar, Northwind Professional Services needs your BGV form."),
        # Stored under the candidate's own name: four employers' interviews.
        mail("p1", "ravi kumar", "Ravi Kumar", days=-60, sender="talent@questgadgets.example", kind="interview_confirmed",
             subject="L1 Interview-ServiceNow-RAVI KUMAR", body="Dear Ravi Kumar, your interview is confirmed."),
        mail("p2", "ravi kumar", "Ravi Kumar", days=-59, sender="hr@ananta.example", kind="interview_confirmed",
             subject="Ravi Kumar- Screening", body="Hi, screening call with Ravi Kumar at 3 PM."),
        # Other employers interviewing the person.
        mail("a1", "adatum", "Adatum", days=-40, sender="hr@adatum.example", kind="interview_confirmed",
             subject="Invitation: Interview with Ravi Kumar", body="Interview with Ravi Kumar for the developer role."),
        mail("l1", "litware", "Litware", days=-30, sender="hr@litware.example", kind="interview_cancelled",
             subject="Interview canceled", body="The interview with Ravi Kumar is canceled."),
        mail("t1", "contoso electronics", "Contoso Electronics", days=16, sender="talent@contosoelectronics.example",
             kind="joining_confirmed", subject="Documents for onboarding", body="Dear Ravi Kumar, please send your documents."),
    ]


def test_the_live_shape_is_one_process_with_the_payroll_employer_its_client_and_its_bgv_form():
    nw = "northwind professional services"
    grouping = group_person(live_shape(), people=["Ravi Kumar"])
    process = grouping.processes[nw]
    assert set(process.members) == {nw, "ccs", "~bgvform"}
    assert grouping.members[nw].role == ROLE_PAYROLL
    assert grouping.members["ccs"].role == ROLE_CLIENT
    assert grouping.label(nw) == f"Payroll employer: {PAYROLL} · Client: CCS"
    # The person is no company: on its own, nameless, naming and named by nobody.
    person = grouping.members["ravi kumar"]
    assert (person.process, person.role, person.name) == ("ravi kumar", ROLE_UNIDENTIFIED, "")
    assert not grouping.processes["ravi kumar"].association_of
    # Nothing waits in AI Mail Review because it names the person.
    waiting = {k: p.association_evidence for k, p in grouping.processes.items() if p.association_of}
    assert all("Ravi Kumar" not in e for evidence in waiting.values() for e in evidence)
    assert set(waiting) <= {"contoso electronics", "adatum", "litware"}
    assert grouping.processes["adatum"].association_of != "ravi kumar"


def test_one_vendor_mail_filed_under_an_employer_does_not_make_it_a_vendor():
    nw = "northwind professional services"
    # Even without the person's names, the payroll employer is the payroll employer and anchors its process.
    grouping = group_person([m for m in live_shape() if not m.key.startswith("ravi")])
    assert grouping.members[nw].role == ROLE_PAYROLL
    assert grouping.process_of("ccs") == nw
    # A company whose mail all comes from a vendor is a vendor, whatever it is called.
    check = mail("v1", "verification desk", "Verification Desk", days=20, sender="noreply@securitas-india.com",
                 kind="background_verification", subject="Address verification", body="Please confirm your address.")
    assert group_person([*live_shape(), check], people=["Ravi Kumar"]).members["verification desk"].role == ROLE_BGV


def test_a_company_is_the_person_only_when_its_name_is_the_persons():
    nw = "northwind professional services"
    # "Ravi Kumar" as a company of someone else's mail is a company; so is one merely starting like a name.
    shape = [m for m in live_shape() if not m.key.startswith("ravi")]
    lookalike = mail("i1", "ravitech", "Ravitech", days=1, sender="hr@ravitech.example", kind="interview_confirmed",
                     subject="Interview with Ravitech", body="Your interview with Ravitech is confirmed.")
    grouping = group_person([*shape, lookalike], people=["Ravi Kumar"])
    assert grouping.members["ravitech"].name == "Ravitech" and grouping.members["ravitech"].role != ROLE_UNIDENTIFIED
    assert grouping.process_of("ccs") == nw


def test_a_label_never_prints_a_role_without_a_name():
    nw = "northwind professional services"
    # A vendor's check with no stored company, naming the payroll employer: it joins the process as its background
    # check, and has no name to print (live, 7 Dec 2026: "Employer: ... · Background verification: ").
    check = mail("v2", "~pf", "", days=17, sender="gopal@securitas-india.com", kind="background_verification",
                 subject="Online PF passbook validation - Northwind Professional Services",
                 body="Dear Ravi Kumar, Northwind Professional Services has requested your PF passbook validation.")
    grouping = group_person([*live_shape(), check], people=["Ravi Kumar"])
    assert grouping.process_of("~pf") == nw and grouping.members["~pf"].role == ROLE_BGV
    assert grouping.label(nw) == f"Payroll employer: {PAYROLL} · Client: CCS"


# ---------------------------------------------------------------- an agency's call on the day of the company's interview

def call(mail_id, key, name, *, on, time, sender, subject, body="Microsoft Teams meeting. Join the meeting now."):
    return Mail(id=mail_id, key=key, name=name, sender=sender, subject=subject, body=body, thread="th-" + mail_id,
                at=T0, classification="interview_confirmed", interview_on=on, interview_time=time)


def agency_and_company(agency_on="2026-11-27"):
    """Live, 7 Dec 2026, invented names: a staffing company's "Test Call - <role> - <company>" an hour before
    the named company's own interview with the candidate, both online, neither saying more."""
    return [
        call("g1", "mobilux it systems", "Mobilux IT Systems Pvt Ltd", on=agency_on, time="11:00",
             sender="sampath@mobiluxit.example", subject="Test Call - ServiceNow AI developer - Brightlane - 9000000000"),
        call("b1", "brightlane", "Brightlane", on="2026-11-27", time="12:00",
             sender="tejas@brightlane.example", subject="Interview with Brightlane"),
    ]


def test_an_agency_call_naming_a_company_on_the_day_of_its_interview_is_one_process():
    grouping = group_person(agency_and_company())
    process = grouping.processes[grouping.process_of("brightlane")]
    assert process.members == ["brightlane", "mobilux it systems"]
    assert grouping.process_of("mobilux it systems") == "brightlane"
    assert {k: grouping.members[k].role for k in process.members} == {
        "brightlane": ROLE_EMPLOYER, "mobilux it systems": ROLE_AGENCY}
    assert grouping.label("brightlane") == "Employer: Brightlane · Recruitment agency: Mobilux IT Systems Pvt Ltd"
    (evidence,) = process.evidence
    assert evidence.startswith("Mobilux IT Systems Pvt Ltd names Brightlane in “Test Call - ServiceNow AI "
                               "developer - Brightlane")
    assert evidence.endswith("”, scheduled 27 November 2026 at 11:00, the day of Brightlane's own interview "
                             "(27 November 2026 at 12:00)")
    assert not process.association_of


def test_the_same_mention_on_another_day_waits_for_a_person():
    grouping = group_person(agency_and_company(agency_on="2026-11-20"))
    assert grouping.process_of("mobilux it systems") != grouping.process_of("brightlane")
    small = grouping.processes[grouping.process_of("brightlane")]
    assert small.association_of == "mobilux it systems"
    assert small.association_evidence == [
        "Mobilux IT Systems Pvt Ltd mentions Brightlane without stating how they are related"]


def test_two_interviews_on_one_day_that_do_not_name_each_other_stay_apart():
    mails = agency_and_company()
    mails[0] = call("g1", "mobilux it systems", "Mobilux IT Systems Pvt Ltd", on="2026-11-27", time="11:00",
                    sender="sampath@mobiluxit.example", subject="Test Call - ServiceNow AI developer - 9000000000")
    grouping = group_person(mails)
    assert grouping.process_of("mobilux it systems") != grouping.process_of("brightlane")
    assert not any(p.association_of for p in grouping.processes.values())


def test_an_agency_that_issues_the_offer_is_the_payroll_employer_and_the_company_its_client():
    mails = agency_and_company() + [
        mail("g2", "mobilux it systems", "Mobilux IT Systems Pvt Ltd", days=5, sender="hr@mobiluxit.example",
             subject="Offer letter", body="We are pleased to offer you employment with Mobilux IT Systems."),
    ]
    grouping = group_person(mails)
    roles = {k: grouping.members[k].role for k in grouping.processes[grouping.process_of("brightlane")].members}
    assert roles == {"brightlane": ROLE_CLIENT, "mobilux it systems": ROLE_PAYROLL}


def test_the_client_a_payroll_employer_speaks_of_without_naming_it_is_the_one_company_its_mail_names():
    """Live, 7 Dec 2026: the payroll employer never wrote "client: TCS". Its conditional offer said "You will be
    onboarded once your selection is confirmed by client. Actual DOJ will be confirmed upon generation of TCS BA
    ID", and the process read "Employer: VHS · Related company: TCS"."""
    hr = "hr@northwindpro.example"
    nw = "northwind professional services"
    mails = [
        mail("n1", nw, PAYROLL, days=0, sender=hr, subject="Northwind Professional_ Conditional Offer of Employment",
             body="Dear Ravi, we are pleased to offer you employment. Note: You will be onboarded once your "
                  "selection is confirmed by client. Actual DOJ will be confirmed upon generation of CCS BA ID."),
        mail("n2", nw, PAYROLL, days=3, sender=hr, kind="joining_confirmed", subject="Induction details",
             body="Please carry a photograph for the CCS id card."),
        mail("c1", "ccs", "CCS", days=4, sender="coordinator@northwindpro.example", kind="joining_confirmed",
             subject="3370591 RAVI KUMAR", body="CCS Employee ID 3370591. Please find the login guide attached."),
    ]
    grouping = group_person(mails)
    assert grouping.label(grouping.process_of(nw)) == f"Payroll employer: {PAYROLL} · Client: CCS"


def test_the_client_spoken_of_beside_two_named_companies_is_neither():
    mails = [
        mail("n1", "northwind", "Northwind", sender="hr@northwind.example", subject="Offer of employment",
             body="Selection is confirmed by client. You have interviews at CCS and at Adatum too."),
        mail("c1", "ccs", "CCS", days=1, sender="hr@ccs.example", kind="interview_confirmed", subject="CCS interview"),
        mail("a1", "adatum", "Adatum", days=2, sender="hr@adatum.example", kind="interview_confirmed",
             subject="Adatum interview"),
    ]
    grouping = group_person(mails)
    assert len({grouping.process_of(k) for k in ("northwind", "ccs", "adatum")}) == 3

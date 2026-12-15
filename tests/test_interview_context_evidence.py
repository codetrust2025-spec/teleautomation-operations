"""An interview is booked on what the mail says the meeting is, not on a word (15 Dec 2026).

Production audit of every mail-booked slot still on the roster found four that
were never interviews, each booked on a keyword or on the invitation's shape:

* a career-services firm's "Career Consultation - <candidate> (<career
  programme>)", with a consultant and a counsellor, booked twice: the
  invite has an employer's shape, and the owner's 23 Nov exception let a
  career consultation through the final check on purpose;
* "TRIAL CALL", whose note reads "just a trial call before the interview to
  check the audio and video connections": the interview word in the note
  was enough for the calendar shortcut;
* an agency's "Test Call" an hour before the real interview for the same role.

The rules underneath let other kinds through the same way: "Mock Interview",
"Interview Preparation Session", an exit interview, "background screening"
(the word "screening" counted as a screening round), and a note that names a
trial call while the title names nobody but the candidate.

What changed: a mention of an interview counts only where it names this
meeting; a session the mail names as something else -- consultation,
preparation, a trial call, a background check -- is refused by the calendar
shortcut, the plain-text shortcut and the final booking check alike; and the
career-consultation / BGV exception is gone (owner, 15 Dec 2026).

Every name, company and address here is invented, at reserved domains.
"""
from __future__ import annotations

import pytest

from features import interview_round_evidence as evidence
from services.calendar_invite_parser import trusted_interview_result
from tests.test_calendar_invite_post_selection import TEAMS_BOILERPLATE, TEAMS_JOIN, mail
from tests.test_non_interview_invitations_not_booked import _ai_reading, _execute, bookable  # noqa: F401

CONSULTATION_NOTE = (
    "Meeting Details: Date: 2099-09-28 Time: 12:45:00 - 13:30:00 Pathway: Example Career Growth Pathway "
    "Duration: 45 minutes Instructions: 1. Click the Join Meeting link below 2. Allow camera and microphone "
    "access when prompted 3. Have your questions ready " + TEAMS_BOILERPLATE
)
GOOGLE_CONSULTATION_NOTE = (
    "Career Consultation - Test Candidate (Example Career Growth Pathway) Monday Sep 28, 2099 12:45pm - 1:30pm "
    "Example Pathways career consultation Consultant: Test Adviser Counselor: Test Counsellor Join Teams: "
    + TEAMS_JOIN
)
TRIAL_NOTE = ("Hello Test, Hope you are doing well! This is just a trial call before the interview to "
              "check the audio and video connections. Regards " + TEAMS_BOILERPLATE)


# -- what the words say the meeting is ----------------------------------------

@pytest.mark.parametrize(("subject", "body", "purpose"), [
    ("Career Consultation - Test Candidate (Example Career Growth Pathway)", CONSULTATION_NOTE,
     "a career consultation"),
    ("Invitation: Career Consultation - Test Candidate", GOOGLE_CONSULTATION_NOTE, "a career consultation"),
    # The note alone decides when the title names nobody's meeting: "Consultant:" there is a label.
    ("Invitation: Test Candidate", GOOGLE_CONSULTATION_NOTE, "a career consultation"),
    ("Counselling session | Test Candidate", "Your counsellor will walk you through options.",
     "a career consultation"),
    ("Mock Interview - Java Full Stack - Test", "A practice round with your mentor.", "interview preparation"),
    ("Interview Preparation Session", "Tips for your upcoming interviews.", "interview preparation"),
    ("Exit interview with HR", "Before your last working day.", "an exit interview"),
    ("Example Systems requires additional information for your background screening",
     "Please upload the pending details.", "a background verification"),
    ("Pre-interview briefing - Test Candidate", "", "a call before or after an interview"),
    # The title names only the candidate; the note says what the call is.
    ("Test Candidate - Java Developer", TRIAL_NOTE, "a trial or test call"),
    ("TRIAL CALL", TRIAL_NOTE, "a trial or test call"),
])
def test_a_session_named_as_something_else_is_not_an_interview(subject, body, purpose):
    verdict = evidence.invitation_purpose([("email.subject", subject), ("email.body", body)])
    assert (verdict["status"], verdict["purpose"]) == ("not_an_interview", purpose)


@pytest.mark.parametrize(("subject", "body"), [
    ("L1 Interview - Test Candidate - Java", "Please join 5 minutes before the interview to check your audio and video."),
    # A passing mention is the interview when nothing names the meeting as anything else.
    ("Test Candidate | Java Developer | Example Systems",
     "Please join 10 minutes before the interview. Do an audio and video check."),
    ("Technical Discussion || Test || Java React Full stack Developer", ""),
    ("HR Discussion : Test Candidate : Data Engineer", ""),
    ("Screening call with Test Candidate", ""),
    # A role named after the activity is a job.
    ("Onboarding Specialist - Test Candidate", "Your interview is scheduled for 4 PM."),
    ("Interview - Career Counsellor - Test Candidate", ""),
    ("Background Verification Executive - Test Candidate", "Technical interview at 11 AM."),
    # A consent form that confirms the interview time is about the interview.
    ("interview consent Form for Example Systems",
     "As per our discussion your interview is confirmed with Example Systems on 6 Nov at 3.00 PM. "
     "Notice and Consent for Online Proctored Interview."),
])
def test_genuine_invitations_still_read_as_interviews(subject, body):
    verdict = evidence.invitation_purpose([("email.subject", subject), ("email.body", body)])
    assert verdict["status"] == "interview", verdict["reason"]


@pytest.mark.parametrize(("text", "kept"), [
    ("Mock interview practice", False),
    ("Interview tips for freshers", False),
    ("Your background screening is pending", False),
    ("A trial call before the interview", False),
    ("L1 interview with the panel", True),
    ("Interview scheduled after lunch", True),
])
def test_only_mentions_that_name_this_meeting_survive(text, kept):
    assert bool(evidence._INTERVIEW_EVIDENCE.search(evidence.without_other_interviews(text))) is kept


# -- the final check every path passes ----------------------------------------

@pytest.mark.parametrize(("subject", "body", "purpose"), [
    ("Career Consultation - Test Candidate (Example Career Growth Pathway)", CONSULTATION_NOTE,
     "a career consultation"),
    ("Mock Interview - Java Full Stack - Test", "A practice round with your mentor.", "interview preparation"),
    ("Test Candidate - Java Developer", TRIAL_NOTE, "a trial or test call"),
    ("Example Systems requires additional information for your background screening",
     "Please join the call to upload the pending details.", "a background verification"),
])
def test_the_model_calling_it_an_interview_is_not_enough(bookable, subject, body, purpose):  # noqa: F811
    _audits, written = bookable
    # The model read an interview, at high confidence, with a full schedule, and quoted the title.
    outcome = _execute(_ai_reading(subject), subject=subject, body=body)
    assert written == []
    assert outcome["failure_code"] == "NOT_AN_INTERVIEW_INVITATION"
    assert purpose in outcome["message"]


def test_an_interview_whose_note_mentions_a_check_still_books(bookable):  # noqa: F811
    _audits, written = bookable
    subject = "L1 Interview - Test Candidate - Java"
    outcome = _execute(_ai_reading(subject), subject=subject,
                       body="Please join 5 minutes before the interview to check your audio and video.")
    assert outcome["status"] == "Auto Booked"
    assert len(written) == 1


# -- the calendar shortcut ----------------------------------------------------

class TestTheCalendarShortcut:
    @pytest.mark.parametrize("case", [
        dict(subject="Career Consultation - Test Candidate (Example Career Growth Pathway)", body=CONSULTATION_NOTE),
        dict(subject="Invitation from an unknown sender: Career Consultation - Test Candidate (Example Car... "
                     "@ Mon Sep 28, 2099 12:45pm - 1:30pm (IST)",
             summary="Career Consultation - Test Candidate (Example Career Growth Pathway)",
             body=GOOGLE_CONSULTATION_NOTE),
        # The interview word in the title used to accept on its own.
        dict(subject="Mock Interview - Java Full Stack - Test Candidate"),
        dict(subject="Interview Preparation Session - Test Candidate"),
        # ... and in the note: the trial call "before the interview".
        dict(subject="TRIAL CALL", body=TRIAL_NOTE, description=TRIAL_NOTE),
        dict(subject="Test Candidate - Java Developer", body=TRIAL_NOTE, description=TRIAL_NOTE),
        dict(subject="Test Call - ServiceNow Developer - Example Client"),
    ], ids=["consultation", "consultation via Google", "mock interview", "interview preparation",
            "trial call", "trial call under a plain title", "test call"])
    def test_is_not_taken_for_a_session_that_is_not_an_interview(self, case):
        assert trusted_interview_result(*mail(**case)) is None

    @pytest.mark.parametrize("case", [
        dict(subject="L1 Interview - Test Candidate - Java"),
        dict(subject="Test Candidate | Java Developer", body="Please join 10 minutes before the interview. "
             + TEAMS_BOILERPLATE, description="Please join 10 minutes before the interview. " + TEAMS_BOILERPLATE),
        dict(subject="Technical Discussion || Test || Java React Full stack Developer"),
        dict(subject="Interview - Career Counsellor - Test Candidate"),
    ], ids=["L1 interview", "join before the interview", "technical discussion", "counsellor role"])
    def test_still_takes_a_real_invitation(self, case):
        result = trusted_interview_result(*mail(**case))
        assert result is not None and result["classification"] == "interview_confirmed"


# -- the plain-text shortcut (no calendar file) -------------------------------

def _plain_mail(subject, body):
    decoded, _calendar = mail(subject=subject, body=body)
    return decoded, []


GENUINE_PLAIN = ("Dear Test, your technical interview is scheduled on 20 December 2099 at 4:00 PM IST. "
                 "Please join using the link: " + TEAMS_JOIN)


def test_the_plain_text_shortcut_still_takes_a_real_invitation():
    result = trusted_interview_result(*_plain_mail("Interview invitation - Test Candidate", GENUINE_PLAIN))
    assert result is not None and result["classification"] == "interview_confirmed"


@pytest.mark.parametrize(("subject", "body"), [
    ("Mock interview invitation", "Please join our mock interview practice session on 20 December 2099 at "
                                  "4:00 PM IST: " + TEAMS_JOIN),
    ("Interview preparation masterclass", "Please join the interview preparation session on 20 December 2099 "
                                          "at 4:00 PM IST: " + TEAMS_JOIN),
    ("Career consultation invite", "Please join your career consultation before the interview season on "
                                   "20 December 2099 at 4:00 PM IST: " + TEAMS_JOIN),
    ("Trial call invite", "Please join a trial call before the interview on 20 December 2099 at 4:00 PM IST "
                          "to check audio: " + TEAMS_JOIN),
])
def test_the_plain_text_shortcut_reads_the_word_in_context(subject, body):
    assert trusted_interview_result(*_plain_mail(subject, body)) is None

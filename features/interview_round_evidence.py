"""The interview round a booking's own evidence states, or none.

A round is never guessed (owner, 23 Nov 2026). This module reads the text a
booking already has -- the invite's subject or calendar title, the email body,
a screenshot's OCR text, operator notes -- and returns a round only when that
text names one in words that cannot mean anything else: "Round 1", "Level 1",
"1st Technical Level", "L2 Interview", "R1-<name>" at the head of a subject,
"Tech 1", "HR round", "Final interview", "Screening call".

What it does not do:

* "Technical round" / "Technical interview" with no number is not a round
  (the same rule `normalise_interview_round` has kept since September).
* "Managerial", "TP1", "client discussion" and other labels off the list are
  not mapped onto one.
* When the sources name two different rounds the answer is none: the booking
  needs a person to look, not a pick.

Anything without an answer is "Round not specified" in Daily Ops (8 Dec 2026; "Needs Review" before),
and an authorised user sets it from the row.
"""
from __future__ import annotations

import re
from typing import Iterable

NEEDS_REVIEW_LABEL = "Round not specified"
NEEDS_REVIEW_STATUS = "needs_review"

_ORDINALS = {"first": "1", "second": "2", "third": "3", "i": "1", "ii": "2", "iii": "3"}

_N = r"([1-3]|first|second|third)"
# "Level II" in capitals only; "Round I" is left out because "next round I
# will share" is a sentence, not L1.
_N_ROMAN = r"([1-3]|(?-i:I{1,3})|first|second|third)"
_INTERVIEW_CONTEXT = re.compile(r"\b(interview|round|discussion)\b", re.I)

#: (pattern, strong). A strong pattern names a round by itself. A weak one
#: ("Level 3", "Tech 2", "L2") also fits a job description ("Level 3
#: support"), so it counts only within a few words of interview, round or
#: discussion -- or in a subject/title that is about a meeting.
_NUMBERED = (
    # "Round 1", "Round-2", "Round: 3", "Rnd 1"
    (re.compile(rf"\b(?:round|rnd)\s*[-:#]?\s*{_N}\b", re.I), True),
    # "1st round", "2nd Technical Level", "first round", "second level"
    (re.compile(r"\b([1-3])(?:st|nd|rd)\s+(?:technical\s+)?(?:round|level|interview)\b", re.I), True),
    (re.compile(r"\b(first|second|third)\s+(?:technical\s+)?(?:round|level)\b", re.I), True),
    # "Level 1", "Level-II"
    (re.compile(rf"\blevel\s*[-:]?\s*{_N_ROMAN}\b", re.I), False),
    # "Technical Round 1" is caught above; "Tech 1", "Technical-2"
    (re.compile(r"\btech(?:nical)?\s*[-:]?\s*([1-3])\b", re.I), False),
    # "L1", "L 2"
    (re.compile(r"\bL\s?([1-3])\b"), False),
)
#: "R1-<name>": an "R" number heading the subject or calendar title.
_SUBJECT_R = re.compile(r"^\s*R([1-3])\s*[-:|]", re.I)

_NAMED = (
    # "HR" in capitals only (not "hr" in a URL); the word beside it any case.
    (re.compile(r"\bHR\s+(?i:interview|round|discussion)\b|\b(?i:interview|round)\s*[-:]?\s*HR\b"), "HR"),
    (re.compile(r"\bfinal\s+(?:interview|round|discussion)\b|\b(?:interview|round)\s*[-:]?\s*final\b", re.I), "Final"),
    (re.compile(r"\bscreening\s+(?:interview|round|call|discussion)\b|\b(?:interview|round)\s*[-:]?\s*screening\b", re.I), "Screening"),
)
#: A title about a meeting at all ("EY Interview | Tech 1", "L1 discussion").
_TITLE_ROUNDISH = re.compile(r"\b(interview|round|discussion|meeting|call|level|panel)\b", re.I)
#: A subject or invite title that opens with "Screening".
_SUBJECT_SCREENING = re.compile(r"^\s*screening\b", re.I)


def _plain(text) -> str:
    # Subjects glue words with "_" and "|" ("CAPGEMINI_L1_ Interview"); a
    # word boundary needs them apart.
    return re.sub(r"[_|–—·]+", " ", str(text or ""))


def _number(token: str) -> str:
    token = token.lower()
    return _ORDINALS.get(token, token)


def rounds_in_text(text, *, is_title: bool = False) -> list[tuple[str, str]]:
    """Every (round, phrase) the text states outright, in order found.

    `is_title` marks an email subject or calendar title, where an opening
    "R1-" or "Screening" names the meeting itself.
    """
    raw = str(text or "")
    plain = _plain(raw)
    found: list[tuple[str, str]] = []
    for pattern, strong in _NUMBERED:
        for m in pattern.finditer(plain):
            if not strong:
                if is_title:
                    if not _TITLE_ROUNDISH.search(plain):
                        continue
                elif not _INTERVIEW_CONTEXT.search(plain[max(0, m.start() - 40):m.end() + 40]):
                    continue
            found.append((f"L{_number(m.group(1))}", m.group(0).strip()))
    for pattern, label in _NAMED:
        for m in pattern.finditer(plain):
            found.append((label, m.group(0).strip()))
    if is_title:
        m = _SUBJECT_R.match(raw)
        if m:
            found.append((f"L{m.group(1)}", m.group(0).strip(" -:|")))
        m = _SUBJECT_SCREENING.match(plain)
        if m:
            found.append(("Screening", m.group(0).strip()))
    return found


def round_from_label(label) -> str:
    """The one round a field that holds a round names ("L1 - Technical"), or "".

    For the model's own `round` field, not for free text. In free text "L2" or
    "Level 3" needs "interview" or "round" nearby, because a job description
    says "Level 3 support"; in a round field the context is the field itself.
    The model's label "L1 - Technical", "Level 1", "1st Round", "HR Round" or
    "L2 Interview" was dropped whole (11 Dec 2026), and an interview whose
    invite named its round could be saved with none. A label naming two rounds,
    or none ("Technical", "Managerial"), gives "" -- nothing is guessed.
    """
    raw = str(label or "")
    text = _plain(raw)
    if not text.strip():
        return ""
    found: set[str] = set()
    for pattern, _strong in _NUMBERED:
        for m in pattern.finditer(text):
            found.add(f"L{_number(m.group(1))}")
    for pattern, name in _NAMED:
        if pattern.search(text):
            found.add(name)
    m = _SUBJECT_R.match(raw)
    if m:
        found.add(f"L{m.group(1)}")
    return found.pop() if len(found) == 1 else ""


def resolve_round(sources: Iterable[tuple[str, object]]) -> dict:
    """Decide a round from named evidence sources.

    `sources` is `(name, text)` pairs; a name ending in "subject" or "title"
    is read as a subject line. Returns::

        {"round": "L1" | "" , "status": "evidenced" | "needs_review",
         "evidence_source": "...", "phrase": "...", "confidence": "high"|"medium"|"",
         "reason": "..."}

    Confidence is "high" when a subject/title states the round and "medium"
    when only a body does. Two different rounds anywhere -> needs review.
    """
    hits: list[tuple[str, str, str, bool]] = []
    checked: list[str] = []
    for name, text in sources:
        if not str(text or "").strip():
            continue
        checked.append(name)
        is_title = str(name).endswith(("subject", "title"))
        for label, phrase in rounds_in_text(text, is_title=is_title):
            hits.append((label, phrase, name, is_title))
    labels = sorted({h[0] for h in hits})
    if len(labels) == 1:
        title_hits = [h for h in hits if h[3]]
        best = title_hits[0] if title_hits else hits[0]
        return {
            "round": labels[0],
            "status": "evidenced",
            "evidence_source": best[2],
            "phrase": best[1],
            "confidence": "high" if title_hits else "medium",
            "reason": f'{best[2]} says "{best[1]}"',
            "sources_checked": checked,
        }
    if labels:
        reason = "sources name different rounds: " + ", ".join(
            f'{label} ("{next(h[1] for h in hits if h[0] == label)}")' for label in labels
        )
    elif checked:
        reason = "no round is named in " + ", ".join(checked)
    else:
        reason = "no stored text to read a round from"
    return {
        "round": "",
        "status": NEEDS_REVIEW_STATUS,
        "evidence_source": "",
        "phrase": "",
        "confidence": "",
        "reason": reason,
        "sources_checked": checked,
    }


def explicit_round(*texts, title: str = "") -> str:
    """The one round a subject/title and body state, or ""."""
    sources = [("title", title)] + [(f"text{i}", t) for i, t in enumerate(texts)]
    return resolve_round(sources)["round"]


# -- bookings that are not interviews ---------------------------------------
#
# Some invitations the mail agent books are not interviews at all: a career
# consultation, a background-verification (BGV) call. They hold a slot and are
# real bookings, so they stay; they just have no interview round, and asking
# for one ("Needs Review") would never end (owner, 23 Nov 2026). The type is
# read only from the invite's own title, only when the title names it
# outright, and never when the title also calls the meeting an interview.

CAREER_CONSULTATION = "Career Consultation"
BGV_VERIFICATION = "BGV Verification"
NON_INTERVIEW_BOOKING_TYPES = (CAREER_CONSULTATION, BGV_VERIFICATION)

_NON_INTERVIEW_TITLES = (
    (re.compile(r"\bcareer\s+consultation\b", re.I), CAREER_CONSULTATION),
    # "Previous Employment Verification", "Online PF passbook validation" (a
    # background-check vendor's call, 18 Nov 2026) are BGV calls too.
    (re.compile(r"\bBGV\b|\bbackground\s+verification\b|\bemployment\s+verification\b|\bPF\s+passbook\b", re.I),
     BGV_VERIFICATION),
)
_INTERVIEW_WORD = re.compile(r"\binterview", re.I)


def non_interview_type_from_title(title) -> tuple[str, str]:
    """(booking type, phrase) when an invite title names a non-interview meeting.

    ("", "") when it does not, when it names more than one kind, or when it
    also says "interview" -- then the booking stays an interview.
    """
    text = _plain(title)
    if not text or _INTERVIEW_WORD.search(text):
        return "", ""
    hits = {(kind, m.group(0)) for pattern, kind in _NON_INTERVIEW_TITLES if (m := pattern.search(text))}
    if len({kind for kind, _ in hits}) != 1:
        return "", ""
    kind, phrase = hits.pop()
    return kind, phrase


# -- is the invitation an interview at all? (8 Dec 2026) ---------------------
#
# An invitation the model classified as an interview is booked only when its
# own words say it is one. A calendar invite for onboarding, document
# collection, laptop or asset collection, or an unrelated internal meeting
# carries a date, a time and a meeting link exactly like an interview, and the
# model's "interview_confirmed" was once enough to put it on the roster.
#
# The rule reads the original text only (subject, calendar title, body, and
# the quotes the model took from them) and decides one of:
#
# * "interview"        -- an interview word is there and no non-interview
#                         purpose names the meeting;
# * "not_an_interview" -- a non-interview purpose names the meeting (in its
#                         subject or calendar title, or in the body when no
#                         interview word is anywhere);
# * "insufficient"     -- there is text and none of it says interview.
#
# A title that says both ("Interview - onboarding team") stays an interview:
# the title calls it one.

_INTERVIEW_EVIDENCE = re.compile(
    r"\binterview"
    r"|\bround\s*[-:#]?\s*(?:[1-3]|one|two|three|i{1,3})\b|\b(?:[1-3](?:st|nd|rd)|first|second|third|final|hr|technical|tech|managerial|client|coding|panel)\s+round\b"
    r"|\b(?:technical|tech|managerial|client|panel|hiring\s+manager|hr|coding|virtual|face[\s-]to[\s-]face)\s+(?:discussion|evaluation|interaction|assessment|conversation|call)\b"
    r"|\bscreening\b|\bF2F\b|\bwalk[\s-]?in\b|\bL[1-3]\s+(?:discussion|call|meeting|round|evaluation)\b",
    re.I,
)
#: (purpose, pattern) -- what a meeting is when it is not an interview.
_NON_INTERVIEW_PURPOSES = (
    ("onboarding", re.compile(
        r"\bon[\s-]?boarding\b|\binduction\b|\borientation\b|\bpre[\s-]?joining\b|\bjoining\s+formalit"
        r"|\bday[\s-]?(?:1|one)\b|\bfirst\s+day\b|\bwelcome\s+(?:aboard|session|call|meeting)\b", re.I)),
    ("document collection", re.compile(
        r"\bdocument(?:s|ation)?\s+(?:collection|submission|verification|upload|check|signing|review)\b"
        r"|\b(?:collect|submit|submission\s+of|upload|share|verify|verification\s+of|sign)\w*\s+(?:of\s+)?(?:your\s+|the\s+|all\s+)?"
        r"(?:original\s+|pending\s+|required\s+|joining\s+|educational\s+)?(?:documents?|certificates?|payslips?)\b", re.I)),
    ("laptop or asset collection", re.compile(
        r"\blaptop\b|\basset\s+(?:collection|handover|hand[\s-]over|allocation|pick[\s-]?up|return)\b"
        r"|\b(?:id|access)\s+card\b", re.I)),
    # "This is just a trial call before the interview to check the audio and
    # video connections" (3 Sep 2026): the call before an interview is not one.
    ("a trial or test call", re.compile(
        r"\b(?:trial|test|mock|dry[\s-]?run)\s+(?:call|meeting|session)\b"
        r"|\b(?:tech(?:nical)?|connectivity|connection|system)\s+check\s+(?:call|meeting|session)\b", re.I)),
    # An instruction a real interview invite gives as often as a test call
    # does, so it decides only when nothing in the mail says interview.
    ("an audio or video check", re.compile(
        r"\b(?:audio|video|connectivity|connection|system)\s+(?:and\s+(?:audio|video)\s+)?(?:check|test)\b", re.I)),
    # "Offer Acceptance Guidance" (3 Dec 2026): after the offer, not an interview.
    ("an offer discussion", re.compile(
        r"\boffer\s+(?:acceptance|discussion|roll[\s-]?out|release|negotiation|guidance)\b"
        r"|\b(?:salary|compensation|ctc)\s+(?:discussion|negotiation)\b", re.I)),
    ("an internal meeting", re.compile(
        r"\btown\s*hall\b|\ball[\s-]hands\b|\bstand[\s-]?up\b|\bsprint\s+(?:planning|review|retro)"
        r"|\bknowledge\s+transfer\b|\bKT\s+session\b|\btraining\s+session\b|\bwebinar\b|\bworkshop\b"
        r"|\bpayroll\b|\bbank\s+(?:account\s+)?details\b", re.I)),
    # A career-services firm's session (28 Sep 2026: "Career Consultation -
    # <candidate> (<programme>)", with a consultant and a
    # counsellor) arrives exactly like an employer's invite. It is not one.
    ("a career consultation", re.compile(
        r"\bcareer\s+(?:consultation|counsel+ing|guidance|coaching|mentoring|mentorship|advisory|advice"
        r"|growth\s+pathway)\b"
        r"|\b(?:counsel+ing|mentor(?:ing|ship)|coaching)\s+(?:session|call|meeting)\b"
        r"|\b(?:resume|cv|linkedin|profile)\s+(?:review|building|makeover)\s+(?:session|call|meeting)\b", re.I)),
    ("interview preparation", re.compile(
        r"\b(?:mock|practice|dummy)\s+interviews?\b"
        r"|\binterviews?\s+(?:prep|preparation|practice|coaching|training|tips|guidance|readiness)\b"
        r"|\binterview\s*kick\s*start\b", re.I)),
    # After selection, not part of it: 11 Sep and 18 Nov 2026, booked as
    # interviews. The owner booked these on purpose until 15 Dec 2026.
    ("a background verification", re.compile(
        r"\bBGV\b|\bbackground\s+(?:verification|check|screening)\b|\b(?:previous\s+)?employment\s+verification\b"
        r"|\b(?:PF|EPF|UAN)\s+(?:passbook\s+)?(?:validation|verification)\b|\bPF\s+passbook\b"
        r"|\bpre[\s-]?employment\s+screening\b", re.I)),
    ("an exit interview", re.compile(r"\bexit\s+interviews?\b", re.I)),
)

#: Purposes that name what a meeting *is*, as opposed to something asked of
#: the candidate around it ("keep your documents ready", "check your audio").
#: Only these outweigh an interview the mail mentions merely in passing.
_MEETING_PURPOSES = frozenset({
    "onboarding", "a trial or test call", "an offer discussion", "a career consultation",
    "interview preparation", "a background verification", "an exit interview",
})

# -- an interview named, but not as this meeting (15 Dec 2026) ----------------
#
# The interview word decided on its own wherever it stood. Two kinds of
# mention name an interview without the meeting being one:
#
# * another activity built on the word: a mock interview, interview
#   preparation or coaching, an exit interview, a background "screening".
#   These never count.
# * a reference to another meeting: "a trial call before the interview to
#   check the audio and video connections" (3 Sep 2026, booked and marked as
#   an L1 interview), a "pre-interview" briefing. These count only when
#   nothing names what the meeting itself is: "please join ten minutes before
#   the interview" is about the interview it invites to.
_OTHER_ACTIVITY_MENTION = re.compile(
    r"\b(?:mock|practice|dummy|sample)\s+interviews?\b"
    r"|\binterviews?\s+(?:prep|preparation|practice|coaching|training|tips|guidance|readiness|skills)\b"
    r"|\binterview\s*kick\s*start\b"
    r"|\bexit\s+interviews?\b"
    r"|\b(?:background|pre[\s-]?employment|employment|bgv|drug|medical|health)\s+screening\b",
    re.I,
)
_REFERENCE_MENTION = re.compile(
    r"\b(?:before|prior\s+to|ahead\s+of|after|following)\s+(?:(?:the|your|an?|our|this|that|actual|main|real"
    r"|client|scheduled|upcoming|final|technical|tech|L[1-3])\s+){0,3}interviews?\b"
    r"|\bpre[\s-]?interview\b|\bpost[\s-]?interview\b",
    re.I,
)
# A purpose word followed by a job word is a job title: "Onboarding
# Specialist", "Background Verification Executive", "Career Counselling Lead".
# Not when the job word labels a field: "career consultation Consultant: <name>".
_ROLE_AFTER = re.compile(
    r"\s+(?:analyst|specialist|associate|executive|manager|engineer|lead|consultant|coordinator|officer"
    r"|developer|administrator|admin|counsel+or|advisor|trainer|role|position|opening|vacancy)s?\b(?!\s*:)",
    re.I,
)


def without_other_interviews(text, *, references: bool = True) -> str:
    """The text with every mention of an interview that is not this meeting blanked out.

    `references=False` keeps "before the interview" and the like, which may
    well be about the very interview a mail invites to.
    """
    plain = _OTHER_ACTIVITY_MENTION.sub(" ", _plain(text))
    return _REFERENCE_MENTION.sub(" ", plain) if references else plain


def _first_interview_phrase(text: str, *, references: bool = False) -> str:
    """The first words naming this meeting an interview; `references` admits passing ones."""
    m = _INTERVIEW_EVIDENCE.search(without_other_interviews(text, references=not references))
    return m.group(0).strip() if m else ""


def _first_purpose(text: str, *, meeting_only: bool = False) -> tuple[str, str]:
    plain = _plain(text)
    hits = []
    for purpose, pattern in _NON_INTERVIEW_PURPOSES:
        if meeting_only and purpose not in _MEETING_PURPOSES:
            continue
        found = next((m for m in pattern.finditer(plain) if not _ROLE_AFTER.match(plain, m.end())), None)
        if found:
            hits.append((found.start(), purpose, found.group(0).strip()))
    if not hits:
        return "", ""
    _, purpose, phrase = min(hits)
    return purpose, phrase


def invitation_purpose(sources: Iterable[tuple[str, object]]) -> dict:
    """Whether an invitation's own words make it an interview.

    `sources` is `(name, text)` pairs; a name ending in "subject" or "title"
    is the meeting's own name. Returns::

        {"status": "interview" | "not_an_interview" | "insufficient",
         "purpose": "onboarding" | ..., "phrase": "...", "source": "...",
         "interview_phrase": "...", "reason": "..."}
    """
    titles: list[tuple[str, str]] = []
    bodies: list[tuple[str, str]] = []
    for name, text in sources:
        text = str(text or "").strip()
        if not text:
            continue
        (titles if str(name).endswith(("subject", "title")) else bodies).append((str(name), text))
    checked = [name for name, _ in titles + bodies]
    title_interview = next(((n, p) for n, t in titles if (p := _first_interview_phrase(t))), None)
    any_interview = title_interview or next(((n, p) for n, t in bodies if (p := _first_interview_phrase(t))), None)
    # "Ten minutes before the interview": an interview, though maybe not this one.
    passing = None if any_interview else next(
        ((n, p) for n, t in bodies if (p := _first_interview_phrase(t, references=True))), None)
    named = any_interview or passing
    base = {"purpose": "", "phrase": "", "source": "", "sources_checked": checked,
            "interview_phrase": named[1] if named else "",
            "interview_source": named[0] if named else ""}
    for name, text in titles:
        purpose, phrase = _first_purpose(text)
        if not purpose and (around := _REFERENCE_MENTION.search(_plain(text))):
            # A title that places the meeting before or after an interview
            # ("Test call before L1 interview", "Pre-interview briefing").
            purpose, phrase = "a call before or after an interview", around.group(0).strip()
        if purpose and not title_interview:
            return {**base, "status": "not_an_interview", "purpose": purpose, "phrase": phrase, "source": name,
                    "reason": f'{name} names {purpose} ("{phrase}") and does not call the meeting an interview'}
    if not any_interview:
        for name, text in bodies:
            # A passing mention of an interview yields only to what names the
            # meeting itself: the trial call, the consultation, the BGV call.
            purpose, phrase = _first_purpose(text, meeting_only=bool(passing))
            if purpose:
                said = (f'mentions an interview only in passing ("{passing[1]}")' if passing
                        else "nothing in the mail says interview")
                return {**base, "status": "not_an_interview", "purpose": purpose, "phrase": phrase, "source": name,
                        "reason": f'{name} is about {purpose} ("{phrase}") and {said}'}
        if passing:
            return {**base, "status": "interview", "reason": f'{passing[0]} says "{passing[1]}"'}
        reason = ("no interview is named in " + ", ".join(checked)) if checked else "no original text to read"
        return {**base, "status": "insufficient", "reason": reason}
    return {**base, "status": "interview",
            "reason": f'{any_interview[0]} says "{any_interview[1]}"'}

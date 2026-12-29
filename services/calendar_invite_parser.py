"""Deterministic, authenticated RFC 5545 interview invitation parsing.

Calendar data is only promoted to an automatic-booking result when the Gmail
envelope, sender authentication, organizer and attendee all agree.  Anything
less remains on the semantic AI/manual-review path.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from typing import Any, Iterable
from urllib.parse import unquote
from zoneinfo import ZoneInfoNotFoundError

from features import interview_round_evidence as round_evidence


_INTERVIEW_RE = re.compile(r"\b(interview|technical round|managerial round|hr round)\b", re.I)

# Meetings that only happen after selection: onboarding, the offer, joining,
# background and employment verification. They come from the same employer
# domain, to the same candidate, as small Teams meetings, so the employer shape
# alone cannot tell them from a round. Without this, the HR onboarding call
# for a candidate's first day, an "Offer Acceptance Guidance" call, a BGV
# document-verification call and a PF-passbook employment verification were
# each auto-booked as an interview.
#
# The title is read for the meeting's name. A role named after the activity
# ("Onboarding Specialist", "Background Verification Executive") is a job, so
# a job-title word straight after the term keeps the invitation.
_POST_SELECTION_TITLE_RE = re.compile(
    r"\b(?:"
    r"on-?\s?boarding|induction|orientation"
    r"|pre-?\s?joining|joining\s+(?:formalities|kit|call|day|date|process|confirmation|session)"
    r"|(?:date|day)\s+of\s+joining"
    r"|welcome\s+(?:aboard|call|session|meeting)"
    r"|offer\s+(?:acceptance|discussion|guidance|letter|rollout|roll-out|release|signing"
    r"|negotiation|walkthrough|call|meeting)"
    r"|documents?\s+(?:verification|collection|submission|validation)"
    r"|background\s+(?:verification|check|screening)|bgv"
    r"|employment\s+verification|(?:pf|uan)\s+(?:passbook\s+)?(?:validation|verification)"
    r"|new\s+(?:joiner|hire|employee)s?"
    r")\b"
    r"(?!\s+(?:analyst|specialist|associate|executive|manager|engineer|lead|consultant"
    r"|coordinator|officer|developer|administrator|admin)s?\b)",
    re.I,
)
# A title that opens with a greeting ("Welcome To <Company> HR Connect") is a
# welcome, not a round.
_WELCOME_TITLE_RE = re.compile(r"^\W*welcome\s+to\b", re.I)
# The covering note, read only for phrases addressed to someone already
# selected. Single words are left out on purpose: "joining" alone is how every
# invitation says "joining the discussion" or "Joining video calls made
# simpler", and "onboarding" alone appears in job descriptions.
_POST_SELECTION_TEXT_RE = re.compile(
    r"\byour\s+first\s+day\b"
    r"|\bwelcom(?:e|ing)\s+you\s+(?:aboard|onboard|to\s+the\s+team)\b|\bwelcome\s+aboard\b"
    r"|\bonboarding\s+(?:team|process|formalities|session|call|documents?)\b"
    r"|\b(?:smooth|your)\s+onboarding\b"
    r"|\bjoining\s+formalities\b|\bdate\s+of\s+joining\b"
    r"|\b(?:document|background|employment)\s+verification\s+(?:call|meeting|session)\b"
    r"|\boffer\s+acceptance\b",
    re.I,
)

# Consumer mail providers. An invitation from one of these is somebody's own
# diary — a friend, a family event, the candidate inviting themselves — not an
# employer scheduling a round.
_CONSUMER_MAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.co.uk",
    "outlook.com", "hotmail.com", "live.com", "msn.com", "icloud.com", "me.com",
    "proton.me", "protonmail.com", "pm.me", "aol.com", "rediffmail.com",
    "zoho.com", "mail.com", "gmx.com", "yandex.com",
})

# An interview is a small meeting. A mass invitation — a webinar, a careers
# open day, a newsletter event — is not one, however well authenticated.
_MAX_INTERVIEW_ATTENDEES = 5
_CANCELLED_SUBJECT_RE = re.compile(
    r"^\s*(?:(?:re|fw|fwd)\s*:\s*)*(?:cancelled|canceled)\s*:",
    re.I,
)
_STABLE_INTERVIEW_ID_RE = re.compile(r"\b(?=[A-Z0-9]*\d)[A-Z][A-Z0-9]{7,}\b")
_URL_RE = re.compile(r"https?://[^\s<>]+", re.I)
_WINDOWS_TZ = {
    "India Standard Time": "Asia/Kolkata", "Singapore Standard Time": "Asia/Singapore",
    "UTC": "UTC", "GMT Standard Time": "Europe/London",
    # Exchange sometimes serializes UTC as `TZID=Z` rather than using a
    # trailing `Z` datetime. It is still an explicit, non-floating timezone.
    "Z": "UTC",
    "Eastern Standard Time": "America/New_York", "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver", "Pacific Standard Time": "America/Los_Angeles",
}
_MONTHS = {name.lower(): index for index, name in enumerate(
    ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1
)}
_MONTHS.update({name[:3].lower(): value for name, value in list(_MONTHS.items())})


def _explicit_interview_round(*values: str) -> str | None:
    """Return only a round label that is explicitly present in source text."""
    text = " ".join(str(value or "") for value in values)
    level = re.search(r"\bL\s*([12])\b", text, re.I)
    if level:
        return f"L{level.group(1)}"
    for pattern, label in (
        (r"\bHR\s+(?:interview|round)\b|\b(?:interview|round)\s+HR\b", "HR"),
        (r"\bfinal\s+(?:interview|round)\b|\b(?:interview|round)\s+final\b", "Final"),
        (r"\bscreening\s+(?:interview|round)\b|\b(?:interview|round)\s+screening\b", "Screening"),
    ):
        if re.search(pattern, text, re.I):
            return label
    return None


def _unfold(text: str) -> list[str]:
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for line in normalized.split("\n"):
        if line.startswith((" ", "\t")) and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def _decode(value: str) -> str:
    return (value.replace("\\n", "\n").replace("\\N", "\n")
            .replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\"))


def _split_unquoted(text: str, separator: str, limit: int = -1) -> list[str]:
    """Split on `separator` outside double quotes (RFC 5545 quoted parameters)."""
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    for char in text:
        if char == '"':
            quoted = not quoted
        if char == separator and not quoted and (limit < 0 or len(parts) < limit):
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    parts.append("".join(current))
    return parts


def _property(line: str) -> tuple[str, dict[str, str], str] | None:
    # A parameter value holding ":" or ";" is quoted -- Outlook writes
    # TZID="(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi" -- so the name and
    # value split at the first colon outside quotes, not the first colon.
    split = _split_unquoted(line, ":", 1)
    if len(split) < 2:
        return None
    left, value = split
    pieces = _split_unquoted(left, ";")
    params: dict[str, str] = {}
    for item in pieces[1:]:
        if "=" in item:
            key, param = item.split("=", 1)
            params[key.upper()] = param.strip('"')
    return pieces[0].upper(), params, _decode(value.strip())


def _email(value: str) -> str:
    raw = unquote(str(value or "").strip())
    if raw.lower().startswith("mailto:"):
        raw = raw[7:]
    return parseaddr(raw)[1].strip().lower()


def _domain(address: str) -> str:
    return address.rsplit("@", 1)[-1].lower() if "@" in address else ""


def _parse_datetime(value: str, params: dict[str, str]) -> tuple[datetime | None, str | None]:
    raw = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", raw):
        return None, None
    tzid = params.get("TZID")
    try:
        if raw.endswith("Z"):
            parsed = datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return parsed, "UTC"
        if not tzid:
            # A floating time: no zone at all, so India time, as every
            # interview time with no zone written is
            # (`services.interview_timezones.with_ist_default`).
            from services import interview_timezones

            parsed = datetime.strptime(raw, "%Y%m%dT%H%M%S").replace(tzinfo=interview_timezones.operations_zone())
            return parsed, interview_timezones.OPERATIONS_TIMEZONE
        # The shared reader (`services.interview_timezones`) knows IANA names,
        # the Windows ids Outlook writes ("India Standard Time") and its display
        # names ("(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi"). A TZID it
        # cannot settle -- an ambiguous or unknown one -- gives no start, which
        # keeps the invitation off the trusted calendar path.
        from services import interview_timezones

        reading = interview_timezones.read_zone(_WINDOWS_TZ.get(tzid, tzid))
        if not reading.resolved:
            return None, None
        parsed = datetime.strptime(raw, "%Y%m%dT%H%M%S").replace(tzinfo=reading.zone)
        return parsed, reading.label
    except (ValueError, ZoneInfoNotFoundError):
        return None, None


def parse_calendar(text: str) -> dict[str, Any] | None:
    """Return the first VEVENT with a timed DTSTART (a floating one is IST)."""
    method = ""
    event: dict[str, list[tuple[dict[str, str], str]]] = {}
    in_event = False
    for line in _unfold(text):
        parsed = _property(line)
        if not parsed:
            continue
        name, params, value = parsed
        if name == "METHOD" and not in_event:
            method = value.upper()
        elif name == "BEGIN" and value.upper() == "VEVENT":
            in_event = True
        elif name == "END" and value.upper() == "VEVENT":
            break
        elif in_event:
            event.setdefault(name, []).append((params, value))
    if not event:
        return None

    def first(name: str) -> tuple[dict[str, str], str]:
        return (event.get(name) or [({}, "")])[0]

    start, timezone_name = _parse_datetime(first("DTSTART")[1], first("DTSTART")[0])
    end, _ = _parse_datetime(first("DTEND")[1], first("DTEND")[0])
    organizer = _email(first("ORGANIZER")[1])
    attendees = [_email(value) for _params, value in event.get("ATTENDEE", [])]
    description = first("DESCRIPTION")[1]
    location = first("LOCATION")[1]
    urls = _URL_RE.findall(" ".join((description, location, first("URL")[1])))
    sequence_raw = first("SEQUENCE")[1] or "0"
    try:
        sequence = max(0, int(sequence_raw))
    except ValueError:
        sequence = 0
    return {
        "method": method or "REQUEST", "uid": first("UID")[1], "sequence": sequence,
        "status": first("STATUS")[1].upper(), "summary": first("SUMMARY")[1],
        "description": description, "location": location, "organizer": organizer,
        "attendees": [address for address in attendees if address], "start": start,
        "end": end, "timezone": timezone_name, "meeting_link": urls[0].rstrip(".,);>") if urls else None,
    }


#: Services that send an invitation from their own domain on behalf of whoever
#: organised it. Their mail is authenticated as theirs, never as the
#: organiser's, so organiser-equals-sender can never hold for one of them.
#:
#: Short and evidence-led: each of these was found relaying a real interview
#: that the alignment rule then refused. Adding one is a decision, because it
#: is a statement that anything the service relays may book an interview.
#: `google.com` is deliberately absent -- 431 stored invitations contain no
#: case that needs it, and Google's own relay carries invitations from any
#: account there is.
CALENDAR_RELAY_DOMAINS = frozenset({
    "zohocalendar.com", "viazohorecruit.com", "hirepro.in", "risebird.io",
})

#: An invitation organised from a personal mailbox is not an employer's.
#: A relay will carry anybody's invitation -- one arrived in September from a
#: gmail address, inviting a candidate to bring their original certificates --
#: so this is what keeps the exception below from admitting it.
FREE_MAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "ymail.com", "rediffmail.com",
    "outlook.com", "hotmail.com", "live.com", "icloud.com", "me.com", "aol.com",
    "proton.me", "protonmail.com", "zoho.com", "zohomail.com", "mail.com", "gmx.com",
})


def relayed_by_a_calendar_service(organizer: str, sender: str) -> bool:
    """Is this a calendar service carrying somebody else's invitation?

    The organiser-alignment rule exists to refuse a forwarded invitation: the
    mail must come from the organiser, not from whoever passed it on. A
    calendar service breaks that by design -- Zoho sends from
    `noreply@zohocalendar.com` however the invitation was made -- so three real
    interviews in September were refused, read by nobody, and never booked.

    The exception is deliberately narrow. The service must be one we name, and
    the invitation must still say who organised it, at an address that is not a
    personal mailbox: a relay will carry anyone's invitation, and an
    unattributable one is exactly what should not book an interview. Every
    other gate -- authentication of the relay itself, the recipient being an
    attendee, the interview shape, a real start -- is unchanged and still
    applies.
    """
    if not organizer or not sender:
        return False
    if _domain(sender) not in CALENDAR_RELAY_DOMAINS:
        return False
    return _domain(organizer) not in FREE_MAIL_DOMAINS


def _sender_authenticated(decoded: dict[str, Any], sender: str) -> bool:
    auth = str(decoded.get("authentication_results") or "").lower()
    spf = str(decoded.get("received_spf") or "").lower()
    sender_domain = _domain(sender)
    dmarc_ok = "dmarc=pass" in auth and sender_domain and f"header.from={sender_domain}" in auth
    dkim_ok = "dkim=pass" in auth and sender_domain and (
        f"header.d={sender_domain}" in auth or f"header.i=@{sender_domain}" in auth
    )
    spf_ok = ("spf=pass" in auth or spf.startswith("pass")) and sender_domain and sender_domain in (auth + " " + spf)
    return bool(dmarc_ok or dkim_ok or spf_ok)


def _plain_text_interview_cancellation_result(
    decoded: dict[str, Any],
) -> dict[str, Any] | None:
    """Recognize an authenticated calendar-style cancellation without trusting AI.

    Some Exchange/Google calendar cancellation messages do not expose their
    RFC 5545 payload as a downloadable ``.ics`` attachment.  Gmail still
    renders them as cancelled events, but the semantic model only sees the
    subject/body and can mistake the quoted original invitation for a new
    shortlist.  Accept this narrow fallback only when:

    * the message is inbound and sender-authenticated;
    * the subject explicitly begins with Canceled/Cancelled; and
    * the source names an interview, or contains both an explicit interview
      round and a stable enterprise requisition/event identifier.

    The booking service still has to match this event to an existing confirmed
    slot before any mutation occurs.
    """
    if str(decoded.get("message_direction") or "INBOUND").upper() != "INBOUND":
        return None
    sender = _email(str(decoded.get("sender_email") or ""))
    recipient = _email(str(decoded.get("recipient_email") or ""))
    subject = str(decoded.get("subject") or "")
    body = str(decoded.get("body") or "")
    if not sender or not recipient or not _sender_authenticated(decoded, sender):
        return None
    if not _CANCELLED_SUBJECT_RE.search(subject):
        return None

    explicit_round = _explicit_interview_round(subject, body)
    stable_ids = sorted(set(_STABLE_INTERVIEW_ID_RE.findall(subject.upper())))
    if not _INTERVIEW_RE.search(f"{subject}\n{body}") and not (
        explicit_round and stable_ids
    ):
        return None

    evidence_text = f"{subject} | authenticated sender {_domain(sender)}"
    role = _CANCELLED_SUBJECT_RE.sub("", subject, count=1).strip() or None
    return {
        "schema_version": "selection_offer_event_v1",
        "is_recruitment_related": True,
        "is_selection_or_offer_related": True,
        "should_create_review_record": True,
        "status": "INTERVIEW_CANCELLED",
        "primary_status": "INTERVIEW_CANCELLED",
        "classification": "interview_cancelled",
        "candidate_status": "Interview Cancelled",
        "confidence": 0.99,
        "ignore_reason": None,
        "reason": (
            "Authenticated inbound calendar-style cancellation with an "
            "explicit cancelled subject."
        ),
        "candidate": {"name": None, "email": recipient},
        "company": {"name": None, "domain": _domain(sender)},
        "job": {"title": role, "employment_type": None, "location": None},
        "recruiter": {
            "name": decoded.get("sender_name"),
            "email": sender,
        },
        "interview": {
            "date": None,
            "time": None,
            "timezone": None,
            "mode": None,
            "round": explicit_round,
            "location": None,
            "meeting_link": None,
            "stable_ids": stable_ids,
        },
        "offer": {
            "offer_detected": False,
            "offer_letter_detected": False,
            "appointment_letter_detected": False,
            "offer_date": None,
            "offered_ctc": None,
            "currency": None,
            "joining_date": None,
            "offer_expiry_date": None,
        },
        "attachments": [],
        "evidence": [{
            "source": "EMAIL_SUBJECT",
            "meaning": "INTERVIEW_CANCELLED",
            "text": evidence_text[:500],
        }],
        "risk_flags": [],
        "requires_manual_review": False,
        "summary": f"Trusted interview cancellation: {subject}",
        "recommended_action": (
            "Match the cancellation to an existing confirmed interview slot."
        ),
        "classification_source": "STRUCTURED_EMAIL_VERIFIED",
        "structured_validation_status": "TRUSTED",
        "ai_validation_status": "NOT_REQUIRED",
        "ai_status": "NOT_REQUIRED",
        "validation_status": "VALIDATED",
        "email_intent": "INTERVIEW_CANCELLATION",
        "document_type": "INTERVIEW_INVITATION_DOCUMENT",
        "is_candidate_specific": True,
        "is_job_outcome": False,
        "is_current_event": True,
        "is_questionnaire": False,
        "is_promotional_or_job_ad": False,
        "is_historical_information": False,
        "historical_employment_evidence": False,
        "lifecycle_event": "NONE",
        "interview_event": "INTERVIEW_CANCELLED",
        "business_domain": "INTERVIEW_TRACKING",
        "evidence_summary": evidence_text[:1000],
        "schedule_state": "UNKNOWN",
    }


# Month spellings accepted in plain-text invitations, in either order.
_MONTH_WORD = (
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?"
    r"|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
# The year is optional in both orders, and TCS writes it with no separator at
# all ("15th September26"), so none is required. It must not swallow the hour
# of a following clock time: "Sep 3 10:30 AM" is the 3rd at half past ten, not
# the year 2010.
_YEAR = r"(?:[\s,]*(\d{2,4})\b(?!\s*:))?"
# A month name must not be the start of an ordinary word - "3 Marching orders"
# names no date - but "September26" must still end it.
_MONTH_END = r"(?![a-z])"
# "3 September 2026" / "3rd Sep, 26" / "15th September26" / "3rd September"
_DAY_FIRST = re.compile(
    r"\b([0-3]?\d)(?:st|nd|rd|th)?\b[\s,]+" + _MONTH_WORD + _MONTH_END + _YEAR, re.I,
)
# "September 3, 2026" / "Sep 3"
_MONTH_FIRST = re.compile(
    r"\b" + _MONTH_WORD + _MONTH_END + r"[\s,]+([0-3]?\d)(?:st|nd|rd|th)?\b" + _YEAR, re.I,
)


def _nearest_occurrence(reference: datetime, month: int, day: int) -> datetime | None:
    """The instance of month/day closest to the message's own send date.

    An invitation that omits the year means the next one coming up, which is
    also how a December mail about a January interview has to read.
    """
    base = reference.date() if isinstance(reference, datetime) else reference
    best: tuple[int, datetime] | None = None
    for year in (base.year - 1, base.year, base.year + 1):
        try:
            candidate = datetime(year, month, day)
        except ValueError:
            continue  # 29 February outside a leap year
        delta = abs((candidate.date() - base).days)
        if best is None or delta < best[0]:
            best = (delta, candidate)
    # Nothing within a year of the message is not a reading of that message.
    if best is None or best[0] > 366:
        return None
    return best[1]


def _plain_date(text: str, reference: datetime) -> datetime | None:
    """The interview day from plain text, in either month order.

    Recruiters write the day both ways - "3rd September 2026" and
    "September 3, 2026" - and routinely leave the year out altogether
    ("Interview scheduled on 3rd Sep at 5:00 PM IST"). Only the day-first
    spelling carrying an explicit year was read here, so every other wording
    yielded no date at all.

    That is not a harmless miss. When routing does not send a message to the
    AI, this parser is the only thing that can classify it, so an unread date
    drops an authenticated invitation as not recruitment-related and the slot
    is never booked.

    A missing year is resolved against `reference`, the message's own send
    time. Nothing is guessed between two competing readings: a spelling that
    states its year still wins, an all-numeric date keeps its existing
    day-first-only handling, and a date that resolves into the past is still
    refused by the booking validator downstream.
    """
    found: list[tuple[int, int, int, str | None]] = []
    for pattern, order in ((_DAY_FIRST, "dmy"), (_MONTH_FIRST, "mdy")):
        for hit in pattern.finditer(text):
            first, second, year_text = hit.group(1), hit.group(2), hit.group(3)
            day_text, month_name = (first, second) if order == "dmy" else (second, first)
            month = _MONTHS.get(month_name[:3].lower())
            if month:
                found.append((hit.start(), int(day_text), month, year_text))
    if found:
        # A spelling that states its year is preferred over one that does not,
        # so text which already parsed still parses to exactly the same day.
        dated = [row for row in found if row[3]]
        _, day, month, year_text = min(dated or found, key=lambda row: row[0])
        if not year_text:
            return _nearest_occurrence(reference, month, day)
        year = int(year_text)
        if year < 100:
            year += 2000
        try:
            return datetime(year, month, day)
        except ValueError:
            return None

    # Enterprise interview emails often use the unambiguous Indian date form
    # (DD-MM-YYYY), for example "25-07-2026 10:30 IST".  Treat it as a date,
    # not as an AI-only signal, so a valid invitation is tracked immediately.
    numeric = re.search(r"\b([0-3]?\d)[/-]([01]?\d)[/-](\d{2,4})\b", text)
    if not numeric:
        return None
    day, month, year_text = numeric.groups()
    year = int(year_text)
    if year < 100:
        year += 2000
    try:
        return datetime(year, int(month), int(day))
    except ValueError:
        return None


def _clock(hour: str, minute: str | None, meridiem: str) -> tuple[int, int]:
    value = int(hour) % 12
    if meridiem.upper() == "PM":
        value += 12
    return value, int(minute or 0)


def _timezone_policy(sender_domain: str, text: str, at: Any = None) -> tuple[str | None, str | None]:
    """The zone of the invitation's time, through `services.interview_timezones`.

    The zone written beside the time comes first ("7am - 7:30am (UTC)"), then
    the one zone the text writes for its times. It used to be the first of
    IST/UTC/GMT anywhere in the text, so "GMT+05:30" was read as UTC and
    "Coordinated Universal Time" fell through to the sender policy. Only when
    nothing is written does the operator's sender policy apply, and without
    one the time is India time (`DEFAULT_IST`); an ambiguous or conflicting
    zone gives none, so the mail is not trusted here.
    """
    from services import interview_timezones as zones

    reading = zones.find_zone(text, at=at) if at is not None else zones.find_zone(text)
    if reading.problem == zones.NOT_FOUND:
        reading = zones.find_zone(text)
    if reading.resolved:
        return reading.label, "EXPLICIT"
    if reading.problem != zones.MISSING:
        return None, None
    policy = zones.sender_default_zone(sender_domain)
    if policy.resolved:
        return policy.label, "DOMAIN_POLICY"
    return zones.OPERATIONS_TIMEZONE, "DEFAULT_IST"


def _plain_text_interview_result(decoded: dict[str, Any]) -> dict[str, Any] | None:
    if str(decoded.get("message_direction") or "INBOUND").upper() != "INBOUND":
        return None
    sender = _email(str(decoded.get("sender_email") or ""))
    recipient = _email(str(decoded.get("recipient_email") or ""))
    subject, body = str(decoded.get("subject") or ""), str(decoded.get("body") or "")
    text = f"{subject}\n{body}"
    # Gmail can deliver calendar invitations through an alias, forwarding rule,
    # or distribution address.  The connected mailbox is the authoritative
    # recipient; a mismatch in the visible To header must not discard an
    # authenticated invitation that actually arrived in that mailbox.
    if not sender or not recipient:
        return None
    # The interview word has to name this meeting: not a mock interview, not
    # "interview tips", not the trial call "before the interview".
    if not _sender_authenticated(decoded, sender) or not _INTERVIEW_RE.search(
        round_evidence.without_other_interviews(text)
    ):
        return None
    if _names_a_non_interview_session((("email.subject", subject), ("email.body", body))):
        return None
    invitation = re.search(r"\b(invite|invitation|please\s+join|interview\s+details|interview\s+will\s+be)\b", text, re.I)
    meeting_links = [url.rstrip(".,);>") for url in _URL_RE.findall(text) if any(
        host in url.lower() for host in ("teams.microsoft.com", "meet.google.com", "zoom.us")
    )]
    reference = decoded.get("sent_at") if isinstance(decoded.get("sent_at"), datetime) else datetime.now(timezone.utc)
    day = _plain_date(text, reference)
    time_match = re.search(r"\b(0?[1-9]|1[0-2])(?::([0-5]\d))?\s*(AM|PM)\b", text, re.I)
    time_24_match = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\s*(?:IST|UTC|GMT)\b", text, re.I)
    if time_match:
        hour, minute = _clock(*time_match.groups())
    elif time_24_match:
        hour, minute = (int(time_24_match.group(1)), int(time_24_match.group(2)))
    else:
        hour, minute = None, None
    timezone_name, timezone_source = _timezone_policy(
        _domain(sender), text, at=(hour * 60 + minute) if hour is not None else None,
    )
    if not (invitation and meeting_links and day and hour is not None and timezone_name):
        return None
    from services import interview_timezones

    # A written offset ("UTC+05:30") is a label ZoneInfo cannot open.
    zone = interview_timezones.resolve(timezone_name)
    if zone is None:
        return None
    start = day.replace(hour=hour, minute=minute, tzinfo=zone)
    schedule_state = "PAST" if start <= datetime.now(zone) else "FUTURE"
    company_name = "Tata Consultancy Services" if _domain(sender) == "tcs.com" else None
    evidence_text = f"{subject} | {start.strftime('%Y-%m-%d %I:%M %p')} {timezone_name}"
    return {
        "schema_version": "selection_offer_event_v1", "is_recruitment_related": True,
        "is_selection_or_offer_related": True, "should_create_review_record": True,
        "status": "INTERVIEW_CONFIRMED", "primary_status": "INTERVIEW_CONFIRMED",
        "classification": "interview_confirmed", "candidate_status": "Interview Confirmed",
        "confidence": 0.98, "ignore_reason": None,
        "reason": "Authenticated inbound interview invitation with explicit date, time and meeting link.",
        "candidate": {"name": None, "email": recipient},
        "company": {"name": company_name, "domain": _domain(sender)},
        "job": {"title": None, "employment_type": None, "location": None},
        "recruiter": {"name": decoded.get("sender_name"), "email": sender},
        "interview": {"date": start.date().isoformat(), "time": start.strftime("%I:%M %p"),
                      "timezone": timezone_name, "mode": "Online",
                      "round": _explicit_interview_round(subject, body),
                      "location": "Microsoft Teams" if "teams.microsoft.com" in meeting_links[0] else None,
                      "meeting_link": meeting_links[0]},
        "offer": {"offer_detected": False, "offer_letter_detected": False,
                  "appointment_letter_detected": False, "offer_date": None, "offered_ctc": None,
                  "currency": None, "joining_date": None, "offer_expiry_date": None},
        "attachments": [],
        "evidence": [{"source": "EMAIL_BODY", "meaning": "INTERVIEW_CONFIRMED", "text": evidence_text[:500]}],
        "risk_flags": [], "requires_manual_review": False,
        "summary": f"Trusted interview invitation from {_domain(sender)} for {evidence_text}.",
        "recommended_action": "Apply automatic interview booking safety checks.",
        "classification_source": "STRUCTURED_EMAIL_VERIFIED",
        "structured_validation_status": "TRUSTED", "timezone_source": timezone_source,
        "ai_validation_status": "NOT_REQUIRED", "ai_status": "NOT_REQUIRED",
        "validation_status": "VALIDATED", "email_intent": "INTERVIEW_INVITATION",
        "document_type": "NONE", "is_candidate_specific": True, "is_job_outcome": False,
        "is_current_event": schedule_state == "FUTURE", "is_questionnaire": False, "is_promotional_or_job_ad": False,
        "is_historical_information": False, "historical_employment_evidence": False,
        "lifecycle_event": "NONE", "interview_event": "INTERVIEW_CONFIRMED",
        "business_domain": "INTERVIEW_TRACKING", "evidence_summary": evidence_text[:1000],
        "schedule_state": schedule_state,
    }


def employer_invitation_shape(sender: str, recipient: str, attendee_count: int) -> bool:
    """An outside organisation inviting this candidate to a small meeting.

    This is what separates a recruiting invitation from everything else in a
    jobseeker's calendar once authentication has already been proved. Three
    things have to hold, and each excludes a specific false positive:

    * the sender is on a different domain from the candidate — an invitation
      from the candidate's own address is their own diary, not a round;
    * that domain is not a consumer mail provider — a friend's Gmail invite is
      not an employer;
    * the meeting is small — a webinar or careers open day is authenticated and
      external and still is not an interview.

    Public because the contradiction tie-breaker in
    `services.calendar_interview_evidence` has to ask the same question after
    the model has answered. It used to ask it again with a word list of its
    own, and vetoed invitations this function had already accepted.
    """
    sender_domain = _domain(sender)
    recipient_domain = _domain(recipient)
    if not sender_domain or sender_domain == recipient_domain:
        return False
    if sender_domain in _CONSUMER_MAIL_DOMAINS:
        return False
    return 0 < attendee_count <= _MAX_INTERVIEW_ATTENDEES


def _is_employer_invitation(sender: str, recipient: str, invite: dict[str, Any]) -> bool:
    return employer_invitation_shape(sender, recipient, len(invite.get("attendees") or []))


def _accepts_as_interview(
    decoded: dict[str, Any],
    invite: dict[str, Any],
    sender: str,
    recipient: str,
    subject: str,
) -> bool:
    """Whether a trusted calendar invitation counts as an interview.

    The keyword used to be mandatory, and that veto discarded a real booking:
    Sourcebae titled the event "Fullstack Ai || <candidate name>", which is how
    recruiters normally title them — by the role, not by the ceremony. Every
    other signal had already passed, so the invitation was cryptographically
    authenticated, organizer-aligned, addressed to the monitored candidate and
    carried a valid start, and it was dropped because the title lacked a word.

    The keyword is still *sufficient* on its own, so nothing that worked before
    stops working. It is simply no longer *necessary* when the invitation is
    plainly an employer inviting this candidate -- unless the invitation names
    a meeting that only follows selection (`names_a_post_selection_meeting`):
    the employer is the same, the shape is the same, and it is not a round.

    Since 15 Dec 2026 the keyword counts only where it names this meeting, and
    a session the invitation names as something else refuses first, whatever
    else it says: a career consultation, a mock interview or interview
    preparation, the trial call "before the interview", a background check
    (`_names_a_non_interview_session`).
    """
    if _names_a_non_interview_session((
        ("email.subject", subject), ("calendar.title", invite["summary"]),
        ("calendar.description", invite["description"][:2000]),
        ("email.body", str(decoded.get("body") or "")[:2000]),
    )):
        return False
    if _INTERVIEW_RE.search(round_evidence.without_other_interviews(
        " ".join((subject, invite["summary"], invite["description"][:500]))
    )):
        return True
    if names_a_post_selection_meeting(
        (subject, invite["summary"]),
        (invite["description"][:2000], str(decoded.get("body") or "")[:2000]),
    ):
        return False
    return _is_employer_invitation(sender, recipient, invite)


#: What the invitation reader calls a session that is no interview, even from
#: an employer and even where the word "interview" appears: a career-services
#: consultation, interview preparation or a mock interview, a trial or test
#: call ahead of the real one, a background check, an exit interview (15 Dec
#: 2026). Onboarding and the offer stay with `names_a_post_selection_meeting`.
_NON_INTERVIEW_SESSIONS = frozenset({
    "a career consultation", "interview preparation", "a trial or test call",
    "a background verification", "an exit interview", "a call before or after an interview",
})


def _names_a_non_interview_session(sources) -> bool:
    """Whether the invitation's own words, read in context, name such a session."""
    verdict = round_evidence.invitation_purpose(sources)
    return verdict["status"] == "not_an_interview" and verdict["purpose"] in _NON_INTERVIEW_SESSIONS


def names_a_post_selection_meeting(titles: Iterable[str], texts: Iterable[str] = ()) -> bool:
    """Whether an invitation is for onboarding, the offer, joining or verification.

    `titles` are the subject and the calendar SUMMARY; `texts` the description
    and the covering note. Only an invitation with no interview word reaches
    this, so a title such as "Onboarding Specialist - Technical Round" is still
    accepted by the keyword before it is asked.
    """
    for title in titles:
        title = str(title or "")
        if _POST_SELECTION_TITLE_RE.search(title) or _WELCOME_TITLE_RE.search(title):
            return True
    return any(_POST_SELECTION_TEXT_RE.search(str(text or "")) for text in texts)


def trusted_interview_result(decoded: dict[str, Any], attachments: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Build a validated classifier result only for a trusted calendar invite."""
    cancellation = _plain_text_interview_cancellation_result(decoded)
    if cancellation:
        return cancellation
    calendars = [item for item in attachments if str(item.get("filename") or "").lower().endswith(".ics")]
    if not calendars:
        return _plain_text_interview_result(decoded)
    # Google Calendar attaches the invitation twice: once inline as
    # text/calendar and once as a named invite.ics. Two copies of one event are
    # not the ambiguous multi-event mail this guard exists for, so identical
    # invitations are collapsed before counting. A mail carrying genuinely
    # different events is still refused.
    distinct: dict[Any, dict[str, Any]] = {}
    for item in calendars:
        text = str(item.get("text") or "")
        parsed = parse_calendar(text)
        key = (
            (parsed["uid"], parsed["sequence"], parsed["method"])
            if parsed and parsed.get("uid")
            else ("unparsed", " ".join(text.split()))
        )
        distinct.setdefault(key, item)
    if len(distinct) != 1:
        return None
    invite = parse_calendar(str(next(iter(distinct.values())).get("text") or ""))
    if not invite or not invite["uid"] or invite["method"] not in {"REQUEST", "CANCEL"}:
        return None
    sender = _email(str(decoded.get("sender_email") or ""))
    recipient = _email(str(decoded.get("recipient_email") or ""))
    organizer = invite["organizer"]
    organizer_aligned = (
        organizer == sender
        or bool(organizer and _domain(organizer) == _domain(sender))
        # ...or a calendar service carrying the organiser's invitation, which
        # can never be same-domain and is why three September interviews were
        # refused (`relayed_by_a_calendar_service`).
        or relayed_by_a_calendar_service(organizer, sender)
    )
    # Enterprise recruiting systems commonly send an invite through a shared
    # talent-acquisition mailbox while naming the individual recruiter as the
    # organizer. Exact-address equality is therefore too strict; authenticated
    # same-domain alignment remains required and cross-domain organizers fail.
    if not sender or not recipient or not organizer_aligned or recipient not in invite["attendees"]:
        return None
    if not _sender_authenticated(decoded, sender):
        return None
    subject = str(decoded.get("subject") or "")
    # Who is inviting this candidate: the organiser when a calendar service is
    # merely carrying the invitation, the sender otherwise. Judging the shape
    # on the relay's own domain would make any small meeting it relays look
    # like an employer's -- a party invitation included.
    inviter = organizer if relayed_by_a_calendar_service(organizer, sender) else sender
    if not _accepts_as_interview(decoded, invite, inviter, recipient, subject):
        return None

    cancelled = invite["method"] == "CANCEL" or invite["status"] == "CANCELLED"
    if not cancelled and (not invite["start"] or not invite["timezone"]):
        return None
    start = invite["start"]
    schedule_state = "PAST" if start and start <= datetime.now(start.tzinfo) else "FUTURE"
    status = "INTERVIEW_CANCELLED" if cancelled else "INTERVIEW_CONFIRMED"
    classification = "interview_cancelled" if cancelled else "interview_confirmed"
    candidate_status = "Interview Cancelled" if cancelled else "Interview Confirmed"
    local_start = start if start else None
    duration = (invite["end"] - start) if start and invite["end"] and invite["end"] > start else timedelta(minutes=30)
    mode = "Online" if invite["meeting_link"] else "In Person"
    evidence_text = f"{invite['summary']} — {local_start.isoformat() if local_start else 'cancelled'}"
    return {
        "schema_version": "selection_offer_event_v1", "is_recruitment_related": True,
        "is_selection_or_offer_related": True, "should_create_review_record": True,
        "status": status, "primary_status": status, "classification": classification,
        "candidate_status": candidate_status, "confidence": 0.99, "ignore_reason": None,
        "reason": "Authenticated RFC 5545 calendar invitation with matching organizer and candidate attendee.",
        # The calendar's own identity for this meeting. A recruiter sends the
        # covering note and the invitation as two separate mails describing one
        # interview, and Google attaches the invitation twice; the UID is what
        # ties all of those to a single event, and SEQUENCE is what tells a
        # reschedule apart from a resend.
        "calendar_uid": invite["uid"],
        "calendar_sequence": invite["sequence"],
        "candidate": {"name": None, "email": recipient},
        "company": {"name": None, "domain": _domain(sender)},
        "job": {"title": invite["summary"], "employment_type": None, "location": invite["location"] or None},
        "recruiter": {"name": decoded.get("sender_name"), "email": sender},
        "interview": {
            "date": local_start.date().isoformat() if local_start else None,
            "time": local_start.strftime("%I:%M %p") if local_start else None,
            "timezone": invite["timezone"], "mode": mode,
            "round": _explicit_interview_round(subject, invite["summary"], invite["description"]),
            "location": invite["location"] or None, "meeting_link": invite["meeting_link"],
            "duration_minutes": int(duration.total_seconds() // 60),
        },
        "offer": {"offer_detected": False, "offer_letter_detected": False,
                  "appointment_letter_detected": False, "offer_date": None,
                  "offered_ctc": None, "currency": None, "joining_date": None,
                  "offer_expiry_date": None},
        "attachments": [{"type": "INTERVIEW_INVITATION", "filename": calendars[0].get("filename") or "invite.ics", "confidence": 1.0}],
        "evidence": [{"source": "ATTACHMENT", "meaning": status, "text": evidence_text[:500]}],
        "risk_flags": [], "requires_manual_review": False,
        "summary": f"Trusted calendar invite: {invite['summary']}",
        "recommended_action": "Apply automatic interview booking safety checks.",
        "classification_source": "ICALENDAR_VERIFIED", "calendar_validation_status": "TRUSTED",
        "ai_validation_status": "NOT_REQUIRED", "ai_status": "NOT_REQUIRED",
        "validation_status": "VALIDATED",
        "email_intent": "INTERVIEW_CANCELLATION" if cancelled else "INTERVIEW_INVITATION",
        "document_type": "INTERVIEW_INVITATION_DOCUMENT", "is_candidate_specific": True,
        "is_job_outcome": False, "is_current_event": schedule_state == "FUTURE", "is_questionnaire": False,
        "is_promotional_or_job_ad": False, "is_historical_information": False,
        "historical_employment_evidence": False, "lifecycle_event": "NONE",
        "interview_event": status, "business_domain": "INTERVIEW_TRACKING",
        "evidence_summary": evidence_text[:1000], "schedule_state": schedule_state,
        "calendar": {
            "uid": invite["uid"], "sequence": invite["sequence"],
            "method": invite["method"], "summary": invite["summary"],
            "organizer": invite["organizer"],
            "attendee_count": len(invite["attendees"]),
            # Whose people were invited besides the sender's and the candidate:
            # a guest from another company means the sender may only be placing.
            "guest_domains": sorted({_domain(a) for a in invite["attendees"]}
                                    - {_domain(sender), _domain(organizer), _domain(recipient), ""}),
            "has_dtend": bool(invite["end"]),
        },
    }

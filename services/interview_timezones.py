"""Interview times, from the zone the source wrote them in to India time.

Operations run on India time: every interview is stored and shown as
Asia/Kolkata. This module is the one place that decides what zone a source
meant and converts its clock to IST, and every path that reads an interview
time uses it -- the booking form's screenshot reader
(`features.ollama_invite_extract`), the Gmail mail agent and its auto-booking
(`services.recruitment_mail_agent`, `services.interview_auto_booking`), the
calendar and plain-text invitation parsers (`services.calendar_invite_parser`,
`services.recruitment_semantics`), the OCR fallback
(`features.slot_screenshot_parse`) and the booking save
(`core.public_slot_api`).

Why it exists. A TCS invite read "Tue Dec 8, 2026 7am - 7:30am (UTC)". The
booking form filled "Interview date & time (IST)" with 07:00 - 07:30, because
the screenshot reader returned the invite's own clock and nothing converted it.
The right answer is 12:30 PM - 1:00 PM IST.

Three questions, answered in order:

1. **What did the source write?** `read_zone` reads one zone label -- an IANA
   name (``America/New_York``), an abbreviation (``UTC``, ``EST``), a full name
   (``Coordinated Universal Time``), a numeric offset (``GMT+05:30``) or an
   Outlook display name (``(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi``).
   `find_zone` finds the label written next to a clock time in free text, the
   way Gmail ("7am - 7:30am (UTC)"), Outlook and recruiters write it.

2. **Is it one zone?** Some labels are not. ``CST`` is US Central, China and
   Cuba; ``BST`` is British Summer and Bangladesh; ``IST`` is India -- and
   Israel or Ireland when the source also names one of those. None of these is
   guessed: the result says `NEEDS_REVIEW` and a person decides.

   **A time with no zone written at all is IST** (`with_ist_default`). Bookings
   are made in India for India: a recruiter who writes "11:00 AM" and nothing
   else means India time, and holding every such invite for a person left
   real interviews off Daily Ops. Only an *absent* zone defaults; a label that
   is written but ambiguous, unknown or contradicted still goes to a person,
   because there the source said something and a guess could book the wrong
   hour. The default is marked (`ZoneReading.assumed`, evidence
   ``zone_assumed``) so an audit can tell it from an IST the source wrote.

3. **What is it in IST?** `convert_to_ist` converts the start and end,
   carrying the date when the conversion crosses midnight, leaves an IST time
   exactly as it is (never converted twice), and keeps the original -- the
   source's own date, clock, zone and words -- beside the IST values, so the
   booking can always be checked against what the invite said.

**Abbreviations map to a place, not a fixed offset.** ``EST`` is
America/New_York rather than tzdata's literal ``EST`` (a fixed -05:00): a
sender who writes EST in July means -04:00, and the place lets the interview
date pick the right offset. A written numeric offset is the opposite: it is
absolute, so it is used exactly as written.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date as date_type, datetime, timedelta, timezone as fixed_timezone, tzinfo
from typing import Any, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

#: Where operations happen. Every stored booking is expressed in this zone.
OPERATIONS_TIMEZONE = "Asia/Kolkata"
_IST = ZoneInfo(OPERATIONS_TIMEZONE)

# What a conversion concluded.
CONVERTED = "converted"        # the source was in another zone; the clock moved
ALREADY_IST = "already_ist"    # the source was IST; nothing was converted
NEEDS_REVIEW = "needs_review"  # the zone could not be settled; a person decides

# Why a zone could not be used.
MISSING = "missing"      # no zone is written
AMBIGUOUS = "ambiguous"  # what is written names more than one zone
UNKNOWN = "unknown"      # what is written is not a zone we recognise
CONFLICT = "conflict"    # the source writes two different zones for it
NOT_FOUND = "not_found"  # find_zone: the clock asked about is not in the text

#: Bumped when the shape of `IstConversion.evidence()` changes.
#: 2: ``zone_assumed`` -- IST used because the source wrote no zone.
EVIDENCE_VERSION = 2

#: What a field holds when the source wrote no zone: a model asked for the
#: zone fills the field anyway ("unknown", "not specified"). These say nothing
#: was written, which is not the same as writing a zone we cannot read.
_NO_ZONE_WRITTEN = {
    "none", "null", "nil", "n/a", "na", "-", "--", "unknown", "not specified", "unspecified",
    "not mentioned", "not given", "not provided", "not stated", "not available", "no timezone",
    "no time zone",
}

# ── What a label means ──────────────────────────────────────────────────────

#: Abbreviations that name one place. Standard and daylight spellings resolve
#: to the same place; the interview date then decides which offset applies.
_ABBREVIATIONS = {
    "IST": "Asia/Kolkata",
    "UTC": "UTC", "GMT": "UTC", "UT": "UTC", "Z": "UTC", "ZULU": "UTC",
    "EST": "America/New_York", "EDT": "America/New_York", "ET": "America/New_York",
    "CDT": "America/Chicago", "CT": "America/Chicago",
    "MST": "America/Denver", "MDT": "America/Denver", "MT": "America/Denver",
    "PST": "America/Los_Angeles", "PDT": "America/Los_Angeles", "PT": "America/Los_Angeles",
    "AKST": "America/Anchorage", "AKDT": "America/Anchorage", "HST": "Pacific/Honolulu",
    "WET": "Europe/Lisbon", "WEST": "Europe/Lisbon",
    "CET": "Europe/Paris", "CEST": "Europe/Paris",
    "EET": "Europe/Athens", "EEST": "Europe/Athens", "MSK": "Europe/Moscow",
    "GST": "Asia/Dubai", "PKT": "Asia/Karachi", "NPT": "Asia/Kathmandu",
    "SLST": "Asia/Colombo", "ICT": "Asia/Bangkok", "WIB": "Asia/Jakarta",
    "MYT": "Asia/Kuala_Lumpur", "SGT": "Asia/Singapore", "HKT": "Asia/Hong_Kong",
    "PHT": "Asia/Manila", "JST": "Asia/Tokyo", "KST": "Asia/Seoul",
    "AWST": "Australia/Perth", "ACST": "Australia/Adelaide", "ACDT": "Australia/Adelaide",
    "AEST": "Australia/Sydney", "AEDT": "Australia/Sydney",
    "NZST": "Pacific/Auckland", "NZDT": "Pacific/Auckland",
    "SAST": "Africa/Johannesburg", "WAT": "Africa/Lagos", "EAT": "Africa/Nairobi",
    "IDT": "Asia/Jerusalem",
}

#: Abbreviations that name more than one zone. Never resolved on their own.
_AMBIGUOUS_ABBREVIATIONS = {
    "CST": "CST can mean US Central (UTC-6), China Standard (UTC+8) or Cuba Standard (UTC-5) time",
    "BST": "BST can mean British Summer Time (UTC+1) or Bangladesh Standard Time (UTC+6)",
    "AST": "AST can mean Atlantic Standard Time (UTC-4) or Arabia Standard Time (UTC+3)",
    "SST": "SST can mean Samoa Standard Time (UTC-11) or Singapore Standard Time (UTC+8)",
}

#: Spellings too short or too common to trust in free text. They are still
#: accepted as a field value ("Z" from a calendar, "UT" from a model).
_FIELD_ONLY_ABBREVIATIONS = {"Z", "ZULU", "UT"}

#: IST is India almost always here, but Israel and Ireland write it too.
_IST_ALTERNATIVES = re.compile(r"\b(?:israel|jerusalem|tel[\s-]?aviv|irish|ireland|dublin)\b", re.I)
_IST_AMBIGUITY = (
    "IST can mean India (UTC+5:30), Israel (UTC+2) or Irish (UTC+1) Standard Time, "
    "and this source also mentions Israel or Ireland"
)

#: Full names, including the Windows zone ids Outlook writes in calendar TZIDs.
_NAMES = {
    "india standard time": "Asia/Kolkata", "indian standard time": "Asia/Kolkata",
    "india time": "Asia/Kolkata", "chennai, kolkata, mumbai, new delhi": "Asia/Kolkata",
    "coordinated universal time": "UTC", "universal time": "UTC", "greenwich mean time": "UTC",
    "eastern time": "America/New_York", "eastern standard time": "America/New_York",
    "eastern daylight time": "America/New_York", "us eastern time": "America/New_York",
    "central time": "America/Chicago", "central standard time": "America/Chicago",
    "central daylight time": "America/Chicago",
    "mountain time": "America/Denver", "mountain standard time": "America/Denver",
    "mountain daylight time": "America/Denver",
    "pacific time": "America/Los_Angeles", "pacific standard time": "America/Los_Angeles",
    "pacific daylight time": "America/Los_Angeles",
    "gmt standard time": "Europe/London", "british summer time": "Europe/London",
    "uk time": "Europe/London", "london time": "Europe/London",
    "central european time": "Europe/Paris", "central european summer time": "Europe/Paris",
    "central europe standard time": "Europe/Paris", "w. europe standard time": "Europe/Berlin",
    "romance standard time": "Europe/Paris", "eastern european time": "Europe/Athens",
    "gulf standard time": "Asia/Dubai", "arabian standard time": "Asia/Dubai",
    "arab standard time": "Asia/Riyadh", "arabia standard time": "Asia/Riyadh",
    "singapore time": "Asia/Singapore", "singapore standard time": "Asia/Singapore",
    "china standard time": "Asia/Shanghai", "japan standard time": "Asia/Tokyo",
    "tokyo standard time": "Asia/Tokyo", "korea standard time": "Asia/Seoul",
    "aus eastern standard time": "Australia/Sydney", "australian eastern standard time": "Australia/Sydney",
    "australian eastern daylight time": "Australia/Sydney", "australian eastern time": "Australia/Sydney",
    "new zealand standard time": "Pacific/Auckland", "new zealand daylight time": "Pacific/Auckland",
    "pakistan standard time": "Asia/Karachi", "nepal standard time": "Asia/Kathmandu",
    "nepal time": "Asia/Kathmandu", "sri lanka standard time": "Asia/Colombo",
    "bangladesh standard time": "Asia/Dhaka", "israel standard time": "Asia/Jerusalem",
    "israel daylight time": "Asia/Jerusalem", "jerusalem standard time": "Asia/Jerusalem",
    "south africa standard time": "Africa/Johannesburg",
}

#: Cities in Outlook display names: "(UTC+00:00) Dublin, Edinburgh, Lisbon, London".
#: The city, not the offset, is what carries daylight saving.
_DISPLAY_CITIES = (
    ("kolkata", "Asia/Kolkata"), ("mumbai", "Asia/Kolkata"), ("new delhi", "Asia/Kolkata"),
    ("chennai", "Asia/Kolkata"), ("london", "Europe/London"), ("edinburgh", "Europe/London"),
    ("dublin", "Europe/Dublin"), ("eastern time (us", "America/New_York"),
    ("central time (us", "America/Chicago"), ("mountain time (us", "America/Denver"),
    ("pacific time (us", "America/Los_Angeles"), ("singapore", "Asia/Singapore"),
    ("kuala lumpur", "Asia/Kuala_Lumpur"), ("abu dhabi", "Asia/Dubai"), ("muscat", "Asia/Dubai"),
    ("amsterdam", "Europe/Amsterdam"), ("berlin", "Europe/Berlin"), ("brussels", "Europe/Brussels"),
    ("paris", "Europe/Paris"), ("madrid", "Europe/Madrid"), ("sydney", "Australia/Sydney"),
    ("melbourne", "Australia/Melbourne"), ("tokyo", "Asia/Tokyo"), ("osaka", "Asia/Tokyo"),
    ("beijing", "Asia/Shanghai"), ("hong kong", "Asia/Hong_Kong"), ("karachi", "Asia/Karachi"),
    ("islamabad", "Asia/Karachi"), ("kathmandu", "Asia/Kathmandu"), ("dhaka", "Asia/Dhaka"),
    ("sri jayawardenepura", "Asia/Colombo"), ("jerusalem", "Asia/Jerusalem"),
    ("riyadh", "Asia/Riyadh"), ("coordinated universal time", "UTC"),
)

_IANA = (r"(?:Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|Pacific|Etc|US)"
         r"/[A-Za-z_\-]+(?:/[A-Za-z_\-]+)?")
#: "+05:30", "-0800", "+5:30", "+5.30", "-8", with or without a UTC/GMT prefix.
_OFFSET = re.compile(r"^(?:UTC|GMT)?\s*([+\-\u2212])\s*(\d{1,2})(?:[:.]?([0-5]\d))?$", re.I)


# ── Reading one label ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class ZoneReading:
    """What a source's zone label resolves to, and why when it does not."""

    written: str = ""
    zone: tzinfo | None = None
    label: str = ""
    problem: str = MISSING
    detail: str = ""
    via: str = ""   # iana | name | abbreviation | offset | display

    @property
    def resolved(self) -> bool:
        return self.zone is not None and not self.problem

    @property
    def is_ist(self) -> bool:
        return self.resolved and _canonical(self) == OPERATIONS_TIMEZONE

    @property
    def assumed(self) -> bool:
        """IST because the source wrote no zone (`with_ist_default`)."""
        return self.via == "default"


def _missing(written: str = "") -> ZoneReading:
    return ZoneReading(written=written, problem=MISSING, detail="no time zone is written")


#: The detail a defaulted reading carries.
IST_DEFAULT_DETAIL = "no time zone is written, so it is taken as India time (IST)"


def with_ist_default(reading: ZoneReading) -> ZoneReading:
    """`reading`, or IST when the source writes no zone at all.

    Only `MISSING` defaults. `AMBIGUOUS` (CST, BST...), `UNKNOWN`, `CONFLICT`
    and `NOT_FOUND` are returned unchanged: something was written there, and
    what it means is for a person to settle.
    """
    if reading.problem != MISSING:
        return reading
    return ZoneReading(written=reading.written, zone=_IST, label=OPERATIONS_TIMEZONE, problem="",
                       detail=IST_DEFAULT_DETAIL, via="default")


def _offset_zone(sign: str, hours: int, minutes: int) -> tzinfo | None:
    if hours > 14 or (hours == 14 and minutes):
        return None
    delta = timedelta(hours=hours, minutes=minutes)
    if sign in "-\u2212":
        delta = -delta
    total = int(delta.total_seconds())
    name = "UTC%s%02d:%02d" % ("-" if total < 0 else "+", abs(total) // 3600, (abs(total) % 3600) // 60)
    return fixed_timezone(delta, name)


def _zoneinfo(name: str) -> tzinfo | None:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _resolved(written: str, zone: tzinfo, via: str) -> ZoneReading:
    return ZoneReading(written=written, zone=zone, label=label(zone), problem="", via=via)


def _read_token(token: str) -> ZoneReading:
    """One label, matched whole. Nothing is searched for inside it."""
    text = " ".join(str(token or "").split()).strip(" ()[],.;:")
    if not text:
        return _missing()
    offset = _OFFSET.match(text)
    if offset:
        zone = _offset_zone(offset.group(1), int(offset.group(2)), int(offset.group(3) or 0))
        if zone is None:
            return ZoneReading(written=text, problem=UNKNOWN, detail=f"{text} is not a real UTC offset")
        return _resolved(text, zone, "offset")
    upper = text.upper()
    if upper in _AMBIGUOUS_ABBREVIATIONS:
        return ZoneReading(written=text, problem=AMBIGUOUS, detail=_AMBIGUOUS_ABBREVIATIONS[upper],
                           via="abbreviation")
    if upper in _ABBREVIATIONS:
        return _resolved(text, ZoneInfo(_ABBREVIATIONS[upper]), "abbreviation")
    if upper == "ASIA/CALCUTTA":
        return _resolved(text, _IST, "iana")
    named = _NAMES.get(text.lower())
    if named:
        return _resolved(text, ZoneInfo(named), "name")
    if "/" in text and re.fullmatch(_IANA, text):
        zone = _zoneinfo(text)
        if zone is not None:
            return _resolved(text, zone, "iana")
    return ZoneReading(written=text, problem=UNKNOWN, detail=f"\u201c{text}\u201d is not a time zone we recognise")


def _display_name(text: str) -> ZoneReading | None:
    """An Outlook display name: "(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi"."""
    match = re.match(r"^\(\s*(?:UTC|GMT)\s*(?:([+\-\u2212])\s*(\d{1,2})(?::?([0-5]\d))?)?\s*\)\s*(.*)$", text, re.I)
    if not match:
        return None
    rest = match.group(4).lower()
    for city, name in _DISPLAY_CITIES:
        if city in rest:
            return _resolved(text, ZoneInfo(name), "display")
    if not match.group(1):
        return _resolved(text, ZoneInfo("UTC"), "display")
    zone = _offset_zone(match.group(1), int(match.group(2)), int(match.group(3) or 0))
    if zone is not None and zone.utcoffset(None) == timedelta(hours=5, minutes=30):
        return _resolved(text, _IST, "display")   # India keeps no daylight saving
    if zone is not None and not rest.strip():
        return _resolved(text, zone, "display")
    # An offset with places we do not know: their daylight saving is unknown,
    # so the offset alone may be an hour out for half the year.
    return ZoneReading(written=text, problem=UNKNOWN,
                       detail=f"\u201c{text}\u201d names places whose daylight saving is not known here")


def read_zone(raw: Any, *, context: str = "") -> ZoneReading:
    """The zone one label names, or why it names none.

    `raw` is a field value: a model's ``timezone_written``, a calendar
    ``TZID``, a zone the mail agent stored. `context` is the rest of the
    source, consulted only to tell India's IST from Israel's or Ireland's.
    """
    text = " ".join(str(raw or "").split())
    if not text:
        return _missing()
    if text.lower().strip(" .()[]") in _NO_ZONE_WRITTEN:
        return _missing(text)
    whole = _read_token(text)
    if whole.resolved or whole.problem == AMBIGUOUS:
        return _ist_context(whole, text, context)
    display = _display_name(text)
    if display is not None:
        # Outlook's own format: the places in it carry daylight saving, which
        # the offset written beside them does not.
        return display
    readings = [_read_token(match.group(0)) for match in _tokens(text, field=True)]
    if not readings:
        return whole
    return _ist_context(_combine(readings, written=text), text, context)


def _ist_context(reading: ZoneReading, written: str, context: str) -> ZoneReading:
    """IST written where Israel or Ireland is also named is not settled."""
    if not reading.resolved or not re.search(r"\bIST\b", written, re.I):
        return reading
    if reading.via == "offset" or not _IST_ALTERNATIVES.search(f"{written} {context}"):
        return reading
    if re.search(r"(?:UTC|GMT)\s*\+\s*0?5[:.]?30", written, re.I):
        return reading   # the writer disambiguated it themselves
    return ZoneReading(written=written, problem=AMBIGUOUS, detail=_IST_AMBIGUITY, via="abbreviation")


def _combine(readings: list[ZoneReading], *, written: str) -> ZoneReading:
    """Several labels written together -- "(UTC) Coordinated Universal Time".

    A place outranks an offset written beside it (the place knows daylight
    saving); an offset settles an ambiguous abbreviation it is written beside
    ("CST (UTC-6)"). Two labels that disagree are a conflict, not a choice.
    """
    resolved = [r for r in readings if r.resolved]
    places = [r for r in resolved if r.via != "offset"]
    tier = places or resolved
    if tier:
        distinct = {_canonical(r) for r in tier}
        if len(distinct) == 1:
            first = tier[0]
            return ZoneReading(written=written, zone=first.zone, label=first.label, problem="", via=first.via)
        return ZoneReading(written=written, problem=CONFLICT,
                           detail="it is written as " + " and ".join(sorted(r.written for r in tier)))
    ambiguous = [r for r in readings if r.problem == AMBIGUOUS]
    if ambiguous:
        return ZoneReading(written=written, problem=AMBIGUOUS, detail=ambiguous[0].detail, via="abbreviation")
    return ZoneReading(written=written, problem=UNKNOWN,
                       detail=f"\u201c{written}\u201d is not a time zone we recognise")


def _canonical(reading: ZoneReading) -> str:
    """One name per zone, so equal zones compare equal however they were written."""
    zone = reading.zone
    key = getattr(zone, "key", None)
    if key in {"Asia/Kolkata", "Asia/Calcutta"}:
        return OPERATIONS_TIMEZONE
    if key in {"UTC", "Etc/UTC", "Etc/GMT", "GMT", "UCT", "Zulu", "Etc/Zulu", "Etc/UCT"}:
        return "UTC"
    if key:
        return str(key)
    offset = zone.utcoffset(None) if zone is not None else None
    if offset == timedelta(hours=5, minutes=30):
        return OPERATIONS_TIMEZONE
    if offset == timedelta(0):
        return "UTC"
    return reading.label


def resolve(raw: Any):
    """The zone the sender meant as a tzinfo, or None when it cannot be known."""
    reading = read_zone(raw)
    return reading.zone if reading.resolved else None


def label(zone: Any) -> str:
    """Name a resolved zone for storage and audit."""
    key = getattr(zone, "key", None)
    if key:
        return str(key)
    name = zone.tzname(None) if zone is not None else ""
    return str(name or "")


def operations_zone() -> ZoneInfo:
    return _IST


def same_zone(first: Any, second: Any, *, on: Any = None) -> bool:
    """Do two labels name the same zone (at `on`, when given)? "IST" and
    "UTC+05:30" do; "UTC" and "Europe/London" do in winter only."""
    a = first if isinstance(first, ZoneReading) else read_zone(first)
    b = second if isinstance(second, ZoneReading) else read_zone(second)
    if not (a.resolved and b.resolved):
        return False
    day = _as_date(on)
    return _equivalence_key(a, day) == _equivalence_key(b, day)


def is_ist(raw: Any) -> bool:
    """Is this label India time already (Asia/Kolkata, Asia/Calcutta, IST, +05:30)?"""
    return read_zone(raw).is_ist


def short_label(raw: Any) -> str:
    """A label for people: IST, UTC, EST... or the zone's own name."""
    reading = raw if isinstance(raw, ZoneReading) else read_zone(raw)
    if not reading.resolved:
        return ""
    if reading.is_ist:
        return "IST"
    if _canonical(reading) == "UTC":
        return "UTC"
    written = reading.written.strip(" ()")
    if written.upper() in _ABBREVIATIONS:
        return written.upper()
    return reading.label


# ── Finding the label in free text ──────────────────────────────────────────

def _alternation(words: Iterable[str]) -> str:
    return "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))


_NAME_TOKEN = r"(?i:\b(?:" + _alternation(_NAMES) + r")\b)"
_ABBR_TOKEN = r"\b(?:" + _alternation(
    (set(_ABBREVIATIONS) | set(_AMBIGUOUS_ABBREVIATIONS)) - _FIELD_ONLY_ABBREVIATIONS
) + r")\b"
_FIELD_ABBR_TOKEN = r"(?i:\b(?:" + _alternation(set(_ABBREVIATIONS) | set(_AMBIGUOUS_ABBREVIATIONS)) + r")\b)"
_PREFIXED_OFFSET_TOKEN = r"(?i:\b(?:UTC|GMT)\s*[+\-\u2212]\s*\d{1,2}(?:[:.]?[0-5]\d)?(?!\d))"
_BARE_OFFSET_TOKEN = r"(?<![\w+\-])[+\-\u2212](?:0\d|1[0-4]):?[0-5]\d\b"
_IANA_TOKEN = r"\b" + _IANA + r"\b|\bAsia/Calcutta\b"

#: Every label, in the order alternatives must be tried at one position:
#: "GMT+05:30" before "GMT", "GMT Standard Time" before "GMT".
_TEXT_TOKEN = re.compile("|".join((
    _IANA_TOKEN, _PREFIXED_OFFSET_TOKEN, _NAME_TOKEN, _ABBR_TOKEN, _BARE_OFFSET_TOKEN,
)))
_FIELD_TOKEN = re.compile("|".join((
    _IANA_TOKEN, _PREFIXED_OFFSET_TOKEN, _NAME_TOKEN, _FIELD_ABBR_TOKEN, _BARE_OFFSET_TOKEN,
)))


def _tokens(text: str, *, field: bool = False):
    return list((_FIELD_TOKEN if field else _TEXT_TOKEN).finditer(text))


#: A clock as recruiters write it: 7am, 7:30 AM, 07:30, 19:00, 12:00:00, 7.30 pm.
_CLOCK = re.compile(
    r"(?<![\d:/.])(?:"
    r"(?P<h1>[01]?\d|2[0-3]):(?P<m1>[0-5]\d)(?::[0-5]\d)?(?:\s*(?P<ap1>[ap]\.?\s?m\b\.?))?"
    r"|(?P<h2>1[0-2]|0?[1-9])\.(?P<m2>[0-5]\d)\s*(?P<ap2>[ap]\.?\s?m\b\.?)"
    r"|(?P<h3>1[0-2]|0?[1-9])\s*(?P<ap3>[ap]\.?\s?m\b\.?)"
    r")(?![\d])",
    re.I,
)
#: The "05:30" of "GMT+05:30" is an offset, not a clock.
_OFFSET_BEFORE = re.compile(r"(?:(?:UTC|GMT)\s*[+\-−]\s*|[+−])$", re.I)
_RANGE_GAP = re.compile(r"^[\s(]*(?:[-\u2013\u2014~]+|to|until|till|through|thru)[\s!.,:)]*$", re.I)
_ZONE_GAP = re.compile(r"^[\s\-\u2013\u2014,.;:()\[\]]{0,6}(?:(?:hrs?|hours)\b\.?[\s,.;:()\[\]]{0,4})?$", re.I)
_CHAIN_GAP = re.compile(r"^[\s()\[\],\-\u2013]{0,4}$")
_DECLARED = re.compile(
    r"(?i:\b(?:time\s*-?\s*zone|timezone|tz)\s*[:\-\u2013]?\s*"
    r"|\ball\s+(?:the\s+)?(?:times?|timings?)\s+(?:are\s+|is\s+)?(?:in\s+)?"
    r"|\btimings?\s+(?:are\s+)?in\s+"
    r"|\btime\s*\(\s*)"
)


def _minutes(hour: str | None, minute: str | None, meridiem: str | None) -> int | None:
    if hour is None:
        return None
    h, m = int(hour), int(minute or 0)
    marker = (meridiem or "").replace(".", "").replace(" ", "").lower()
    if marker:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if marker.startswith("p") else 0)
    return h * 60 + m


def _clock_minutes(match: re.Match[str]) -> int | None:
    for n in ("1", "2", "3"):
        if match.group(f"h{n}") is not None:
            return _minutes(match.group(f"h{n}"), match.groupdict().get(f"m{n}"), match.group(f"ap{n}"))
    return None


@dataclass
class WrittenTime:
    """A clock (or range) in the text, and the zone written beside it."""

    start: int
    end: int | None
    span: tuple[int, int]
    zone: ZoneReading = field(default_factory=_missing)


def _zone_phrase(text: str, position: int, context: str, *, after: bool = True):
    """The zone label(s) written from `position` on, read together, with their span."""
    tokens = list(_TEXT_TOKEN.finditer(text, position, min(len(text), position + 200)))
    if not tokens:
        return None
    first = tokens[0]
    gap = text[position:first.start()]
    if not _ZONE_GAP.match(gap):
        return None
    chain = [first]
    for token in tokens[1:]:
        if not _CHAIN_GAP.match(text[chain[-1].end():token.start()]):
            break
        chain.append(token)
    # A bare "+0000" only counts straight after a clock or another label.
    if all(re.fullmatch(_BARE_OFFSET_TOKEN, m.group(0)) for m in chain) and gap.strip(" ("):
        return None
    written = text[first.start():chain[-1].end()]
    reading = _combine([_read_token(m.group(0)) for m in chain], written=written.strip(" ()"))
    reading = _ist_context(reading, written, context)
    return reading, (first.start(), chain[-1].end())


def written_times(text: str) -> tuple[list[WrittenTime], list[ZoneReading]]:
    """Every clock or clock range in `text` with its zone, and zones declared once
    for the whole text ("Time zone: UTC", "All times are IST")."""
    source = str(text or "")
    clocks = [
        m for m in _CLOCK.finditer(source)
        if _clock_minutes(m) is not None and not _OFFSET_BEFORE.search(source[max(0, m.start() - 8):m.start()])
    ]
    times: list[WrittenTime] = []
    index = 0
    while index < len(clocks):
        first = clocks[index]
        last = first
        if index + 1 < len(clocks) and _RANGE_GAP.match(source[first.end():clocks[index + 1].start()]):
            last = clocks[index + 1]
            index += 1
        index += 1
        entry = WrittenTime(
            start=_clock_minutes(first),
            end=_clock_minutes(last) if last is not first else None,
            span=(first.start(), last.end()),
        )
        phrase = _zone_phrase(source, last.end(), source)
        if phrase is not None:
            entry.zone = phrase[0]
            entry.span = (first.start(), phrase[1][1])
        times.append(entry)
    declared: list[ZoneReading] = []
    for match in _DECLARED.finditer(source):
        phrase = _zone_phrase(source, match.end(), source)
        if phrase is not None:
            declared.append(phrase[0])
    return times, declared


def _settle(readings: list[ZoneReading], *, on: date_type | None, written: str) -> ZoneReading:
    """One zone from several readings of the same thing, or why not."""
    if not readings:
        return _missing(written)
    resolved = [r for r in readings if r.resolved]
    unsettled = [r for r in readings if not r.resolved]
    if unsettled and not resolved:
        first = unsettled[0]
        return ZoneReading(written=first.written, problem=first.problem, detail=first.detail, via=first.via)
    if unsettled:
        return ZoneReading(written=written, problem=CONFLICT,
                           detail=unsettled[0].detail or "the time zone is written more than one way")
    if len({_equivalence_key(r, on) for r in resolved}) > 1:
        names = sorted({r.written or r.label for r in resolved})
        return ZoneReading(written=", ".join(names), problem=CONFLICT,
                           detail="the time is written in more than one zone (" + ", ".join(names) + ")")
    return resolved[0]


def _equivalence_key(reading: ZoneReading, on: date_type | None) -> str:
    if on is None or reading.zone is None:
        return _canonical(reading)
    noon = datetime(on.year, on.month, on.day, 12, 0)
    return str(reading.zone.utcoffset(noon.replace(tzinfo=reading.zone)))


def find_zone(text: Any, *, at: Any = None, on: Any = None) -> ZoneReading:
    """The zone `text` writes for a time.

    With `at` (a clock: "07:00", "7:00 AM", or minutes after midnight) it is
    the zone written beside that clock, or beside the range it starts or ends;
    if that clock is written with no zone, a zone the text declares once for
    everything ("Time zone: UTC") counts. When the clock is not in the text at
    all, the result's problem is `NOT_FOUND`.

    Without `at`, it is the one zone the text writes for its times; two
    different zones are a `CONFLICT`.
    """
    source = str(text or "")
    day = _as_date(on)
    times, declared = written_times(source)
    if at is not None:
        minutes = at if isinstance(at, int) else parse_clock_minutes(at)
        if minutes is None:
            return ZoneReading(problem=NOT_FOUND, detail="no time was given to look for")
        matching = [t for t in times if minutes in (t.start, t.end)]
        if not matching:
            return ZoneReading(problem=NOT_FOUND, detail="that time is not written in the source")
        zoned = [t.zone for t in matching if t.zone.problem != MISSING]
        if zoned:
            return _settle(zoned, on=day, written="")
        return _settle(declared, on=day, written="")
    return _settle([t.zone for t in times if t.zone.problem != MISSING] + declared, on=day, written="")


def quote(text: Any, *, at: Any) -> str:
    """The words a time was read from -- "7am - 7:30am (UTC)" -- for evidence."""
    source = str(text or "")
    minutes = at if isinstance(at, int) else parse_clock_minutes(at)
    if minutes is None:
        return ""
    times, _declared = written_times(source)
    for entry in times:
        if minutes in (entry.start, entry.end):
            end = entry.span[1]
            # "(UTC)": the label's span stops at the label, the bracket after it.
            if source[end:end + 1] == ")" and source[entry.span[0]:end].count("(") > source[entry.span[0]:end].count(")"):
                end += 1
            return " ".join(source[entry.span[0]:end].split())
    return ""


def sender_default_zone(sender_domain: Any) -> ZoneReading:
    """The zone an operator has said a sender's bare times are in, or MISSING.

    `AI_INTERVIEW_DEFAULT_TIMEZONE` with `AI_INTERVIEW_DEFAULT_TIMEZONE_DOMAINS`
    is a standing statement ("tcs.com writes India time"), which is what lets a
    bare time from that sender count as known rather than guessed. Nothing else
    makes a bare time known.
    """
    import os

    domain = str(sender_domain or "").strip().lower().rsplit("@", 1)[-1]
    default = str(os.getenv("AI_INTERVIEW_DEFAULT_TIMEZONE") or "").strip()
    domains = {item.strip().lower() for item in str(os.getenv("AI_INTERVIEW_DEFAULT_TIMEZONE_DOMAINS") or "").split(",")
               if item.strip()}
    if not (domain and default and any(domain == item or domain.endswith("." + item) for item in domains)):
        return _missing()
    reading = read_zone(default)
    if not reading.resolved:
        return _missing()
    return ZoneReading(written=f"{default} (sender policy)", zone=reading.zone, label=reading.label,
                       problem="", via="policy")


def zone_mentioned(text: Any) -> ZoneReading:
    """The one zone a short text names anywhere -- for a screenshot's OCR text.

    `find_zone` wants the label beside a clock. A calendar card read by OCR
    often loses that layout ("Interview (IST)" on one line, the time on the
    next), so for such a short text a zone named anywhere counts, as long as
    it is the only zone named.
    """
    source = str(text or "")
    beside = find_zone(source)
    if beside.problem != MISSING:
        return beside
    readings = []
    for match in _TEXT_TOKEN.finditer(source):
        reading = _ist_context(_read_token(match.group(0)), match.group(0), source)
        readings.append(reading)
    return _settle(readings, on=None, written="")


# ── Converting ──────────────────────────────────────────────────────────────

def parse_clock_minutes(value: Any) -> int | None:
    """Minutes after midnight for "07:00", "7:00 AM", "07:00 PM", "7am", "19:00:00"."""
    text = " ".join(str(value or "").split())
    if not text:
        return None
    match = _CLOCK.fullmatch(text)
    if not match:
        bare = re.fullmatch(r"([01]?\d|2[0-3])", text)
        return int(bare.group(1)) * 60 if bare else None
    return _clock_minutes(match)


def _as_date(value: Any) -> date_type | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date_type):
        return value
    try:
        return date_type.fromisoformat(str(value or "").strip()[:10])
    except ValueError:
        return None


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def clock_12h(value: Any) -> str:
    """ "13:00" -> "01:00 PM"; "" when it is not a clock."""
    minutes = value if isinstance(value, int) else parse_clock_minutes(value)
    if minutes is None:
        return ""
    hour, minute = divmod(minutes, 60)
    return f"{(hour % 12) or 12:02d}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def _friendly_clock(hhmm: str) -> str:
    text = clock_12h(hhmm)
    return text.lstrip("0") if text else ""


def _friendly_day(value: str) -> str:
    day = _as_date(value)
    return f"{day.day} {day.strftime('%b %Y')}" if day else str(value or "")


@dataclass(frozen=True)
class IstConversion:
    """A source schedule, its zone, and the same schedule in IST."""

    status: str
    zone: ZoneReading
    source_date: str = ""
    source_start: str = ""
    source_end: str = ""
    ist_date: str = ""
    ist_start: str = ""
    ist_end: str = ""
    ist_end_date: str = ""
    day_shift: int = 0

    @property
    def ok(self) -> bool:
        return self.status in {CONVERTED, ALREADY_IST}

    @property
    def problem(self) -> str:
        return "" if self.ok else (self.zone.problem or UNKNOWN)

    def source_text_label(self) -> str:
        """ "8 Dec 2026, 7:00 AM - 7:30 AM UTC", as the source gives it."""
        when = _friendly_day(self.source_date)
        clock = _friendly_clock(self.source_start)
        if self.source_end:
            clock = f"{clock} \u2013 {_friendly_clock(self.source_end)}"
        # A defaulted zone was not written, so the source's own words carry none.
        zone = "" if self.zone.assumed else (short_label(self.zone) or self.zone.written)
        return " ".join(part for part in (f"{when}, {clock}" if clock else when, zone) if part)

    def ist_text_label(self) -> str:
        if not self.ok:
            return ""
        clock = _friendly_clock(self.ist_start)
        if self.ist_end:
            clock = f"{clock} \u2013 {_friendly_clock(self.ist_end)}"
        return f"{_friendly_day(self.ist_date)}, {clock} IST"

    def explanation(self) -> str:
        """One sentence for a person: what the source says, and what it is in IST."""
        if self.status == CONVERTED:
            return f"The invite gives {self.source_text_label()}, which is {self.ist_text_label()}."
        if self.status == ALREADY_IST and self.zone.assumed:
            return f"The invite gives {self.source_text_label()} with no time zone, so it is taken as IST."
        if self.status == ALREADY_IST:
            return f"The invite gives {self.source_text_label()}."
        said = self.source_text_label()
        problem = self.zone.problem
        if problem == MISSING:
            return (f"The invite shows {said} but doesn't say which time zone that is, "
                    "so it was not converted to IST. Check the invite and enter the IST time.")
        if problem == AMBIGUOUS:
            return (f"The invite shows {said}. {self.zone.detail[:1].upper()}{self.zone.detail[1:]}, "
                    "so the IST time can't be worked out. Check the invite and enter the IST time.")
        if problem == CONFLICT:
            return (f"The invite shows {said}, but {self.zone.detail}. "
                    "Check the invite and enter the IST time.")
        return (f"The invite shows {said}, but {self.zone.detail or 'its time zone is not recognised'}. "
                "Check the invite and enter the IST time.")

    def evidence(self, *, source_text: str = "", origin: str = "") -> dict[str, Any]:
        """What is stored beside a booking: the original, the zone, the IST values."""
        return {
            "version": EVIDENCE_VERSION,
            "status": self.status,
            "origin": origin,
            "source_text": " ".join(str(source_text or "").split())[:300],
            "source_timezone": self.zone.label if self.zone.resolved else "",
            "source_timezone_written": "" if self.zone.assumed else self.zone.written,
            "zone_assumed": self.zone.assumed,
            "source_date": self.source_date,
            "source_start": self.source_start,
            "source_end": self.source_end,
            "ist_date": self.ist_date,
            "ist_start": self.ist_start,
            "ist_end": self.ist_end,
            "ist_end_date": self.ist_end_date,
            "day_shift": self.day_shift,
            "problem": self.problem,
            "detail": "" if self.ok else self.zone.detail,
        }


def convert_to_ist(
    day: Any,
    start: Any,
    end: Any = None,
    *,
    zone: Any,
    duration_minutes: int | None = None,
    context: str = "",
) -> IstConversion:
    """The schedule `day` `start`-`end`, written in `zone`, expressed in IST.

    `zone` is a `ZoneReading` or a raw label. A start and end are clocks
    ("07:00", "7:00 AM"); an end at or before the start is the next day. The
    IST date is the date the converted start falls on, so a 7:00 PM UTC
    interview on the 8th is booked at 12:30 AM on the 9th. A source that
    writes no zone is IST (`with_ist_default`). When a written zone is not
    settled -- ambiguous, unknown, contradicted -- the IST fields stay empty
    and the status is `NEEDS_REVIEW`: nothing written is guessed at.
    """
    reading = with_ist_default(zone if isinstance(zone, ZoneReading) else read_zone(zone, context=context))
    source_day = _as_date(day)
    start_minutes = parse_clock_minutes(start)
    end_minutes = parse_clock_minutes(end) if end not in (None, "") else None
    base = dict(
        zone=reading,
        source_date=source_day.isoformat() if source_day else str(day or ""),
        source_start=_hhmm(start_minutes) if start_minutes is not None else str(start or ""),
        source_end=_hhmm(end_minutes) if end_minutes is not None else "",
    )
    if not reading.resolved or source_day is None or start_minutes is None:
        if reading.resolved:
            reading = ZoneReading(written=reading.written, problem=UNKNOWN,
                                  detail="the date or time could not be read")
            base["zone"] = reading
        return IstConversion(status=NEEDS_REVIEW, **base)
    # A wall-clock reading in the source's own zone: the zone's rules, at that
    # date, decide the offset (EST in July is -04:00).
    source_start = datetime(source_day.year, source_day.month, source_day.day,
                            start_minutes // 60, start_minutes % 60, tzinfo=reading.zone)
    ist_start = source_start.astimezone(_IST)
    ist_end = None
    if end_minutes is not None:
        end_day = source_day + timedelta(days=1 if end_minutes <= start_minutes else 0)
        source_end = datetime(end_day.year, end_day.month, end_day.day,
                              end_minutes // 60, end_minutes % 60, tzinfo=reading.zone)
        ist_end = source_end.astimezone(_IST)
    elif duration_minutes:
        ist_end = (source_start + timedelta(minutes=int(duration_minutes))).astimezone(_IST)
    status = ALREADY_IST if reading.is_ist else CONVERTED
    return IstConversion(
        status=status,
        ist_date=ist_start.date().isoformat(),
        ist_start=ist_start.strftime("%H:%M"),
        ist_end=ist_end.strftime("%H:%M") if ist_end else "",
        ist_end_date=ist_end.date().isoformat() if ist_end else "",
        day_shift=(ist_start.date() - source_day).days,
        **base,
    )


def reconcile(model_zone: Any, source_text: Any, *, day: Any, time: Any) -> ZoneReading:
    """The zone for an interview time a model read out of `source_text`.

    The model is asked to report the zone the sender wrote, but a model fills
    a field it was asked for. The words beside the time are the evidence:

    * a zone written beside that clock wins -- it is literally what the sender
      wrote for that time -- and a model zone that disagrees is replaced;
    * a clock written with no zone is a bare time: unsettled (`MISSING`) unless
      the text declares one zone for everything;
    * when the clock is not found as written, the one zone the text writes for
      its times must agree with the model's, or it is a `CONFLICT`;
    * an ambiguous or conflicting label is never resolved by the model's word.
    """
    model = read_zone(model_zone, context=str(source_text or ""))
    text = str(source_text or "")
    on = _as_date(day)
    beside = find_zone(text, at=time, on=on)
    if beside.problem != NOT_FOUND:
        return beside
    written = find_zone(text, on=on)
    if written.problem == MISSING:
        if model.resolved:
            # The clock is not in the text as written -- it came from an image,
            # or a spelling the reader does not know -- and the text writes no
            # zone at all, so there is nothing to check the reading against.
            return ZoneReading(written=model.written, zone=model.zone, label=model.label, problem="",
                               via="model", detail="the time is not written in the text; the reading's zone was kept")
        return _missing(model.written)
    if not written.resolved:
        return written
    if model.resolved and _equivalence_key(model, on) != _equivalence_key(written, on):
        return ZoneReading(written=f"{written.written} / {model.written}", problem=CONFLICT,
                           detail=(f"the source writes {written.written or written.label} "
                                   f"but the reading says {model.written or model.label}"))
    return written

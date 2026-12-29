"""The company an Interview Related alert is with, when the alert itself names none.

Some alerts were stored without a company (the model left it empty), so the
page showed "Company not identified". This module names the company only from
evidence the alert already has, in this order, and otherwise leaves it empty:

1. booking  -- the booking the alert made records the company
               (`interview_company`, as Daily Ops shows it);
2. thread   -- another alert in the same Gmail thread names exactly one company;
3. sender   -- the sender's own domain: every named alert from that domain
               names one employer, and that employer's name is the domain's
               (hcltech.com -> HCLTech). Shared mail, ATS and interview-platform
               domains never count;
4. forwarded sender -- a forwarded mail's original sender ("From: ...
               <hr@hcltech.com>" in the body) is an employer's own domain, as in 3;
5. job board relay -- a Naukri recruiter relay address carries the
               recruiter's own domain (base64 in the local part); the sender's
               display name is that domain's company, or the domain is as in 3;
6. subject / email body -- the mail states the company ("Interview with
               Brillio", "HCLTech | Interview Schedule", "on behalf of ...",
               "... job at Accellor"), and that name is corroborated: it is the
               company of a domain the mail itself carries (sender, forwarded
               sender, relay, or a link or address in the body), an employer
               the data already knows, or the subject and the body both state it;
7. sender name -- the sender's display name is, whole, an employer the data
               already knows ("Fractal" via myworkday.com).

Every candidate name passes `clean_company_name`, which rejects placeholders,
meeting titles and the candidate's own name. Nothing is guessed from a
platform's or an agency's domain. Nothing here writes: the screen shows the
result, and `scripts/backfill_alert_companies.py` stores it, with its source,
through this same resolver.
"""
from __future__ import annotations

import base64
import binascii
import html
import re
from collections import Counter, defaultdict
from typing import Any, Iterable

from features.ollama_invite_extract import _MEETING_TITLE, _TITLE_SEPARATOR, clean_company_name

# Background-verification vendors run checks for many employers: a BGV
# invitation from digiverifier.com is not an offer from "Digiverifier"
# (16 Nov 2026). Neither their domain nor their name ever names the employer.
BGV_VENDOR_DOMAINS = frozenset({
    "digiverifier.com", "securitas-india.com", "authbridge.com", "firstadvantage.com", "hireright.com",
    "sterlingcheck.com", "ongrid.in", "idfy.com", "springverify.com", "checkr.com", "verifyme.in",
})
# Mail, applicant-tracking, scheduling and interview-platform domains: they
# carry mail for many employers, so their domain names nobody.
PLATFORM_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "yahoo.co.in",
    "icloud.com", "rediffmail.com", "myworkday.com", "successfactors.com", "adobesign.com", "docusign.net",
    "hirepro.in", "candidates.workablemail.com", "ashbyhq.com", "kekamail.com", "naukri.com",
    "messages.naukri.com", "linkedin.com", "indeed.com", "greenhouse.io", "lever.co", "icims.com",
    "smartrecruiters.com", "glider.ai", "veriklick.com", "flocareer.com", "barraiser.com", "busybots.in",
    "calendly.com", "zoom.us", "google.com", "microsoft.com", "teams.microsoft.com", "hackerrank.com",
    "hackerearth.com", "mettl.com", "imocha.io", "interviewvector.com", "intervue.io", "zohorecruit.com",
    "zohorecruit.in", "freshteam.com", "keka.com", "darwinbox.in", "darwinbox.com", "superset.com",
    "workablemail.com", "karat.io", "risebird.io", "zohocalendar.com", "ceipalmail.com", "ripplehire.com",
    "zeko.ai",
}) | BGV_VENDOR_DOMAINS
# A domain as it appears in a mail: "hr@hcltech.com", "https://www.accellor.com/careers".
_DOMAIN = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*\.[a-z]{2,}"
_BODY_DOMAINS = re.compile(r"(?:@|https?://(?:www\.)?|\bwww\.)(" + _DOMAIN + r")", re.I)
# The original sender of a forwarded mail: "From: Diksha Kumari < diksha-kumari@hcltech.com >".
_FORWARDED_FROM = re.compile(
    r"(?:-{3,}\s*Forwarded message\s*-{3,}|-{3,}\s*Original Message\s*-{3,}|^\s*From:)[\s\S]{0,200}?"
    r"From:[^\n<]{0,80}<\s*[^\s<>@]+@(" + _DOMAIN + r")\s*>", re.I | re.M)
_RELAY_DOMAINS = ("naukri.com",)
_TLD_LABELS = {"com", "co", "in", "net", "org", "io", "ai", "au", "uk", "us", "biz", "info", "tech", "jobs", "mail", "email"}

_PREFIX = r"(?:(?:re|fw|fwd|updated|re-?scheduled|rescheduled|canceled|cancelled|invitation|reminder|accepted|new event)\s*:\s*)*"
# Phrasings that name the employer and nobody else: a person is never "the job
# at X" or "greetings from X". A name that one of these subject phrasings and
# one of these body phrasings both state is the employer, even when nothing
# else knows it ("... job at Accellor" + "Greetings from Accellor!").
_SUBJECT_EMPLOYER = (
    # ATS templates: "Interview for <role> job at Accellor", "Interview Scheduled for <role> at EY"
    re.compile(r"\b(?i:job|role|position|opening)\s+(?i:at)\s+(?P<c>[A-Z][\w&.'’ ]{1,40}?)\s*$"),
    re.compile(r"\b(?i:interview\s+scheduled\s+for)\b.+\s(?i:at)\s+(?P<c>[A-Z][\w&.'’ ]{1,40}?)\s*$"),
)
_BODY_EMPLOYER = (
    # "Your interview for the post of <role> at Infocepts is cancelled"
    re.compile(r"\bat\s+(?P<c>[A-Z][\w&.'’ ]{1,40}?)\s+is\s+(?:cancell?ed|scheduled|confirmed|rescheduled)\b"),
    re.compile(r"\b(?i:greetings)\s+from\s+(?P<c>[A-Z][\w&.'’ ]{1,40}?)(?=\s*[!,.;\n])"),
    # FloCareer: "the opportunity '<role>' for 'EY' is making progress"
    re.compile(r"\bopportunity\s+'[^'\n]{1,120}'\s+for\s+'(?P<c>[A-Z][^'\n]{0,40})'"),
)
_SUBJECT_PATTERNS = (
    # "Interview Scheduled with Hexaware Technologies", "Interview with Brillio for ..."
    re.compile(r"\b(?i:interview|discussion|meeting|call|opportunity|scheduled)\s+(?i:with)\s+(?P<c>[A-Z][\w&.,'’ ]{1,60}?)(?=\s+(?i:for|on|at)\b|\s*(?:\|\||\||[-–—:(@])|\s*$)"),
    # "HCLTech | Interview Schedule", "Capgemini Group - Interview cancellation", "NTT DATA : Teams Meeting"
    re.compile(r"^" + _PREFIX + r"(?P<c>[A-Za-z][\w&.,'’ ]{1,60}?)\s*(?:\|\||\||\s[-–—]\s|[-–—]|:)\s*(?=.*\b(?:interview|discussion|round|screening|level|l[1-4])\b)", re.I),
    # "... - Fullstack Developer - Accionlabs", "...-Birlasoft"
    re.compile(r"(?:\|\||\||[-–—])\s*(?P<c>[A-Za-z][\w&.'’ ]{1,40}?)\s*$"),
    *_SUBJECT_EMPLOYER,
    # "Mphasis India Interview - ...", "KPMG L1 Interview: ...", "Your Infosys Interview for ..."
    re.compile(r"^(?i:" + _PREFIX + r")(?P<c>[A-Z][\w&.'’]*(?:\s+[A-Z][\w&.'’]*){0,3}?)\s+(?:(?i:india|l[1-4]|r[1-4])\s+)*(?i:interview)\b"),
    re.compile(r"\b(?i:your)\s+(?P<c>[A-Z][\w&.'’ ]{1,40}?)\s+(?i:interview)\b"),
)
# A subject's segments ("Interview || Accenture || 6/11/2026"): one counts only
# when it is, whole, an employer the data already knows.
_SEGMENTS = re.compile(r"\|\||\||\s[-–—]\s|[_:]")
_BODY_PATTERNS = (
    re.compile(r"\bon behalf of\s+(?P<c>[A-Z][\w&.,'’ ]{1,60}?)(?=[,.;\n]|\s+(?:for|we|is|to)\b)"),
    re.compile(r"\b(?:interview|discussion)\s+with\s+[“\"']?(?P<c>[A-Z][\w&.,'’ ]{1,60}?)[”\"']?(?=[,.;\n]|\s+(?:for|on|at|is)\b)"),
    *_BODY_EMPLOYER,
    # Naukri walk-in reminder: "... Interview in Hyderabad on 31st Oct Capgemini Date & time"
    re.compile(r"\bon\s+\d{1,2}(?:st|nd|rd|th)?\s+[A-Z][a-z]{2,8}\s+(?P<c>[A-Z][\w&.'’ ]{1,40}?)\s+Date\s*&\s*time\b"),
    re.compile(r"\b(?:position|role|opening|opportunity)\s+(?:at|with)\s+(?P<c>[A-Z][\w&.,'’ ]{1,60}?)(?=[,.;\n]|\s+(?:for|on|in|is)\b)"),
)


def company_key(value: str | None) -> str:
    """Case, punctuation and trailing legal suffixes ignored, as Mail Alerts groups companies."""
    words = re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).split()
    while words and words[-1] in {"pvt", "private", "ltd", "limited", "llp", "inc", "incorporated", "co", "corp", "corporation", "india"}:
        words.pop()
    return " ".join(words)


def sender_domain(sender: str | None) -> str:
    return str(sender or "").rsplit("@", 1)[-1].strip().lower() if "@" in str(sender or "") else ""


def relay_domain(sender: str | None) -> str:
    """The recruiter's own domain a job-board relay address carries, or "".

    Naukri relays a recruiter's mail as `<name>.<base64 of their domain>@naukri.com`
    (vijay.c3RyYXRvc3BoZXJlLmNvLmlu@naukri.com -> stratosphere.co.in).
    """
    sender = str(sender or "").strip()
    domain = sender_domain(sender)
    if not any(domain == d or domain.endswith("." + d) for d in _RELAY_DOMAINS):
        return ""
    token = sender.rsplit("@", 1)[0].rsplit(".", 1)[-1]
    # Some relay addresses put one marker character before the base64
    # (vijay.sc3RyYXRv...); a decoding counts only when it is a whole domain.
    for candidate in (token, token[1:]):
        if len(candidate) < 8:
            continue
        try:
            decoded = base64.b64decode(candidate + "=" * (-len(candidate) % 4), validate=True).decode("ascii").strip().lower()
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if re.fullmatch(_DOMAIN, decoded) and not is_platform_domain(decoded):
            return decoded
    return ""


def forwarded_domains(body: str) -> list[str]:
    """The original senders' domains of a forwarded mail, platform domains left out."""
    found: list[str] = []
    for match in _FORWARDED_FROM.finditer(body or ""):
        domain = match.group(1).lower()
        if not is_platform_domain(domain) and domain not in found:
            found.append(domain)
    return found


def body_domains(body: str) -> list[str]:
    """Every non-platform domain the mail's text carries (addresses and links)."""
    found: list[str] = []
    for match in _BODY_DOMAINS.finditer(body or ""):
        domain = match.group(1).lower()
        if not is_platform_domain(domain) and domain not in found:
            found.append(domain)
    return found


def _domain_labels(domain: str) -> list[str]:
    return [label for label in domain.split(".") if label and label not in _TLD_LABELS]


def is_platform_domain(domain: str) -> bool:
    return not domain or any(domain == d or domain.endswith("." + d) for d in PLATFORM_DOMAINS)


def name_matches_domain(name: str, domain: str) -> bool:
    """The company's name is the domain's: "HCLTech"/hcltech.com, "Capgemini Group"/jobs.capgemini.com,
    "NTT DATA"/nttdata.com, "Aspire System"/aspiresys.com. Never for a platform domain."""
    if is_platform_domain(domain):
        return False
    words = company_key(name).split()
    if not words:
        return False
    compact = "".join(words)
    for label in _domain_labels(domain):
        label = re.sub(r"[^a-z0-9]", "", label)
        if len(label) < 3:
            continue
        if len(words[0]) >= 3 and words[0] in label:
            return True
        if len(label) >= 4 and (compact.startswith(label) or label.startswith(compact)):
            return True
    return False


def _clean(value: str, people: tuple[str, ...]) -> str:
    return clean_company_name((value or "").strip(" .,'’-"), people=people)


def names_the_person(company: str, person: str) -> bool:
    """A stored company that is only the candidate's own name: "Asha Sample"
    stored as the company of his own interview mail by an earlier AI reading.

    The rule `clean_company_name` applies to new readings (words of the
    person's name only, or the whole multi-word name), here asked of a stored
    one: a name it refuses for this person and accepts otherwise. A company
    that merely starts like the name survives ("Ravitech" for "Ravi Kumar").
    """
    return bool(person and clean_company_name(company) and not clean_company_name(company, people=(person,)))


# The words a job title ends in: what is left once a company read off its
# opening is taken away must still be a job ("Power Apps Tester").
_JOB_TITLE_WORD = re.compile(
    r"\b(?:developer|engineer|tester|testing|consultant|analyst|administrator|admin|architect|lead|manager"
    r"|specialist|programmer|designer|scientist|dba|associate|executive|trainee|intern|sme|expert)s?\b", re.I)


def names_the_role(company: str, role: str) -> bool:
    """A company that is only the opening of the mail's own job title: "Microsoft" read off
    "Microsoft Power Apps Tester", a role at another company (live, 7 Dec 2026: two interview
    reminders filed under "Microsoft" for a Cloudangles interview on the same booking).

    The title must read as one: no subject separators or meeting words ("Capgemini Group -
    Interview confirmation" is a subject stored as the role, and Capgemini its company), and
    what follows the company must end in a job ("Power Apps Tester"). Such a company is a
    question for the mail's other evidence, never an answer on its own: it is replaced only
    when that evidence proves another company (`recruitment_mail_store.resolved_alert_companies`).
    """
    role = " ".join(str(role or "").split())
    if not company or not role or _TITLE_SEPARATOR.search(role) or _MEETING_TITLE.search(role):
        return False
    name, title = company_key(company), company_key(role)
    if not name or not title.startswith(name + " "):
        return False
    return bool(_JOB_TITLE_WORD.search(title[len(name) + 1:]))


def stated_companies(text: str, patterns: Iterable[re.Pattern], people: tuple[str, ...]) -> list[str]:
    found = []
    for pattern in patterns:
        for match in pattern.finditer(text or ""):
            name = _clean(match.group("c"), people)
            if name and name not in found:
                found.append(name)
    return found


class Evidence:
    """What the data already knows: employers by key, and each sender domain's named companies."""

    def __init__(self, named_rows: Iterable[tuple[str | None, str | None]], booking_companies: Iterable[str] = (),
                 agencies: Iterable[str] = ()):
        # Domains whose own mail places people with clients: such a domain never
        # stands for an employer, nor is its own name one here.
        self.agencies = frozenset(agencies)
        self.known: dict[str, str] = {}
        counts: dict[str, Counter] = defaultdict(Counter)
        names: Counter = Counter()
        self.by_domain: dict[str, dict[str, str]] = defaultdict(dict)
        for sender, company in named_rows:
            company = " ".join(str(company or "").split())
            key = company_key(company)
            if not key:
                continue
            names[(key, company)] += 1
            domain = sender_domain(sender)
            if domain in self.agencies:
                if name_matches_domain(company, domain):
                    names.pop((key, company))
                continue
            if domain:
                counts[domain][key] += 1
                self.by_domain[domain].setdefault(key, company)
        for company in booking_companies:
            company = " ".join(str(company or "").split())
            key = company_key(company)
            if key:
                names[(key, company)] += 1
        for (key, company), _n in names.most_common():
            self.known.setdefault(key, company)

    def domain_company(self, domain: str) -> str:
        """The one employer a sender domain names, when that employer's name is the domain's."""
        if is_platform_domain(domain):
            return ""
        named = self.by_domain.get(domain) or {}
        if not named:
            return ""
        keys = list(named)
        # Variants of one name ("HCLTech", "HCL Technologies Limited") are one
        # employer only when each matches the domain; otherwise it is ambiguous.
        matching = [k for k in keys if name_matches_domain(named[k], domain)]
        if not matching or len(matching) != len(keys):
            return ""
        best = max(matching, key=lambda k: (k in self.known, -len(k)))
        return self.known.get(best) or named[best]

    def spelled(self, name: str) -> str:
        """The known employer this name is, as the data spells it -- or as the
        mail does, when the data has it only in lower case ("kpmg")."""
        known = self.known.get(company_key(name), "")
        return name if known and known.islower() and not name.islower() else known

    def corroborated(self, name: str, domains: Iterable[str]) -> str:
        """A stated name, kept when a domain the mail carries or a known employer confirms it."""
        if any(name_matches_domain(name, d) for d in domains):
            return self.spelled(name) or name
        return self.spelled(name)


def is_bgv_vendor_name(name: str) -> bool:
    """A background-check vendor's own name ("Digiverifier", "AuthBridge Research"): never an employer."""
    compact = "".join(company_key(name).split())
    return any(len(label) >= 5 and compact.startswith(label)
               for label in (re.sub(r"[^a-z0-9]", "", d.split(".")[0]) for d in BGV_VENDOR_DOMAINS))


def resolve(row: dict[str, Any], evidence: Evidence, *, booking_company: str = "",
            thread_companies: Iterable[str] = (), body: str = "") -> tuple[str, str]:
    """(company, source) for one alert without a company, or ("", "") when nothing proves one.

    A background-check vendor is never the answer, even when another alert
    stored it as a company (an AI reading once named "Digiverifier"): the
    vendor checks a candidate for some employer, it does not employ them.
    """
    company, source = _resolve(row, evidence, booking_company=booking_company,
                               thread_companies=thread_companies, body=body)
    if company and is_bgv_vendor_name(company):
        return "", ""
    return company, source


def _resolve(row: dict[str, Any], evidence: Evidence, *, booking_company: str = "",
             thread_companies: Iterable[str] = (), body: str = "") -> tuple[str, str]:
    people = tuple(p for p in (row.get("candidate_name"),) if p)
    domain = sender_domain(row.get("sender_email"))
    subject = row.get("email_subject") or ""
    body = body or ""
    name = _clean(booking_company, people)
    if name:
        return name, "booking"
    thread = {company_key(c): c for c in thread_companies if _clean(c, people)}
    if len(thread) == 1:
        return next(iter(thread.values())), "thread"
    name = evidence.domain_company(domain)
    if name:
        return name, "sender"
    forwarded = forwarded_domains(body)
    named = {company_key(n): n for n in (evidence.domain_company(d) for d in forwarded) if n}
    if len(named) == 1:
        return next(iter(named.values())), "forwarded sender"
    relay = relay_domain(row.get("sender_email"))
    display = _clean(row.get("sender_name") or "", people)
    if relay:
        name = evidence.domain_company(relay)
        if not name and display and name_matches_domain(display, relay):
            name = evidence.spelled(display) or display
        if name:
            return name, "job board relay"
    domains = [d for d in (domain, relay, *forwarded, *body_domains(body)) if d]
    agreed = ({company_key(n) for n in stated_companies(subject, _SUBJECT_EMPLOYER, people)}
              & {company_key(n) for n in stated_companies(body, _BODY_EMPLOYER, people)})
    for source, text, patterns in (("subject", subject, _SUBJECT_PATTERNS), ("email body", body, _BODY_PATTERNS)):
        confirmed = {}
        for stated in stated_companies(text, patterns, people):
            name = evidence.corroborated(stated, domains) or (stated if company_key(stated) in agreed else "")
            if name:
                confirmed[company_key(name)] = name
        if source == "subject" and not confirmed:
            for segment in _SEGMENTS.split(re.sub(r"^" + _PREFIX, "", text, flags=re.I)):
                name = _clean(segment, people)
                known = evidence.spelled(name) if name else ""
                if known:
                    confirmed[company_key(known)] = known
        if len(confirmed) == 1:
            return next(iter(confirmed.values())), source
    name = evidence.spelled(display) if display else ""
    if name:
        return name, "sender name"
    return "", ""


# -- the employer a booking records (8 and 21 Dec 2026) ----------------------
#
# A booking used to store whatever company the model read, and nothing when it
# read none, so Daily Ops showed a blank for interviews whose mail plainly
# named the employer. Since 8 Dec it also asked the mail -- but with nothing to
# compare a stated name to, and without the two best witnesses: the calendar
# event's own title and the sender's verified domain. A trusted calendar
# invitation never reaches the model at all (`calendar_invite_parser` books it
# directly and names no company), so nearly every one of them was booked blank.
#
# `company_finding` is the one rule for every booking path. In order:
#
# 1. the client an agency states it writes for ("on behalf of Infosys", "our
#    client: Infosys", "your interview with “Infosys” is scheduled");
# 2. the model's reading, when it can be a company and is neither a recruiting
#    agency nor a background-check vendor; when it is only the sender's own
#    name, a known employer named in the title comes first;
# 3. the employer the directory says the sender's verified domain belongs to;
# 4. the company the subject or the calendar title names ("iOPEX Technologies |
#    L1 Round", "Kforce Discussion - Java Developer - Capgemini"), then one the
#    body states, when something confirms it: the directory of employers, a
#    company the alerts already know, or the sender's own verified domain;
# 5. the sender's verified domain, unless this sender places people with clients
#    (its mail says so, or another company's people are invited): the employer
#    this team's earlier answers say, or the name the mail itself writes for it
#    ("this message from Fabrikam is confidential", from @fabrikam.com);
# 6. what `resolve` proves from a mail with no verified sender.
#
# A recruiting agency is never the answer: with no client named, the finding is
# empty and says who wrote. So does a verified domain nobody here can name.
# Nothing is spelled out of a domain. An empty finding is not the end: the
# booking waits in AI Mail Review (`core.interview_company_review`) for a person.

_CLIENT_PATTERNS = (
    re.compile(r"\bon behalf of\s+(?:our\s+(?:client|customer)\s*,?\s*)?(?P<c>[A-Z][\w&.,'’ ]{1,60}?)(?=[,.;\n]|\s+(?:for|we|is|to|and)\b)"),
    re.compile(r"\b(?i:our)\s+(?i:client|customer)\s*(?:,|:|-)?\s*(?P<c>[A-Z][\w&.'’ ]{1,60}?)(?=[,.;\n(]|\s+(?:for|is|has|who|and|to|in)\b)"),
    re.compile(r"\b(?i:client(?:\s+name)?)\s*:\s*(?P<c>[A-Z][\w&.'’ ]{1,60}?)\s*(?=$|[\n,;|(])", re.M),
    # An agency's invitation: "your interview with “Fabrikam” is scheduled". The
    # quotes are what tell a company from an interviewer's name.
    re.compile(r"\b(?i:interview\s+with)\s+[“\"](?P<c>[\w][\w&.'’ ]{1,60}?)[”\"]\s+(?:is|has\s+been)\s+(?i:scheduled|confirmed)\b"),
)
# "Client: Contoso Java Developer ...", run on into the next line: only a name the
# directory knows tells where the company ends.
_CLIENT_LABEL = re.compile(r"\bclient(?:\s+name)?\s*:\s*(?P<rest>[^\n]{2,80})", re.I)
# Who else a Google invitation lists, for mail read before the calendar reader kept it.
_LISTED_GUESTS = re.compile(r"\bGuests\b(.{0,1500}?)\bView all guest info\b", re.S)
# "Screening call for infy": counts only when the directory knows the name.
_SUBJECT_FOR = re.compile(r"\b(?:call|interview|discussion|screening|round)\s+for\s+(?P<c>[\w&.'’ ]{2,40}?)\s*$", re.I)
# What Gmail and Google Calendar put around an event's own title.
_CALENDAR_WRAPPER = re.compile(r"^(?:(?:updated\s+)?invitation(?:\s+from\s+an\s+unknown\s+sender)?|cancell?ed\s+event|accepted|updated)\s*:\s*", re.I)
_CALENDAR_WHEN = re.compile(r"\s+@\s+(?:mon|tue|wed|thu|fri|sat|sun)\b.*$", re.I)
_BOOKING_SEGMENTS = re.compile(r"\|\||\||//|\s[-–—]\s|\s_|_\s?|:")
# Words a mail uses only when the writer is placing someone elsewhere. The
# sender's own name is then an agency's, whatever its domain.
_WRITES_AS_AGENCY = re.compile(
    r"\b(?:our|the|my)\s+(?:end\s+)?client\b|\bclient(?:'s)?\s+(?:round|interview|location|name)\b|\b(?:client|payroll)\s*:|\bon\s+behalf\s+of\s+our\b"
    r"|\b(?:pitch|submit|propose|share)\s+(?:you|your\s+(?:profile|resume|cv))\s+(?:to|for|with)\b"
    r"|\b(?:staffing|recruitment|placement|manpower)\s+(?:agency|firm|company|partner|services|solutions|consultan\w+)\b", re.I)
_AGENCY_NAME = re.compile(r"\b(?:staffing|recruit(?:ment|ers?|ing)|manpower|placements?|talent\s+solutions|job\s+consultan\w+)\b", re.I)
# What may follow a company's name and still be the name ("iOPEX Technologies").
_NAME_CONTINUES = frozenset({
    "technologies", "technology", "solutions", "services", "systems", "infotech", "softech", "software", "labs", "digital",
    "consulting", "consultancy", "analytics", "global", "group", "private", "pvt", "limited", "ltd", "llp", "inc", "corporation",
})
# What a domain adds to the name and the mail leaves out ("Fabrikam", fabrikamservices.com).
_DOMAIN_TAIL = re.compile(r"(?:services?|tech(?:nologies|nology)?|solutions?|systems?|global|india|group|inc|software|analytics|digital|consulting|infotech|labs|corp)$")
# A part of a title that is a round, a subject or a time, so not even a hint.
_NOT_A_HINT = re.compile(r"\d|\b(?:technical|managerial|modell?ing|analytics|data|disc|final|hr|virtual|online)\b", re.I)
_WEB_ADDRESS = re.compile(r"\S+@\S+|(?:https?://|www\.)\S+", re.I)


def calendar_title(result: dict[str, Any]) -> str:
    calendar = result.get("calendar") if isinstance(result.get("calendar"), dict) else {}
    return str(calendar.get("summary") or calendar.get("title") or "").strip()


def verified_sender_domain(result: dict[str, Any], message: dict[str, Any]) -> str:
    """The domain that provably sent this mail, or "".

    Provable: Gmail's own checks passed for the sender's domain (DMARC, DKIM or
    SPF), which is also the condition for the calendar and structured readers
    to accept a mail at all. When a scheduling platform carried the invitation,
    the organiser named in that authenticated invitation is who sent it.
    """
    sender = str(message.get("sender_email") or "").strip().lower()
    domain = sender_domain(sender)
    if not domain:
        return ""
    trusted = str(result.get("classification_source") or "").upper() in {"ICALENDAR_VERIFIED", "STRUCTURED_EMAIL_VERIFIED"}
    if not trusted:
        from services.calendar_invite_parser import _sender_authenticated

        if not _sender_authenticated(message, sender):
            return ""
    if is_platform_domain(domain):
        calendar = result.get("calendar") if isinstance(result.get("calendar"), dict) else {}
        domain = sender_domain(calendar.get("organizer"))
        return "" if is_platform_domain(domain) or not trusted else domain
    return domain


def _is_domains_own_name(name: str, domain: str) -> bool:
    """The name is this domain's, whole: "iOPEX Technologies"/iopex.com, "Fabrikam"/fabrikamservices.com.

    Stricter than `name_matches_domain`, which asks whether one word of a name
    the data already trusts is in the domain: "Data Engineer" is not
    datafabrikam.com's name.
    """
    compact = re.sub(r"[^a-z0-9]", "", company_key(name))
    if len(compact) < 2 or _JOB_TITLE_WORD.search(name) or is_platform_domain(domain):
        return False
    for label in (re.sub(r"[^a-z0-9]", "", label) for label in _domain_labels(domain)):
        if len(label) < 3:
            continue
        stem = _DOMAIN_TAIL.sub("", label)
        if compact in (label, stem) and len(compact) >= 3:
            return True
        tail = re.sub(r"[^a-z0-9 ]", "", company_key(name)).split()
        while len(tail) > 1 and tail[-1] in _NAME_CONTINUES:
            tail.pop()
            if "".join(tail) in (label, stem):
                return True
    return False


def own_name_in_text(domain: str, text: str, people: tuple[str, ...] = ()) -> str:
    """The name the mail itself writes for its sender's domain, or "".

    A run of words whose letters are the domain's ("Tailspin Toys"/tailspin-toys.com),
    with the corporate words that follow it, the longest form the mail uses.
    Addresses and links are left out: a name read off an address is only the
    domain again.
    """
    words = [w.strip("“”\"'‘’()[]<>*,;:!?®™") for w in re.sub(r"[_|/]", " ", _WEB_ADDRESS.sub(" ", str(text or ""))).split()]
    best = ""
    for start, first in enumerate(words):
        if not re.search(r"[A-Z]", first):
            continue
        for size in range(1, 5):
            name = " ".join(words[start:start + size])
            if len(words[start:start + size]) < size or not _is_domains_own_name(name, domain):
                continue
            end = start + size
            while end < len(words) and not words[end - 1].endswith(".") and words[end][:1].isupper() \
                    and words[end].lower().strip(".") in _NAME_CONTINUES:
                end += 1
            whole = _clean(" ".join(words[start:end]), people)
            if len(whole) > len(best):
                best = whole
            break
    return best


def _title_names(titles: Iterable[str], people: tuple[str, ...]) -> list[str]:
    """Every name a subject or calendar title may be giving, best phrasing first."""
    names: list[str] = []
    for title in titles:
        title = _CALENDAR_WHEN.sub("", _CALENDAR_WRAPPER.sub("", " ".join(str(title or "").split())))
        stated = stated_companies(title, (*_SUBJECT_PATTERNS, _SUBJECT_FOR), people)
        parts = [_clean(part, people) for part in _BOOKING_SEGMENTS.split(re.sub(r"^" + _PREFIX, "", title, flags=re.I))]
        names.extend(n for n in (*stated, *parts) if n and n not in names)
    return names


def _written_body(message: dict[str, Any]) -> str:
    """The mail's words: its text copy, else its HTML one without the markup."""
    text = str(message.get("body_text") or message.get("body") or "")
    if text.strip():
        return text
    markup = str(message.get("html_body_text") or message.get("html_body") or "")
    return html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", markup)))


def _labelled_client(text: str) -> str:
    """The known employer right after "Client:", however the line runs on, or ""."""
    from core import company_directory as directory

    for label in _CLIENT_LABEL.finditer(text):
        words = label.group("rest").split()
        for size in range(min(5, len(words)), 0, -1):
            name = directory.employer_named(" ".join(words[:size]))
            if name:
                return name
    return ""


def _outside_guests(result: dict[str, Any], body: str, domain: str) -> list[str]:
    """Domains of other companies whose people the invitation also invites."""
    calendar = result.get("calendar") if isinstance(result.get("calendar"), dict) else {}
    listed = _LISTED_GUESTS.search(body)
    invited = {*(calendar.get("guest_domains") or ()), *(sender_domain(a) for a in re.findall(r"\S+@[\w.-]+", listed.group(1) if listed else ""))}
    own = set(_domain_labels(domain))
    return sorted(d for d in invited if d and not is_platform_domain(d) and not own & set(_domain_labels(d)))


class Finding(dict):
    """`company` and `source`, or an empty company with `reason`, `recruiter` and `suggestions`."""


def company_finding(result: dict[str, Any], message: dict[str, Any], evidence: Evidence | None = None) -> Finding:
    """The hiring company one booking's own mail proves, or why it proves none."""
    from core import company_directory as directory

    evidence = evidence or Evidence([])
    people = tuple(p for p in (str((result.get("candidate") or {}).get("name") or "").strip(),) if p)
    subject, title = str(message.get("subject") or ""), calendar_title(result)
    body = _written_body(message)
    sent_from = sender_domain(message.get("sender_email"))
    domain = verified_sender_domain(result, message)
    recruiter = directory.recruiter_of_domain(domain or sent_from)

    def found(company: str, source: str) -> Finding:
        return Finding(company=company, source=source, recruiter=recruiter, sender_domain=domain, reason="", suggestions=[])

    clients = {company_key(n): n for n in stated_companies(f"{subject}\n{title}\n{body}", _CLIENT_PATTERNS, people)
               if not is_bgv_vendor_name(n) and not directory.recruiter_named(n)}
    if not clients and _labelled_client(body):
        clients = {"": _labelled_client(body)}
    if len(clients) == 1:
        return found(next(iter(clients.values())), "stated client")

    read = clean_company_name(result.get("company"), people=people)
    if read and directory.recruiter_named(read):
        recruiter, read = recruiter or directory.recruiter_named(read), ""
    if is_bgv_vendor_name(read):
        read = ""

    employer = directory.employer_of_domain(domain)
    # Whoever writes for a client is not the employer, whatever its mail calls itself.
    outside = _outside_guests(result, body, domain)
    places = recruiter or domain in evidence.agencies or _WRITES_AS_AGENCY.search(f"{subject}\n{title}\n{body}")

    # The model often reads a small agency's signature as the company. When the
    # reading is only the sender's own name, a known employer in the title
    # comes first, and a mail written for a client does not count it at all.
    senders_name = bool(read) and not directory.employer_named(read) and name_matches_domain(read, domain or sent_from)
    # "Microsoft" is read off a Teams link and "ServiceNow" off the role: such a
    # reading needs the company's own domain behind it.
    skill = company_key(read) in directory.SKILL_NAMES and read != employer
    if read and not senders_name and not skill:
        return found(read, "invite")
    # Before the title: an employer's own may name the customer the work is for.
    if employer:
        return found(employer, "verified sender domain")

    def confirmed(names: Iterable[str]) -> dict[str, str]:
        kept: dict[str, str] = {}
        for name in names:
            if is_bgv_vendor_name(name) or directory.recruiter_named(name) or _AGENCY_NAME.search(name):
                continue
            own = bool(domain) and not places and not outside and _is_domains_own_name(name, domain)
            known = directory.employer_named(name)
            if not known and company_key(name) not in directory.SKILL_NAMES:
                known = evidence.spelled(name)
            if own or known:
                spelled = known or name
                kept.setdefault(company_key(spelled), spelled)
        return kept

    named = _title_names((title, subject), people)
    for source, names in (("subject", named),
                          ("email body", stated_companies(body, _BODY_PATTERNS, people))):
        if source == "email body" and senders_name and not places and not outside and not skill:
            return found(read, "invite")
        kept = confirmed(names)
        if len(kept) > 1:
            # A title that also names a customer or a product's maker: the sender's own name is the employer.
            own = {k: n for k, n in kept.items() if _is_domains_own_name(n, domain)}
            kept = own if domain and not places and own else kept
        if len(kept) == 1:
            return found(next(iter(kept.values())), source)
        if kept:
            return Finding(company="", source="", recruiter=recruiter, sender_domain=domain,
                           reason="names more than one company", suggestions=list(kept.values()))

    if domain and not places and not outside:
        name = evidence.domain_company(domain)
        if name:
            return found(name, "verified sender domain")
        name = own_name_in_text(domain, f"{title}\n{subject}\n{message.get('sender_name') or ''}\n{body}", people)
        if name and not _AGENCY_NAME.search(name) and not is_bgv_vendor_name(name):
            return found(name, "verified sender, named in the email")

    if not places and not outside:
        company, source = resolve(
            {"candidate_name": people[0] if people else "", "sender_email": message.get("sender_email"),
             "sender_name": message.get("sender_name"), "email_subject": subject},
            Evidence([]), body=body,
        )
        if company and not directory.recruiter_named(company):
            return found(company, source)

    if recruiter:
        reason = f"sent by {recruiter}, a recruiting agency, which does not name its client"
    elif places:
        reason = "sent by a company that places people with its clients, and names none"
    elif outside:
        reason = f"people from another company are invited too ({', '.join(outside)})"
    elif not sent_from:
        reason = "no email is linked to this booking"
    elif is_platform_domain(sent_from) and not domain:
        reason = "sent by an interview platform that does not name the employer"
    elif not domain:
        reason = "the sender could not be verified and the email names no company"
    else:
        reason = "the email does not say whether its sender is the hiring company"
    # What a person may want to look at first: the last part of the title, where
    # an agency puts its client ("L1 _ Full Stack Developer _ Fabrikam"), never
    # one that names the candidate ("Priya/Asha").
    own_words = {w for p in people for w in company_key(p).split() if len(w) > 2}
    hints = [n for n in named if not own_words & set(company_key(n).split()) and not directory.recruiter_named(n) and not _JOB_TITLE_WORD.search(n) and not _NOT_A_HINT.search(n)
             and not {company_key(n), company_key(n).split(" ")[0]} & directory.SKILL_NAMES and re.search(r"[A-Z]", n)]
    return Finding(company="", source="", recruiter=recruiter, sender_domain=domain or "", reason=reason, suggestions=hints[-2:])


def booking_company(result: dict[str, Any], message: dict[str, Any], evidence: Evidence | None = None) -> tuple[str, str]:
    """(company, source) a new booking records, from its own mail, or ("", "")."""
    finding = company_finding(result, message, evidence)
    return finding["company"], finding["source"]

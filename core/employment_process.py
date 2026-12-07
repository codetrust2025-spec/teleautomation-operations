"""Employment processes: the companies of one hiring process, grouped from mail evidence.

One job often reaches a candidate as mail from several companies: the payroll
employer that issues the offer (VHS Professional Services), the client the
candidate will work at (TCS), a recruitment agency that sourced them, and a
background-check vendor (First Advantage). Mail Alerts listed each as a
company of its own, so one job read as four opportunities (owner, 7 Dec 2026:
"VHS -- 7 emails, TCS -- 1, Company not identified -- 1, Tata Electronics --
1: 4 companies" for what was one employment process and one unrelated mail).

This module groups one person's companies into employment processes from
evidence the mail itself carries, and nothing else. No company or candidate
is named here; every rule is about what a mail states or shares.

Confirmed evidence joins two companies into one process:

  thread   -- mails of both are in the same Gmail conversation;
  names    -- a mail of one names the other -- its whole name, its initials
              ("TCS" for Tata Consultancy Services, learnt from the mail
              that spells it out) or its own mail domain, in the mail's own
              text (quoted history is cleaned away first) -- and states how
              they are tied: "Client: TCS", "deployed at", "on the payroll
              of", "interview with", "for our client", "TCS project". A mail
              naming no employer, or a vendor's, needs no such wording;
  domain   -- a mail filed under one company was sent from the other's own
              domain;
  same day -- a mail of one names the other and schedules its call on the
              day of the other's own interview with the person: a staffing
              company's "Test Call - <role> - Brillio" at 11:00 and Brillio's
              interview at 12:00 (live, 7 Dec 2026). The named company is the
              employer and the other the recruitment agency, unless that
              one issues the offer: then it is the payroll employer and the
              named company its client. The same mention on another day only
              asks a person;
  reviewed -- a person confirmed the relationship in AI Mail Review.

"Names" and "domain" join a company to what its mail names only when all of
it belongs to one process: an agency writing to the candidate about two
clients is two opportunities and joins neither. A mail naming three or more
of the person's other companies is a list and names nobody.

A background-check vendor and a mail no company is known for never join two
processes: they serve whoever asked. They attach to the one process their
evidence points at (it names the process's companies, shares its
conversation, came from a company's own domain, or states the same joining
date); a background
check that names nobody attaches to the only process that had reached an
offer when the check began. Pointing at more than one process, or at none,
they stay apart.

Possible evidence never merges. It shows the smaller process as an
"unverified association" of the larger, and AI Mail Review asks a person:

  brand    -- the names share a distinctive word (Tata Electronics, Tata
              Consultancy Services) but are not the same employer;
  mention  -- one company's mail names the other without stating a tie;
  date     -- two named companies state the same joining date;
  timing   -- a mail naming no company arrived while exactly one process was
              at offer stage, with nothing else connecting it;
  and confirmed evidence that pointed at more than one process.

A shared sender address is never evidence: one recruiter writes for many
employers, and fourteen interviews from one agency address are fourteen
companies' (6 Dec 2026). A company's own domain is.

The person is not a company. Alerts stored before the resolver rejected the
candidate's own name carry it as their company (live, 7 Dec 2026: four
interviews from four employers filed under "Gangadhar Nagarale"). Every mail
names the person, so such a "company" was named by everyone: seven employers
waited in AI Mail Review as "mentions Gangadhar Nagarale", and the payroll
employer, naming both it and the client, pointed at two processes and joined
neither. Given the person's names (`people`), a company that is only the
person's name -- the rule `clean_company_name` applies -- is a company not
identified that gives and takes no evidence: it stays on its own.

Roles come from what the mails state: "Client: TCS", "deployed at TCS", "for
our client TCS" make TCS the client, and so does a company's own mail that
speaks of "the client" and names one other company ("onboarded once your
selection is confirmed by client ... TCS BA ID": the payroll employer never
wrote "client: TCS", live 7 Dec 2026); "Payroll: VHS", "on the rolls of VHS",
"offer you employment in VHS" make VHS the payroll employer; a company that
speaks of "our client" and issues no offer is a recruitment agency; a vendor
name, or mail that all comes from vendor domains, makes a background-check
vendor. One vendor mail filed under an employer (the vendor's DigiLocker
request filed under the payroll employer, live 7 Dec 2026) does not: it had
made the payroll employer a vendor that joins nothing, and shown its offers as
background checks.

Pure: no database. `core.recruitment_mail_store` gathers the mail and reads
the result; the stored alerts are never rewritten.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable

from core.mail_alert_company import (
    BGV_VENDOR_DOMAINS, company_key, is_bgv_vendor_name, is_platform_domain, name_matches_domain, sender_domain,
)
from features.ollama_invite_extract import clean_company_name

# Selection-stage mail: an offer, a selection, joining, onboarding or a check.
OFFER_STAGE = frozenset({
    "job_selection_confirmed", "offer_received", "offer_accepted", "joining_confirmed", "joining_date_updated",
    "onboarding_started", "document_verification", "compensation_confirmation", "hr_confirmation",
    "selection_needs_reading",
})
CHECK_STAGE = frozenset({"background_verification", "document_verification"})

ROLE_PAYROLL = "Payroll employer"
ROLE_CLIENT = "Client"
ROLE_AGENCY = "Recruitment agency"
ROLE_BGV = "Background verification"
ROLE_EMPLOYER = "Employer"
ROLE_UNIDENTIFIED = "Company not identified"
ROLE_RELATED = "Related company"
# The order roles are listed in a process.
ROLE_ORDER = (ROLE_PAYROLL, ROLE_EMPLOYER, ROLE_CLIENT, ROLE_AGENCY, ROLE_BGV, ROLE_RELATED, ROLE_UNIDENTIFIED)

# Words that say nothing about which company a name is: a shared one is no
# evidence ("Tech Mahindra" and "Tech Data", "Global Logic" and "Global Payments").
GENERIC_WORDS = frozenset("""
    a an and the of for in at to by on & co company companies group groups global international india indian
    services service solutions solution technologies technology tech software systems system consulting
    consultancy consultants consultant infotech info it labs digital data analytics professional professionals
    business businesses networks network corporate hr staffing management resources resource human enterprises
    enterprise partners partner private pvt limited ltd llp inc corp corporation associates ventures holdings
    world worldwide national new first united american asia asian pacific south north east west
    """.split())
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?"
          r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_JOINING_CUE = re.compile(
    r"\b(?:date\s+of\s+joining|joining\s+date|d\.?o\.?j\.?|join(?:ing)?\s+(?:us\s+|duty\s+)?on|report(?:ing)?\s+(?:date|on)"
    r"|day\s+of\s+joining|onboarding\s+date|start\s+date)\b", re.I)
_DATE_AFTER_CUE = (
    re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-/.,]*(" + _MONTH + r")[a-z]*[\s\-/.,']*(\d{4})\b", re.I),
    re.compile(r"\b(" + _MONTH + r")[a-z]*[\s\-/.]*(\d{1,2})(?:st|nd|rd|th)?[\s,\-/.]*(\d{4})\b", re.I),
    re.compile(r"\b(\d{1,2})[\-/.](\d{1,2})[\-/.](\d{4})\b"),
)


@dataclass(frozen=True)
class Mail:
    """One alert, as the grouping reads it."""
    id: str
    key: str                    # the company (employer) key; "~..." for a mail no company is known for
    name: str = ""              # the company's display name, "" when none
    sender: str = ""
    sender_name: str = ""
    subject: str = ""
    body: str = ""              # the mail's own text, quoted history removed
    thread: str = ""
    at: datetime | None = None
    classification: str = ""
    interview_on: str = ""      # the day the interview or call it schedules takes place (ISO), "" when none
    interview_time: str = ""    # its time as stated ("11:00"), for the evidence shown


@dataclass(frozen=True)
class Decision:
    """A person's answer in AI Mail Review about one company and another."""
    member_key: str
    other_key: str
    decision: str               # "merge" or "separate"
    decided_by: str = ""
    decided_at: Any = None


@dataclass
class Edge:
    a: str
    b: str
    kind: str
    strength: str               # "confirmed" or "possible"
    detail: str
    mail_id: str = ""


@dataclass
class Member:
    key: str
    name: str
    role: str = ROLE_RELATED
    process: str = ""           # the process this company belongs to (its key)
    count: int = 0
    evidence: list[str] = field(default_factory=list)
    association_of: str = ""    # for a process that is an unverified association: the process it may belong to
    association_evidence: list[str] = field(default_factory=list)


@dataclass
class Process:
    key: str
    members: list[str]
    joining_date: str = ""      # ISO date, "" when no mail states one
    evidence: list[str] = field(default_factory=list)
    association_of: str = ""
    association_evidence: list[str] = field(default_factory=list)

    @property
    def merged(self) -> bool:
        return len(self.members) > 1


@dataclass
class Grouping:
    """One person's companies and employment processes."""
    members: dict[str, Member]
    processes: dict[str, Process]

    def process_of(self, key: str) -> str:
        member = self.members.get(key)
        return member.process if member else key

    def label(self, process_key: str) -> str:
        """"Payroll employer: VHS Professional Services · Client: TCS"."""
        process = self.processes.get(process_key)
        if not process:
            return ""
        parts = []
        for key in process.members:
            member = self.members[key]
            if member.role == ROLE_UNIDENTIFIED or not member.name:
                continue
            parts.append(f"{member.role}: {member.name}" if process.merged else member.name)
        return " · ".join(parts)


# ---------------------------------------------------------------- text helpers

def _norm(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip() + " "


def _words(name: str) -> list[str]:
    return company_key(name).split()


def _initials(name: str) -> str:
    words = [w for w in re.split(r"[^A-Za-z0-9]+", str(name or "")) if w and w.lower() not in {"of", "and", "the", "&"}]
    return "".join(w[0] for w in words).upper() if len(words) >= 2 else ""


def _distinctive(name: str) -> str:
    """The name's first distinctive word ("tata" in Tata Electronics), or ""."""
    for word in _words(name):
        if len(word) >= 3 and word not in GENERIC_WORDS and not word.isdigit():
            return word
        break
    return ""


def stated_joining_dates(text: str) -> list[str]:
    """Each joining date the text states, as ISO dates, in the order stated."""
    found: list[str] = []
    for cue in _JOINING_CUE.finditer(text or ""):
        window = text[cue.end():cue.end() + 60]
        for index, pattern in enumerate(_DATE_AFTER_CUE):
            match = pattern.search(window)
            if not match:
                continue
            try:
                if index == 0:
                    day, month, year = int(match.group(1)), _MONTHS[match.group(2)[:3].lower()], int(match.group(3))
                elif index == 1:
                    month, day, year = _MONTHS[match.group(1)[:3].lower()], int(match.group(2)), int(match.group(3))
                else:
                    day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
                value = date(year, month, day).isoformat()
            except (KeyError, ValueError):
                continue
            if value not in found:
                found.append(value)
            break
    return found


# ---------------------------------------------------------------- roles

def _role_patterns(form: str) -> dict[str, list[re.Pattern]]:
    """What a mail states about the company spelled `form`, by role."""
    f = form
    return {
        ROLE_CLIENT: [
            re.compile(r"\b(?:end[\s-]+)?client(?:\s+(?:name|company))?\s*[:\-–—=|]*\s*(?:m/?s\.?\s*)?" + f, re.I),
            re.compile(f + r"\s*(?:\(|[-–—|,]\s*)?\s*(?:end\s+)?client\b", re.I),
            re.compile(r"\b(?:deployed|deputed|placed|posted|stationed)\s+(?:at|to|with|on)\s+(?:the\s+)?(?:client\s+)?" + f, re.I),
            re.compile(r"\b(?:for|with|at)\s+(?:our|the|your)\s+(?:esteemed\s+)?client,?\s+(?:m/?s\.?\s*)?" + f, re.I),
            re.compile(r"\bclient\s+(?:location|site|office|place)\s+(?:of|at)\s+" + f, re.I),
            re.compile(r"\bon\s+behalf\s+of\s+(?:our\s+client,?\s+)?" + f, re.I),
            re.compile(r"\bwork(?:ing)?\s+(?:for|at|with)\s+(?:our\s+)?client\s+" + f, re.I),
        ],
        ROLE_PAYROLL: [
            re.compile(r"\bpayroll(?:\s+(?:company|partner|of|with|under|by))?\s*[:\-–—=|]*\s*(?:m/?s\.?\s*)?" + f, re.I),
            re.compile(f + r"\s*(?:\(|[-–—|,]\s*)?\s*payroll\b", re.I),
            re.compile(r"\b(?:on|under)\s+(?:the\s+)?(?:rolls?|payroll)\s+of\s+(?:m/?s\.?\s*)?" + f, re.I),
            re.compile(r"\b(?:offer(?:ing)?\s+(?:you\s+)?)?employment\s+(?:in|with)\s+(?:m/?s\.?\s*)?" + f, re.I),
            re.compile(r"\bappointment\s+(?:letter\s+)?(?:from|with|in)\s+" + f, re.I),
            re.compile(r"\b(?:third|3rd)[\s-]+party\s+(?:payroll|employee|contract)\s+(?:of|with|under)\s+" + f, re.I),
        ],
    }


def _relation_patterns(form: str) -> list[re.Pattern]:
    """Wording that ties the mail's sender to the company spelled `form` in one hiring process:
    hiring, interviewing or onboarding for it, a project or account of it, a partner of it."""
    f = form
    return [
        re.compile(r"\b(?:interview|onboarding|joining|position|role|requirement|opening|opportunity|assignment|project"
                   r"|deployment|engagement|offer|hiring|recruitment|vacancy)\s+(?:at|with|for|in|into)\s+"
                   r"(?:our\s+client\s+)?(?:m/?s\.?\s*)?" + f, re.I),
        re.compile(f + r"\s+(?:project|account|engagement|assignment|requirement|opening|position|role|onboarding"
                   r"|interview|offer|campus|office|bgv|background)\b", re.I),
        re.compile(r"\b(?:greetings|invitation|offer|message)\s+from\s+" + f, re.I),
        re.compile(r"\b(?:vendor|partner|payroll|client|employer)\s+(?:company\s+)?(?:is\s+|:\s*)?(?:m/?s\.?\s*)?" + f, re.I),
        re.compile(r"\b(?:through|via)\s+(?:our\s+(?:partner|vendor)\s+)?(?:m/?s\.?\s*)?" + f, re.I),
        re.compile(r"\b(?:engaged|appointed|authori[sz]ed)\s+by\s+" + f, re.I),
        re.compile(f + r"\s+(?:has|have)\s+(?:engaged|appointed|authori[sz]ed|partnered|initiated|requested)\b", re.I),
    ]


def _form_regex(name: str) -> str:
    """A name as it may be written: its words with any punctuation or spacing between."""
    words = [re.escape(w) for w in re.split(r"[^A-Za-z0-9]+", name) if w]
    return r"\b" + r"[\s\W_]{0,3}".join(words) + r"\b" if words else r"(?!)"


_AGENCY_SPEECH = re.compile(
    r"\b(?:our\s+(?:esteemed\s+)?client|on\s+behalf\s+of|we\s+are\s+(?:a\s+)?(?:recruitment|staffing|hiring|placement)"
    r"|(?:recruitment|staffing|hiring|talent\s+acquisition)\s+partner)\b", re.I)
_AGENCY_NAME = re.compile(r"\b(?:consult\w*|staffing|recruit\w*|placement\w*|manpower|talent|search|hr\s+solutions)\b", re.I)
_OFFER_ISSUED = re.compile(
    r"\b(?:offer\s+of\s+employment|offer\s+letter|appointment\s+letter|pleased\s+to\s+offer|letter\s+of\s+intent)\b", re.I)
# "The client" spoken of without its name: "confirmed by client", "the client
# project", "client location". Who it is comes from the one company the mail names.
_THE_CLIENT = re.compile(
    r"\b(?:(?:by|the|to|at|with)\s+(?:the\s+)?client\b(?!\s+(?:name|company)\b)"
    r"|client\s+(?:project|location|site|office|place|side|interview|round|selection|confirmation|onboarding))", re.I)


# ---------------------------------------------------------------- the grouping

class _Company:
    def __init__(self, key: str):
        self.key = key
        self.names: dict[str, int] = defaultdict(int)
        self.mails: list[Mail] = []
        self.domains: set[str] = set()
        self.threads: set[str] = set()
        self.forms: list[tuple[str, re.Pattern]] = []   # (written form, pattern) for mentions
        self.brands: set[str] = set()
        self.personal = False   # stored under the person's own name: no company at all

    @property
    def unidentified(self) -> bool:
        return self.key.startswith("~") or self.personal

    @property
    def name(self) -> str:
        if not self.names:
            return ""
        return max(self.names.items(), key=lambda item: (item[1], len(item[0])))[0]

    @property
    def bgv(self) -> bool:
        """A background-check vendor: by its name, or because all its mail (platforms aside) comes from vendors."""
        if self.personal:
            return False
        if any(is_bgv_vendor_name(n) for n in self.names):
            return True
        def vendor(domain: str) -> bool:
            return any(domain == v or domain.endswith("." + v) for v in BGV_VENDOR_DOMAINS)
        # Mail platforms (a forward from the candidate's Gmail) say nothing; vendor domains count as vendors.
        own = {d for d in self.sender_domains if vendor(d) or not is_platform_domain(d)}
        return bool(own) and all(vendor(d) for d in own)

    @property
    def sender_domains(self) -> set[str]:
        return {sender_domain(m.sender) for m in self.mails} - {""}

    @property
    def attach_only(self) -> bool:
        """A vendor or an unknown company: it joins a process, never bridges two."""
        return self.unidentified or self.bgv


def _expansions(key: str, texts: Iterable[str]) -> set[str]:
    """Spelled-out names of a short key the person's mail carries ("Tata Consultancy Services" for TCS)."""
    if not (3 <= len(key) <= 5 and key.isalpha() and " " not in key):
        return set()
    found = set()
    for text in texts:
        # Every run of capitalised words, and within it every stretch whose
        # initials are the key ("Contoso Consultancy Services" in "... Services Limited").
        for match in re.finditer(r"\b[A-Z][a-z]+(?:\s+(?:of\s+|and\s+|&\s+)?[A-Z][a-z]+)+\b", text or ""):
            words = re.findall(r"[A-Z][a-z]+", match.group(0))
            for start in range(len(words)):
                stretch = words[start:start + len(key)]
                if len(stretch) == len(key) and "".join(w[0] for w in stretch).lower() == key:
                    found.add(" ".join(stretch))
    return found


def _prepare(companies: dict[str, _Company]) -> None:
    texts = [f"{m.subject}\n{m.body}" for c in companies.values() for m in c.mails]
    for company in companies.values():
        if company.unidentified:
            continue
        written: dict[str, None] = {}
        for name in list(company.names) + sorted(_expansions(company.key, texts)):
            words = [w for w in re.split(r"[^A-Za-z0-9]+", name) if w]
            key_words = _words(name)
            if not key_words:
                continue
            brand = _distinctive(name)
            if brand:
                company.brands.add(brand)
            if len(key_words) == 1 and len(key_words[0]) <= 5:
                # A short single word is an acronym: "TCS", "VHS", only in capitals.
                written[key_words[0].upper()] = None
                continue
            written[" ".join(words[:len(key_words)])] = None
            initials = _initials(" ".join(words[:len(key_words)]))
            if len(initials) >= 3:
                written[initials] = None
        for form in written:
            if form.isupper() and " " not in form:
                pattern = re.compile(r"(?<![A-Za-z0-9])" + re.escape(form) + r"(?![A-Za-z0-9])")
            elif " " not in form:
                # One word: written as a name (capitalised or in capitals), never as a common word.
                pattern = re.compile(r"\b(?:" + re.escape(form[:1].upper() + form[1:]) + "|" + re.escape(form.upper()) + r")\b")
            else:
                pattern = re.compile(_form_regex(form), re.I)
            company.forms.append((form, pattern))
        for domain in company.domains:
            company.forms.append((domain, re.compile(r"(?:@|//|www\.|\b)" + re.escape(domain) + r"\b", re.I)))


def _is_person(names: Iterable[str], people: tuple[str, ...]) -> bool:
    """Every stored name is only the person's own name: the resolver's rule (`clean_company_name`) refuses it
    for the person, and for nothing else."""
    names = [n for n in names if n]
    return bool(names and people) and all(
        clean_company_name(n) and not clean_company_name(n, people=people) for n in names)


def _names(company: _Company, text: str) -> str:
    """The form `text` names `company` by, or ""."""
    for form, pattern in company.forms:
        if pattern.search(text):
            return form
    return ""


def group_person(mails: Iterable[Mail], decisions: Iterable[Decision] = (), *,
                 people: Iterable[str] = ()) -> Grouping:
    """Group one person's mail into employment processes. See the module docstring.

    `people`: the person's own names (the alerts' candidate names). A company
    stored under one of them is no company and gives no evidence.
    """
    people = tuple(dict.fromkeys(" ".join(str(p).split()) for p in people if p and str(p).strip()))
    companies: dict[str, _Company] = {}
    for mail in mails:
        company = companies.setdefault(mail.key, _Company(mail.key))
        company.mails.append(mail)
        if mail.name and not company.unidentified:
            company.names[" ".join(mail.name.split())] += 1
        if mail.thread:
            company.threads.add(mail.thread)
    for company in companies.values():
        if not company.unidentified and _is_person(company.names, people):
            company.personal = True
            company.names.clear()
    for company in companies.values():
        for domain in company.sender_domains:
            if not is_platform_domain(domain) and any(name_matches_domain(n, domain) for n in company.names):
                company.domains.add(domain)
    _prepare(companies)

    edges: list[Edge] = []
    keys = sorted(companies)
    roles: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    # What each company's mail names: its whole name, initials or own domain.
    # Directed: "X's mail names Y". A mail naming three or more of the
    # person's other companies is a list and names nobody.
    for key in keys:
        company = companies[key]
        for mail in company.mails:
            text = f"{mail.subject}\n{mail.body}"
            named = {}
            for other in keys:
                if other == key or companies[other].unidentified:
                    continue
                form = _names(companies[other], text)
                if form:
                    named[other] = form
            if len(named) >= 3:
                continue
            for other, form in named.items():
                written = re.escape(form) if form.isupper() and " " not in form else _form_regex(form)
                stated = []
                for role, patterns in _role_patterns(written).items():
                    if any(p.search(text) for p in patterns):
                        roles[other][role].append(key)
                        stated.append(role)
                # A company's own mail that speaks of "the client" and names one
                # other company: that company is the client ("onboarded once
                # your selection is confirmed by client ... TCS BA ID", live).
                if (not stated and len(named) == 1 and not company.attach_only
                        and _THE_CLIENT.search(text) and not _AGENCY_SPEECH.search(text)):
                    roles[other][ROLE_CLIENT].append(key)
                    stated.append(ROLE_CLIENT)
                who = company.name or f"A mail with no company (\u201c{_short(mail.subject)}\u201d)"
                # Between two named companies a mention merges only when the
                # mail states the tie ("Client: TCS", "deployed at", "interview
                # with"): a company is mentioned for many reasons. A mail that
                # names no employer, or a vendor's, belongs where it points.
                related = bool(stated) or any(p.search(text) for p in _relation_patterns(written))
                # Or when the call it schedules falls on the day of the named
                # company's own interview: an agency's call for a role at the
                # company, ahead of the company's interview.
                paired = None if related or company.attach_only else _same_day(mail, companies[other])
                if stated:
                    detail = f"{who} names {companies[other].name} as {' and '.join(r.lower() for r in stated)}"
                elif paired:
                    related = True
                    roles[other][ROLE_EMPLOYER].append(key)
                    detail = (f"{who} names {companies[other].name} in “{_short(mail.subject)}”, "
                              f"scheduled {_when(mail)}, the day of {companies[other].name}'s own interview "
                              f"({_when(paired)})")
                elif related or company.attach_only:
                    detail = f"{who} names {companies[other].name}"
                else:
                    detail = f"{who} mentions {companies[other].name} without stating how they are related"
                strength = "confirmed" if related or company.attach_only else "possible"
                edges.append(Edge(key, other, "names", strength, detail, mail.id))
            # A mail filed under one company but sent from another's own
            # domain: the other company's people wrote it ("X names Y").
            domain = sender_domain(mail.sender)
            for other in keys:
                if other != key and domain and domain in companies[other].domains:
                    edges.append(Edge(other, key, "domain", "confirmed",
                                      f"{companies[other].name}'s own domain ({domain}) sent a "
                                      f"{company.name or 'company-less'} mail", mail.id))
    # Shared conversations and joining dates; shared names.
    dates = {k: {d for m in companies[k].mails for d in stated_joining_dates(f"{m.subject}\n{m.body}")} for k in keys}
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            ca, cb = companies[a], companies[b]
            loose = ca.attach_only or cb.attach_only
            if ca.threads & cb.threads:
                edges.append(Edge(a, b, "thread", "confirmed", "In the same email conversation"))
            same = dates[a] & dates[b]
            if same and not (ca.attach_only and cb.attach_only):
                edges.append(Edge(a, b, "same date", "confirmed" if loose else "possible",
                                  f"Both state the joining date {_day(sorted(same)[0])}"))
            if not loose and ca.brands & cb.brands:
                edges.append(Edge(a, b, "brand", "possible",
                                  f"{ca.name} and {cb.name} share the name \u201c{sorted(ca.brands & cb.brands)[0].title()}\u201d"))
    # People's answers in AI Mail Review: the latest per pair decides.
    latest: dict[frozenset, Decision] = {}
    for decision in sorted(decisions, key=lambda d: str(d.decided_at or "")):
        pair = frozenset((decision.member_key, decision.other_key))
        if len(pair) == 2:
            latest[pair] = decision
    separated = {pair for pair, d in latest.items() if d.decision == "separate"}
    for pair, decision in latest.items():
        if decision.decision == "merge" and pair <= set(companies):
            a, b = sorted(pair)
            edges.append(Edge(a, b, "reviewed", "confirmed",
                              f"Confirmed in AI Mail Review{' by ' + decision.decided_by if decision.decided_by else ''}"))
    edges = [e for e in edges if frozenset((e.a, e.b)) not in separated
             and not (companies[e.a].personal or companies[e.b].personal)]
    roles = {k: v for k, v in roles.items() if not companies[k].personal}
    for stated in roles.values():
        for role in stated:
            stated[role] = [k for k in stated[role] if not companies[k].personal]
    return _assemble(companies, edges, roles, separated)


def _short(subject: str) -> str:
    subject = " ".join(str(subject or "").split())
    return subject if len(subject) <= 60 else subject[:57] + "..."


def _same_day(mail: Mail, company: _Company) -> Mail | None:
    """A mail of `company` scheduling an interview on the day `mail` schedules its own, or None."""
    if not mail.interview_on:
        return None
    return next((m for m in sorted(company.mails, key=lambda m: (_stamp(m.at), m.id))
                 if m.interview_on == mail.interview_on), None)


def _when(mail: Mail) -> str:
    return f"{_day(mail.interview_on)}{' at ' + mail.interview_time if mail.interview_time else ''}"


def _day(iso: str) -> str:
    try:
        value = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return str(iso or "")
    return f"{value.day} {value.strftime('%B %Y')}"


def _stamp(at: datetime | None) -> float:
    try:
        return at.timestamp() if at else float("-inf")
    except (OverflowError, OSError, ValueError):  # pragma: no cover - a date outside the platform's range
        return float("-inf")


def _assemble(companies, edges, roles, separated) -> Grouping:
    keys = sorted(companies)
    parent = {k: k for k in keys}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def apart(ra, rb) -> bool:
        """A person said two companies of these groups are separate: no evidence joins them again."""
        return any((find(x) == ra and find(y) == rb) or (find(x) == rb and find(y) == ra)
                   for x, y in (tuple(pair) for pair in separated) if x in parent and y in parent)

    def union(a, b) -> bool:
        ra, rb = find(a), find(b)
        if ra == rb:
            return True
        if apart(ra, rb):
            return False
        parent[max(ra, rb)] = min(ra, rb)
        return True

    confirmed = [e for e in edges if e.strength == "confirmed"]
    named = [k for k in keys if not companies[k].attach_only]
    bridge = set(named)
    evidence: dict[str, list[str]] = defaultdict(list)

    def note(e):
        for k in (e.a, e.b):
            if e.detail not in evidence[k]:
                evidence[k].append(e.detail)

    # 1. Named companies. A shared conversation or a review joins both ways.
    for e in confirmed:
        if e.kind in ("thread", "reviewed") and e.a in bridge and e.b in bridge and union(e.a, e.b):
            note(e)
    # What a company's mail names joins it to that company -- unless it names
    # companies of two processes: an agency writing for two clients is two
    # opportunities, not one, and joins neither.
    targets: dict[str, list[Edge]] = defaultdict(list)
    for e in confirmed:
        if e.kind in ("names", "domain") and e.a in bridge and e.b in bridge:
            targets[e.a].append(e)
    changed = True
    while changed:
        changed = False
        for k in named:
            foreign = {find(e.b) for e in targets[k]} - {find(k)}
            if len(foreign) == 1 and union(k, next(iter(foreign))):
                changed = True
    for k in named:
        for e in targets[k]:
            if find(e.b) == find(k):
                note(e)
    # 2. Vendors and mail no company is known for: with each other only by
    # conversation, then to the one process their evidence points at.
    loose = [k for k in keys if companies[k].attach_only]
    for e in confirmed:
        if e.kind in ("thread", "reviewed") and companies[e.a].attach_only and companies[e.b].attach_only:
            union(e.a, e.b)
    clusters: dict[str, list[str]] = defaultdict(list)
    for k in loose:
        clusters[find(k)].append(k)
    attached: dict[str, list[str]] = {}
    for root, members in clusters.items():
        pointed: dict[str, list[str]] = defaultdict(list)
        for e in confirmed:
            if e.a in members and e.b not in members and not companies[e.b].attach_only:
                pointed[find(e.b)].append(e.detail)
            elif e.b in members and e.a not in members and not companies[e.a].attach_only:
                pointed[find(e.a)].append(e.detail)
        if len(pointed) == 1:
            (target, details), = pointed.items()
            if not apart(root, target):
                for k in members:
                    parent[k] = target
                attached[root] = list(dict.fromkeys(details))
    # 3. A background check that names nobody: the only process that had
    # reached an offer when the check began.
    processes = _components(keys, find)
    for root, members in clusters.items():
        if root in attached or not any(companies[k].bgv for k in members):
            continue
        began = min((m.at for k in members for m in companies[k].mails if m.at), key=_stamp, default=None)
        if not began:
            continue
        offers = [p for p, ks in processes.items() if p != root and any(k in bridge for k in ks)
                  and _offer_before(companies, ks, began)]
        if len(offers) == 1 and not apart(root, offers[0]):
            for k in members:
                parent[k] = offers[0]
            attached[root] = ["The only employment process with an offer when the background check began"]
    processes = _components(keys, find)
    cluster_of = {k: root for root, members in clusters.items() for k in members}

    members: dict[str, Member] = {}
    result: dict[str, Process] = {}
    for root, ks in processes.items():
        role_of = _roles(companies, ks, roles)
        anchor = _anchor(companies, ks, role_of)
        proc_evidence: list[str] = []
        if len(ks) > 1:
            for k in ks:
                for detail in evidence.get(k, []) + attached.get(cluster_of.get(k, ""), []):
                    if detail not in proc_evidence:
                        proc_evidence.append(detail)
        ordered = sorted(ks, key=lambda k: (ROLE_ORDER.index(role_of[k]), -len(companies[k].mails), k))
        result[anchor] = Process(key=anchor, members=ordered, joining_date=_joining_date(companies, ks),
                                 evidence=proc_evidence)
        for k in ks:
            members[k] = Member(key=k, name=companies[k].name, role=role_of[k], process=anchor,
                                count=len(companies[k].mails), evidence=list(proc_evidence))
    _associate(companies, edges, members, result, separated, bridge)
    return Grouping(members=members, processes=result)


def _associate(companies, edges, members, result, separated, bridge) -> None:
    """Possible evidence between two processes: the smaller is an unverified association of the larger."""
    size = {p: sum(len(companies[k].mails) for k in proc.members) for p, proc in result.items()}
    found: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

    def apart(small, large):
        return any(frozenset((x, y)) in separated for x in result[small].members for y in result[large].members)

    for e in edges:
        pa, pb = members[e.a].process, members[e.b].process
        if pa == pb:
            continue
        # Confirmed evidence that joined nothing (a mail pointing at two
        # processes, an agency naming two clients) still deserves a look.
        detail = e.detail if e.strength == "possible" else e.detail + ", but it points at more than one process"
        small, large = sorted((pa, pb), key=lambda p: (size[p], p))
        if not apart(small, large) and detail not in found[small][large]:
            found[small][large].append(detail)
    # A mail naming no company, arriving while exactly one process was at offer stage.
    for p, proc in result.items():
        if (len(proc.members) != 1 or not companies[proc.members[0]].unidentified or companies[proc.members[0]].personal
                or found.get(p)):
            continue
        company = companies[proc.members[0]]
        at = min((m.at for m in company.mails if m.at), key=_stamp, default=None)
        if not at or not any(m.classification in OFFER_STAGE | CHECK_STAGE for m in company.mails):
            continue
        near = [q for q, other in result.items() if q != p and any(k in bridge for k in other.members)
                and _offer_near(companies, other.members, at)]
        if len(near) == 1 and not apart(p, near[0]):
            found[p][near[0]].append("It arrived while that process was at offer stage, and nothing in it names a company")
    targets = set()
    for small in sorted(found, key=lambda p: (size[p], p)):
        if small in targets:
            continue
        options = {q: d for q, d in found[small].items() if not result[q].association_of}
        if not options:
            continue
        large = max(options, key=lambda q: (len(options[q]), size[q], q))
        targets.add(large)
        result[small].association_of = large
        result[small].association_evidence = options[large]
        for k in result[small].members:
            members[k].association_of = large
            members[k].association_evidence = options[large]


def _components(keys, find) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for k in keys:
        out[find(k)].append(k)
    return dict(out)


def _offer_before(companies, keys, began: datetime) -> bool:
    """An offer-stage mail in the 60 days before `began` (a check follows an offer)."""
    for k in keys:
        for m in companies[k].mails:
            if m.at and m.classification in OFFER_STAGE and m.classification not in CHECK_STAGE \
                    and 0 <= _stamp(began) - _stamp(m.at) <= 60 * 86400:
                return True
    return False


def _offer_near(companies, keys, at: datetime) -> bool:
    for k in keys:
        for m in companies[k].mails:
            if m.at and m.classification in OFFER_STAGE and abs(_stamp(at) - _stamp(m.at)) <= 30 * 86400:
                return True
    return False


def _roles(companies, keys: list[str], stated) -> dict[str, str]:
    """Each company's role in its process, from what the process's mail states.

    `stated[k][role]` lists the companies whose mail stated k's role; only
    statements from inside the process count.
    """
    inside = set(keys)
    role: dict[str, str] = {}
    for k in keys:
        company = companies[k]
        if company.bgv:
            role[k] = ROLE_BGV
        elif company.unidentified:
            role[k] = ROLE_UNIDENTIFIED
    named = [k for k in keys if k not in role]
    if len(named) == 1:
        role[named[0]] = ROLE_EMPLOYER
        return role
    for k in named:
        said = {r: [s for s in who if s in inside] for r, who in stated.get(k, {}).items()}
        if said.get(ROLE_PAYROLL) and not said.get(ROLE_CLIENT):
            role[k] = ROLE_PAYROLL
        elif said.get(ROLE_CLIENT) and not said.get(ROLE_PAYROLL):
            role[k] = ROLE_CLIENT
    issued = [k for k in named if k not in role
              and any(_OFFER_ISSUED.search(f"{m.subject}\n{m.body}") for m in companies[k].mails)]
    # A company another one's call was scheduled for (`_same_day`): the role is
    # at it. It employs, and the company that arranged the call is a
    # recruitment agency -- unless that company issues the offer, which makes
    # it the payroll employer and the company its client.
    for k in named:
        speakers = [s for s in stated.get(k, {}).get(ROLE_EMPLOYER, []) if s in inside and s != k]
        if k in role or not speakers:
            continue
        if any(s in issued for s in speakers):
            role[k] = ROLE_CLIENT
            continue
        role[k] = ROLE_EMPLOYER
        for s in speakers:
            role.setdefault(s, ROLE_AGENCY)
    issued = [k for k in issued if k not in role]
    clients = [k for k in named if role.get(k) == ROLE_CLIENT]
    for k in named:
        if k in role:
            continue
        speaks = any(_AGENCY_SPEECH.search(f"{m.subject}\n{m.body}") for m in companies[k].mails)
        if k in issued and len(issued) == 1:
            role[k] = ROLE_PAYROLL if clients or speaks else ROLE_EMPLOYER
        elif speaks or _AGENCY_NAME.search(companies[k].name):
            role[k] = ROLE_AGENCY
    left = [k for k in named if k not in role]
    if len(left) == 1 and not any(role.get(k) in (ROLE_PAYROLL, ROLE_EMPLOYER) for k in named):
        role[left[0]] = ROLE_PAYROLL if clients else ROLE_EMPLOYER
    for k in named:
        role.setdefault(k, ROLE_RELATED)
    # A payroll employer needs a client; without one it is the employer.
    if not any(role[k] == ROLE_CLIENT for k in named):
        for k in named:
            if role[k] == ROLE_PAYROLL:
                role[k] = ROLE_EMPLOYER
    return role


def _anchor(companies, keys, role_of) -> str:
    """The process's key: its payroll employer or employer, else its largest named company."""
    def rank(k):
        return (0 if role_of[k] in (ROLE_PAYROLL, ROLE_EMPLOYER) else 1,
                companies[k].unidentified, companies[k].bgv, -len(companies[k].mails), k)
    return sorted(keys, key=rank)[0]


def _joining_date(companies, keys) -> str:
    """The joining date the newest mail stating one states: a revision supersedes the offer."""
    stated = []
    for k in keys:
        for m in companies[k].mails:
            found = stated_joining_dates(f"{m.subject}\n{m.body}")
            if found:
                stated.append((_stamp(m.at), m.id, found[-1]))
    return max(stated)[2] if stated else ""

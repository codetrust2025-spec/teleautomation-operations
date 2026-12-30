"""Whose mail domain is whose: large employers, and recruiting agencies.

Public reference data, the counterpart of `mail_alert_company.PLATFORM_DOMAINS`.
It answers two questions about a mail's sender that the mail often leaves
unsaid:

* an employer's own domain names that employer. "Technical Round 1" from
  @cgi.com is an interview with CGI, though no line of the mail says so;
* a recruiting agency's domain never does. A "Screening call" from
  @kforce.co.in is an interview with some client of Kforce, and only the
  client's own name, stated in the mail, answers which.

A domain in neither list is simply unknown: nothing is derived from its
spelling, and AI Mail Review asks a person (`core.interview_company_review`).
Adding a line here is a statement of public fact about who owns a domain, never
a way to settle one booking.
"""
from __future__ import annotations

import re

# domain -> the employer's name, as it writes it.
EMPLOYER_DOMAINS: dict[str, str] = {
    # IT services and consulting
    "accenture.com": "Accenture", "altimetrik.com": "Altimetrik", "atos.net": "Atos", "bdo.com": "BDO",
    "birlasoft.com": "Birlasoft", "brillio.com": "Brillio", "capgemini.com": "Capgemini", "cgi.com": "CGI",
    "coforge.com": "Coforge", "cognizant.com": "Cognizant", "cyient.com": "Cyient", "deloitte.com": "Deloitte",
    "dxc.com": "DXC Technology", "epam.com": "EPAM Systems", "exlservice.com": "EXL", "ey.com": "EY",
    "fractal.ai": "Fractal Analytics", "genpact.com": "Genpact", "globallogic.com": "GlobalLogic",
    "grantthornton.com": "Grant Thornton", "gspann.com": "GSPANN", "happiestminds.com": "Happiest Minds",
    "hcl.com": "HCLTech", "hcltech.com": "HCLTech", "hexaware.com": "Hexaware Technologies", "ibm.com": "IBM",
    "infosys.com": "Infosys", "infy.com": "Infosys", "innominds.com": "Innominds", "iopex.com": "iOPEX Technologies",
    "kellton.com": "Kellton", "kpit.com": "KPIT Technologies",
    "kpmg.com": "KPMG", "ltimindtree.com": "LTIMindtree", "ltts.com": "L&T Technology Services", "mathco.com": "MathCo",
    "mphasis.com": "Mphasis", "mu-sigma.com": "Mu Sigma", "nagarro.com": "Nagarro", "nttdata.com": "NTT DATA",
    "persistent.com": "Persistent Systems", "publicissapient.com": "Publicis Sapient", "pwc.com": "PwC", "quest-global.com": "Quest Global",
    "sonata-software.com": "Sonata Software", "synechron.com": "Synechron", "tataelxsi.com": "Tata Elxsi",
    "tavant.com": "Tavant Technologies", "tcs.com": "Tata Consultancy Services", "techmahindra.com": "Tech Mahindra",
    "thoughtworks.com": "Thoughtworks", "tigeranalytics.com": "Tiger Analytics", "unisys.com": "Unisys",
    "ust.com": "UST", "valuelabs.com": "ValueLabs", "valuemomentum.com": "ValueMomentum", "virtusa.com": "Virtusa",
    "wipro.com": "Wipro", "wissen.com": "Wissen Technology", "wns.com": "WNS", "zensar.com": "Zensar Technologies",
    # Banking, insurance and health
    "aexp.com": "American Express", "barclays.com": "Barclays", "bofa.com": "Bank of America", "citi.com": "Citi",
    "cvshealth.com": "CVS Health", "db.com": "Deutsche Bank", "elevancehealth.com": "Elevance Health",
    "fidelity.com": "Fidelity Investments", "gs.com": "Goldman Sachs", "hsbc.com": "HSBC",
    "jpmchase.com": "JPMorgan Chase", "jpmorgan.com": "JPMorgan Chase", "mastercard.com": "Mastercard",
    "metlife.com": "MetLife", "morganstanley.com": "Morgan Stanley", "novartis.com": "Novartis", "optum.com": "Optum",
    "paypal.com": "PayPal", "pfizer.com": "Pfizer", "sc.com": "Standard Chartered", "statestreet.com": "State Street",
    "thehartford.com": "The Hartford", "ubs.com": "UBS", "uhc.com": "UnitedHealthcare", "visa.com": "Visa",
    "wellsfargo.com": "Wells Fargo",
    # Manufacturing, retail and property
    "bmwgroup.com": "BMW Group", "bosch.com": "Bosch", "cbre.com": "CBRE", "dell.com": "Dell Technologies",
    "honeywell.com": "Honeywell", "jll.com": "JLL", "lowes.com": "Lowe's", "mercedes-benz.com": "Mercedes-Benz",
    "philips.com": "Philips", "savills.com": "Savills", "se.com": "Schneider Electric", "shell.com": "Shell",
    "siemens.com": "Siemens", "steris.com": "STERIS", "target.com": "Target", "tesco.com": "Tesco",
    "volvocars.com": "Volvo Cars", "walmart.com": "Walmart",
    # Product companies whose names are also everyday skills (`SKILL_NAMES`)
    "adobe.com": "Adobe", "amazon.com": "Amazon", "cisco.com": "Cisco", "oracle.com": "Oracle",
    "salesforce.com": "Salesforce", "sap.com": "SAP", "servicenow.com": "ServiceNow", "vmware.com": "VMware",
}

# Other written forms of an employer above, by `company_key`.
EMPLOYER_ALIASES: dict[str, str] = {
    "bahwan cybertek": "Bahwan Cybertek", "bahwancybertek": "Bahwan Cybertek",
    "infy": "Infosys", "capgemini group": "Capgemini", "tcs": "Tata Consultancy Services", "hcl": "HCLTech", "hcl tech": "HCLTech",
    "hcl technologies": "HCLTech", "hexaware": "Hexaware Technologies", "jp morgan": "JPMorgan Chase",
    "jpmorgan": "JPMorgan Chase", "jp morgan chase": "JPMorgan Chase", "jpmc": "JPMorgan Chase", "dxc": "DXC Technology",
    "epam": "EPAM Systems", "exl service": "EXL", "ernst young": "EY", "ltts": "L&T Technology Services",
    "lti mindtree": "LTIMindtree", "kpit": "KPIT Technologies", "persistent": "Persistent Systems",
    "pricewaterhousecoopers": "PwC", "tavant": "Tavant Technologies", "zensar": "Zensar Technologies",
    "wells fargo bank": "Wells Fargo", "mercedes benz": "Mercedes-Benz", "citibank": "Citi", "hartford": "The Hartford",
}

# Recruiting and staffing agencies: they write for a client, so neither their
# domain nor their name is the company an interview is with.
RECRUITER_DOMAINS: dict[str, str] = {
    "2coms.com": "2COMS", "abcconsultants.in": "ABC Consultants", "adecco.com": "Adecco", "aerotek.com": "Aerotek",
    "allegisgroup.com": "Allegis Group", "apexsystems.com": "Apex Systems", "artech.com": "Artech",
    "careernet.in": "Careernet", "collabera.com": "Collabera", "dexian.com": "Dexian", "experis.com": "Experis",
    "hays.com": "Hays", "hirexa.com": "Hirexa", "idctechnologies.com": "IDC Technologies",
    "insightglobal.com": "Insight Global", "joulestowatts.co": "JoulesToWatts", "joulestowatts.com": "JoulesToWatts",
    "judge.com": "The Judge Group", "kellyservices.com": "Kelly Services", "kforce.co.in": "Kforce",
    "kforce.com": "Kforce", "manpower.com": "Manpower", "manpowergroup.com": "ManpowerGroup",
    "mastech.com": "Mastech", "michaelpage.co.in": "Michael Page", "michaelpage.com": "Michael Page",
    "nityo.com": "Nityo Infotech", "quesscorp.com": "Quess Corp", "randstad.com": "Randstad", "randstad.in": "Randstad",
    "roberthalf.com": "Robert Half", "spectraforce.com": "SPECTRAFORCE", "teamlease.com": "TeamLease",
    "teksystems.com": "TEKsystems", "xpheno.com": "Xpheno",
}

# Employers whose names a subject uses for the skill, not the company: "L1
# Interview | ServiceNow" is a role. Such a name counts only from its own domain.
SKILL_NAMES = frozenset({
    "adobe", "amazon", "aws", "azure", "cisco", "databricks", "google", "informatica", "microsoft", "mongodb", "okta",
    "oracle", "pega", "sailpoint", "salesforce", "sap", "service now", "servicenow", "snowflake", "tableau", "uipath",
    "vmware", "workday",
})

_LEGAL = {"pvt", "private", "ltd", "limited", "llp", "inc", "incorporated", "co", "corp", "corporation", "india"}


def key(value: str | None) -> str:
    """`mail_alert_company.company_key`: case, punctuation and trailing legal words ignored."""
    words = re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).split()
    while words and words[-1] in _LEGAL:
        words.pop()
    return " ".join(words)


_BY_NAME = {**{key(name): name for name in EMPLOYER_DOMAINS.values()}, **EMPLOYER_ALIASES}
_RECRUITER_KEYS = {key(name): name for name in RECRUITER_DOMAINS.values()}


def _owner(domain: str, owners: dict[str, str]) -> str:
    domain = str(domain or "").strip().lower()
    while "." in domain:
        if domain in owners:
            return owners[domain]
        domain = domain.split(".", 1)[1]
    return ""


def employer_of_domain(domain: str) -> str:
    """The employer whose own domain this is ("jobs.capgemini.com" -> Capgemini), or ""."""
    return _owner(domain, EMPLOYER_DOMAINS)


def recruiter_of_domain(domain: str) -> str:
    """The recruiting agency whose domain this is, or ""."""
    return _owner(domain, RECRUITER_DOMAINS)


def employer_named(name: str) -> str:
    """The employer a written name is ("infy" -> Infosys), or "" for a name nobody here knows and for a skill's."""
    found = key(name)
    return "" if found in SKILL_NAMES else _BY_NAME.get(found, "")


def recruiter_named(name: str) -> str:
    """The recruiting agency a written name is ("Kforce India Pvt Ltd" -> Kforce), or ""."""
    found = key(name)
    for agency, spelled in _RECRUITER_KEYS.items():
        if found == agency or found.startswith(agency + " "):
            return spelled
        # Run together as people type it ("InsightGlobalStaffing"). Long names
        # only: a short one also begins other companies' names.
        joined = agency.replace(" ", "")
        if len(joined) >= 10 and found.replace(" ", "").startswith(joined):
            return spelled
    return ""

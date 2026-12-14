"""The designation taxonomy: one file, consistent with itself, read the same way everywhere.

features/designation_taxonomy.json is the single source of designations,
technology stacks, skills and aliases. These tests hold it to its own rules
(no alias pointing two ways, every reference resolvable) and pin the readings
the classification depends on: the free-text technology field gives a
designation only where it plainly names one, and skills suggest one only by
the evidence rules.
"""

from __future__ import annotations

import json

import pytest

from features import designation_taxonomy as t


@pytest.fixture(autouse=True)
def _fresh():
    t.reload()
    yield
    t.reload()


def test_the_file_loads_and_validates():
    data = t.taxonomy()
    assert {d["id"] for d in data["designations"]} >= {"unclassified", "java_full_stack_developer"}
    assert {s["id"] for s in data["stacks"]} >= {"not_recorded"}
    assert [s["id"] for s in data["statuses"]] == list(t.STATUSES)
    # Comments are for people reading the file, not for the API.
    assert "_comment" not in json.dumps(data)


def test_every_audit_category_has_a_place():
    """The 26 categories of the Dec 2026 resume audit, verified and not, each
    map onto a designation (two Data Analyst categories share one designation
    and differ by stack)."""
    audit = [
        "React.js Developer", "Java Selenium Automation Test Engineer", "ServiceNow Developer",
        "Azure Data Engineer", "Azure DevOps Engineer", "GCP Data Engineer", "MERN Stack Developer",
        "Java Full Stack Developer", "Playwright Automation Test Engineer", "Power BI Developer",
        "Data Analyst", "Salesforce Developer", "SAP FICO Functional Consultant", "ETL Test Engineer",
        "QA Automation Test Engineer (tool unverified)", "DevOps Engineer (cloud unverified)",
        "Python Automation Test Engineer", "AWS DevOps Engineer", "Salesforce Professional (role unverified)",
        "Salesforce QA Engineer", "SAP ABAP Developer", "Manual Test Engineer",
        "Oracle Apps Technical Consultant", "Java Developer", "Unclassified (verification required)",
    ]
    for label in audit:
        assert t.designation_from_name(label), label
    assert len(t.designation_ids()) == 25


@pytest.mark.parametrize("value, designation, stack", [
    ("React JS", "react_js_developer", "react"),
    ("react-js", "react_js_developer", "react"),
    ("Java Full Stack", "java_full_stack_developer", "java_react_spring_boot"),
    ("AzureDataFactory", "azure_data_engineer", "azure_data"),
    ("Azure DevOps", "azure_devops_engineer", "azure_devops"),
    ("ServiceNowPlatform", "servicenow_developer", "servicenow"),
    ("Selenium (Java)", "java_selenium_automation_test_engineer", "selenium_java"),
    ("Associate Engineer - Manual Testing", "manual_test_engineer", "manual_testing"),
    # The field names an area, not a role: generic designation, to be verified.
    ("Selenium WebDriver", "qa_automation_test_engineer", "selenium"),
    ("Salesforce", "salesforce_professional", "salesforce"),
    ("DevOps", "devops_engineer", "devops"),
    # Too thin to name any designation: a stack at most.
    ("Azure", None, "azure"),
    ("Java", None, "java"),
    ("GoogleCloudPlatform(GCP)", None, "gcp"),
    ("Informatica PowerCenter", None, "informatica"),
    ("Custom Software Engineer", None, None),
    ("", None, None),
])
def test_the_technology_field_names_a_designation_only_when_it_plainly_does(value, designation, stack):
    assert t.from_technology(value) == {"designation_id": designation, "stack_id": stack}


@pytest.mark.parametrize("skills, expected", [
    # The latest-resume case of the audit: React front end with Spring Boot
    # services is full stack, not React-only.
    ("React.js, Next.js, TypeScript, Java, Spring Boot, Python, FastAPI", "java_full_stack_developer"),
    ("React, Redux, TypeScript, Jest", "react_js_developer"),
    ("MongoDB, Express, React, Node.js, Redis", "mern_stack_developer"),
    ("Azure Data Factory, Databricks, PySpark, Delta Lake", "azure_data_engineer"),
    ("GCP, BigQuery, Dataflow, Dataproc, Airflow", "gcp_data_engineer"),
    # Pipelines *for* React apps do not make a DevOps engineer a React developer.
    ("Azure DevOps, Terraform, AKS, Docker, React", "azure_devops_engineer"),
    ("Selenium, Java, TestNG, Cucumber", "java_selenium_automation_test_engineer"),
    ("Python, Selenium, Pytest", "python_automation_test_engineer"),
    ("Playwright, TypeScript, Postman", "playwright_automation_test_engineer"),
    ("Salesforce, Apex, LWC", "salesforce_developer"),
    ("Excel, communication", None),
    ("", None),
])
def test_skills_suggest_a_designation_by_the_evidence_rules(skills, expected):
    assert t.suggest_from_skills(skills) == expected


def test_skills_are_spelled_the_taxonomy_way_and_deduplicated():
    assert t.normalise_skills("react js, ReactJS, Spring, terraform, Some Tool, some tool") == [
        "React.js", "Spring Boot", "Terraform", "Some Tool",
    ]


def test_spelling_variants_group_exactly_as_canonical_technology_always_did():
    """The grouping keys moved into the taxonomy file; their results did not change."""
    from features.candidate_store import canonical_technology

    before = {
        "react js": "React JS", "reactjs": "React JS", "node js": "Node JS", "nodejs": "Node JS",
        "angular": "Angular", "angularjs": "Angular", "mern stack": "MERN stack", "aws devops": "AWS DevOps",
        "automation testing": "Automation Testing", "testing": "Testing", "etl": "ETL",
        "sap basis": "SAP BASIS", "unspecified": "Unspecified", "data analyst": "Data Analyst",
    }
    for key, label in before.items():
        assert canonical_technology(key) == label
        assert canonical_technology(key.upper().replace(" ", "_")) == label
    assert canonical_technology("") == "Unspecified"
    assert canonical_technology("  Some New Tech ") == "Some New Tech"


def _write(tmp_path, mutate):
    data = json.loads(t.TAXONOMY_PATH.read_text(encoding="utf-8"))
    mutate(data)
    path = tmp_path / "taxonomy.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d["designations"].append(dict(d["designations"][0])), "defined twice"),
    (lambda d: d["designations"][0].update(default_stack="nope"), "unknown default stack"),
    (lambda d: d["designations"][1]["technology_aliases"].append("React JS"), "maps to both"),
    (lambda d: d["designations"][0]["evidence_rules"][0]["all_of"].append(["no_such_skill"]), "unknown skill"),
    (lambda d: d.update(designations=[x for x in d["designations"] if x["id"] != "unclassified"]), "unclassified"),
])
def test_a_self_contradicting_file_is_refused(tmp_path, monkeypatch, mutate, message):
    monkeypatch.setattr(t, "TAXONOMY_PATH", _write(tmp_path, mutate))
    t.reload()
    with pytest.raises(t.TaxonomyError, match=message):
        t.taxonomy()


def test_a_new_designation_is_one_edit_to_the_file(tmp_path, monkeypatch):
    def add(d):
        d["designations"].append({
            "id": "kotlin_android_developer", "label": "Kotlin Android Developer", "family": "Mobile",
            "default_stack": "not_recorded", "specific": True, "aliases": [], "technology_aliases": ["Kotlin Android"],
            "evidence_rules": [],
        })
    monkeypatch.setattr(t, "TAXONOMY_PATH", _write(tmp_path, add))
    t.reload()
    assert t.from_technology("kotlin android")["designation_id"] == "kotlin_android_developer"
    assert t.designation_label("kotlin_android_developer") == "Kotlin Android Developer"


def test_the_repository_file_holds_no_candidate_identity():
    """Public repository: labels and aliases only, never a person."""
    text = t.TAXONOMY_PATH.read_text(encoding="utf-8")
    assert "@" not in text
    import re
    assert not re.search(r"\b[6-9]\d{9}\b", text)
    assert not re.search(r"\b[0-9a-f]{10}\b", text)

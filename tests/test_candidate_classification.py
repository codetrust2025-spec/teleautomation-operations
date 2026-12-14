"""Candidate classification: separate from the record, never verified by itself.

Through the real entry points -- the candidate list and bootstrap, the
interview roster summary, the roster CSV, the review/import routes -- on
synthetic records. What must hold:

* a record shows a designation, stack and status whether or not one is stored;
* the technology field only ever gives a *provisional* reading;
* recording, verifying and importing write the classification store only --
  the candidate store is never saved, so bookings, payments and the original
  technology value cannot change;
* duplicates of one person are counted once and never merged;
* an import accounts for every record, never overwrites a verified
  classification, and applies nothing if any entry is wrong.
"""

from __future__ import annotations

import asyncio
import csv
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from features import candidate_classification as cc
from features import candidate_store as cs
from features import designation_taxonomy as t


def _row(cid, name, technology, phone, **extra):
    return {
        "id": cid, "name": name, "technology": technology, "phone": phone, "stage": "in_progress",
        "task": "in_progress", "reference": "Test Handler", "payment": 0, "service_type": "profile_service",
        "date": "2026-11-10", "time": "10:00", "time_end": "11:00", "slot_confirmed": True,
        "interview_round": "L1", "interview_attendee": "Bhavana", **extra,
    }


ROWS = [
    _row("c-react-1", "Asha Example", "React JS", "9000000101"),
    _row("c-fullstack", "Bina Example", "React JS", "9000000102"),
    _row("c-azure", "Chitra Example", "Azure", "9000000103"),
    # One person, two round-wise records: counted once, never merged.
    _row("c-sf-a", "Devi Example", "Salesforce", "9000000104", service_type="round_wise"),
    _row("c-sf-b", "Devi Example", "Salesforce", "+91 90000 00104", service_type="round_wise", date="2026-11-12"),
    _row("c-blank", "Esha Example", "", "9000000105"),
]


@pytest.fixture
def store(monkeypatch, tmp_path):
    rows = [dict(r) for r in ROWS]
    monkeypatch.setattr(cs, "_load", lambda force=False: {"candidates": rows})

    def no_save(*_a, **_k):
        raise AssertionError("the candidate store must never be written by a classification")

    monkeypatch.setattr(cs, "_save", no_save)
    monkeypatch.setattr(cc, "_use_postgres", lambda: False)
    cc.set_file_for_tests(str(tmp_path / "classifications.json"))
    from features import test_record_exclusions
    test_record_exclusions.set_for_tests([])
    yield rows
    cc.set_file_for_tests(None)
    test_record_exclusions.set_for_tests(None)


def listed(**filters):
    return {r["id"]: r for r in cs.list_candidates(stage="all", month="all", **filters)}


def test_every_record_shows_a_classification_with_nothing_stored(store):
    rows = listed()
    assert rows["c-react-1"]["designation"] == "React.js Developer"
    assert rows["c-react-1"]["classification_status"] == "provisional"
    assert rows["c-react-1"]["classification_source"] == "technology_field"
    # "Azure" does not say which role: a stack, and verification required.
    assert rows["c-azure"]["designation_id"] == "unclassified"
    assert rows["c-azure"]["technology_stack"] == "Microsoft Azure"
    assert rows["c-azure"]["classification_status"] == "verification_required"
    assert rows["c-blank"]["classification_source"] == "none"
    # The original value is exactly as entered.
    assert [rows[c]["technology"] for c in ("c-react-1", "c-azure", "c-blank")] == ["React JS", "Azure", ""]


def test_a_reviewed_classification_overrides_the_field_and_is_verified_only_by_a_person(store):
    cc.set_classification(
        "c-fullstack", designation_id="java_full_stack_developer", stack_id="java_react_spring_boot",
        secondary_skills="Java, Spring Boot, React, Python", status="verified",
        evidence={"source": "resume", "resume_id": "r-1"}, note="Latest resume: two full-stack projects",
        source_technology="React JS", by="Owner",
    )
    row = listed()["c-fullstack"]
    assert row["designation"] == "Java Full Stack Developer"
    assert row["technology_stack"] == "Java + Spring Boot + React"
    assert row["secondary_skills"] == ["Java", "Spring Boot", "React.js", "Python"]
    assert row["classification_status"] == "verified"
    assert row["classification_verified_by"] == "Owner"
    assert row["technology"] == "React JS"  # untouched
    assert row["interview_round"] == "L1" and row["slot_confirmed"] is True


@pytest.mark.parametrize("kwargs, message", [
    ({"designation_id": "qa_automation_test_engineer", "status": "verified", "evidence": {"source": "resume"}},
     "cannot be verified"),
    ({"designation_id": "react_js_developer", "status": "verified", "evidence": {"source": "technology_field"}},
     "only from the resume"),
    ({"designation_id": "no_such_role", "status": "provisional"}, "Unknown designation"),
    ({"designation_id": "react_js_developer", "stack_id": "nope", "status": "provisional"}, "Unknown technology stack"),
    ({"designation_id": "react_js_developer", "status": "certain"}, "Unknown status"),
])
def test_what_the_rules_refuse(store, kwargs, message):
    with pytest.raises(cc.ClassificationError, match=message):
        cc.set_classification("c-react-1", by="Owner", **kwargs)


def test_history_keeps_every_change_and_verify_confirms_what_is_shown(store):
    cc.set_classification("c-react-1", designation_id="react_js_developer", status="provisional", by="Owner")
    cc.verify("c-react-1", by="Owner", resume_id="r-9", row=dict(ROWS[0]))
    items = cc.history("c-react-1")
    assert [i["action"] for i in items] == ["verify", "set"]
    assert items[0]["after"]["status"] == "verified"
    assert items[0]["after"]["evidence"] == {"source": "resume", "resume_id": "r-9"}


def test_a_later_edit_to_the_technology_field_is_flagged_not_overwritten(store):
    cc.set_classification("c-react-1", designation_id="react_js_developer", status="verified",
                          evidence={"source": "resume"}, source_technology="React JS", by="Owner")
    store[0]["technology"] = "Angular"
    row = listed()["c-react-1"]
    assert row["designation_id"] == "react_js_developer"
    assert row["classification_technology_changed"] is True


def test_a_designation_removed_from_the_taxonomy_is_shown_and_needs_review(store):
    record = {"designation_id": "retired_role", "stack_id": "", "status": "verified", "evidence": {}}
    resolved = cc.resolve(ROWS[0], record)
    assert resolved["designation"] == "Unknown designation (retired_role)"
    assert resolved["classification_status"] == "verification_required"


def test_filters_search_and_the_overview_count_people_once(store):
    cc.set_classification("c-azure", designation_id="azure_data_engineer", stack_id="azure_data",
                          secondary_skills="Azure Data Factory, Databricks, Terraform",
                          status="verified", evidence={"source": "resume"}, by="Owner")
    assert set(listed(designation=["azure_data_engineer"])) == {"c-azure"}
    assert set(listed(designation="salesforce_professional,react_js_developer")) == {"c-sf-a", "c-sf-b", "c-react-1", "c-fullstack"}
    assert set(listed(classification_status=["verification_required"])) == {"c-blank"}
    # Skills, stack and designation are searchable.
    assert set(listed(search="terraform")) == {"c-azure"}
    assert set(listed(search="azure data engineer")) == {"c-azure"}

    payload = cs.bootstrap_data(month="all")
    summary = payload["designation_summary"]
    assert summary["records"] == 6
    assert summary["people"] == 5  # the two Salesforce records are one person
    sf = next(i for i in summary["by_designation"] if i["id"] == "salesforce_professional")
    assert (sf["records"], sf["people"]) == (2, 1)


def test_bootstrap_route_passes_the_designation_filter(store, monkeypatch):
    from api.routers import candidates as route
    from core import dashboard_access

    monkeypatch.setattr(dashboard_access, "handler_reference_scope", lambda request, reference: reference)
    payload = asyncio.run(route.candidates_bootstrap(
        request=None, stage=None, task=None, search=None, month="all", pending_only=False,
        reference=None, include_global_stats=False, designation=["react_js_developer"], classification_status=None,
    ))
    assert {r["id"] for r in payload["candidates"]} == {"c-react-1", "c-fullstack"}


def test_daily_ops_and_analytics_filter_and_break_down_by_designation(store, monkeypatch):
    monkeypatch.setattr(cs, "_annotate_resume_missing", lambda rows: rows)
    summary = cs.interview_global_summary("2026-11-01", "2026-11-30")
    by_designation = {i["id"]: i["count"] for i in summary["booking_overview"]["by_designation"]}
    assert by_designation["react_js_developer"] == 2
    assert by_designation["salesforce_professional"] == 2
    options = {o["id"] for o in summary["interviews"]["designation_options"]}
    assert {"react_js_developer", "salesforce_professional", "unclassified"} <= options

    narrowed = cs.interview_global_summary("2026-11-01", "2026-11-30", filter_designation=["salesforce_professional"])
    assert narrowed["booking_overview"]["total"] == 2
    monitor = cs.interview_monitor("2026-11-01", "2026-11-30", filter_designation="react_js_developer")
    assert {r["id"] for r in monitor["interviews"]} == {"c-react-1", "c-fullstack"}


def test_roster_csv_carries_the_classification_after_the_old_columns(store):
    rows = list(csv.reader(io.StringIO(cs.roster_csv_rows(cs.list_candidates(stage="all", month="all")))))
    assert rows[0] == ["#", "Name", "Technology (as entered)", "Technical Designation", "Technology stack",
                       "Secondary skills", "Classification status"]
    by_name = {r[1]: r for r in rows[1:]}
    assert by_name["Asha Example"][3:] == ["React.js Developer", "React.js", "", "Provisional"]


# ── Importing a reviewed audit ─────────────────────────────────────────────

def _seed(*entries):
    return {"version": 1, "entries": list(entries)}


FULL_STACK = {"candidate_ids": ["c-fullstack"], "designation_id": "java_full_stack_developer",
              "stack_id": "java_react_spring_boot", "secondary_skills": ["Java", "Spring Boot", "React"], "status": "verified",
              "evidence": {"source": "resume"}, "note": "latest resume"}
SALESFORCE = {"candidate_ids": ["c-sf-a", "c-sf-b"], "designation_id": "salesforce_professional",
              "status": "verification_required", "evidence": {"source": "technology_field"}}


def test_the_preview_accounts_for_every_record_and_writes_nothing(store, tmp_path):
    preview = cc.import_preview(_seed(FULL_STACK, SALESFORCE), cs.list_candidates(stage="all", month="all"))
    assert preview["records"] == preview["accounted_for"] == 6
    assert preview["problems"] == []
    actions = {c["candidate_id"]: c["action"] for c in preview["changes"]}
    assert actions == {"c-fullstack": "create", "c-sf-a": "create", "c-sf-b": "create",
                       "c-react-1": "unchanged", "c-azure": "unchanged", "c-blank": "unchanged"}
    assert not (tmp_path / "classifications.json").exists()


def test_apply_writes_the_classification_store_only_and_is_idempotent(store):
    rows = cs.list_candidates(stage="all", month="all")
    result = cc.import_apply(_seed(FULL_STACK, SALESFORCE), rows, by="Owner")
    assert result["applied"] == 3
    assert listed()["c-fullstack"]["designation"] == "Java Full Stack Developer"
    again = cc.import_apply(_seed(FULL_STACK, SALESFORCE), cs.list_candidates(stage="all", month="all"), by="Owner")
    assert again["applied"] == 0


def test_an_import_never_overwrites_a_verified_classification(store):
    cc.set_classification("c-fullstack", designation_id="mern_stack_developer", status="verified",
                          evidence={"source": "resume"}, by="Owner")
    preview = cc.import_preview(_seed(FULL_STACK), cs.list_candidates(stage="all", month="all"))
    change = next(c for c in preview["changes"] if c["candidate_id"] == "c-fullstack")
    assert change["action"] == "conflict"
    cc.import_apply(_seed(FULL_STACK), cs.list_candidates(stage="all", month="all"), by="Owner")
    assert listed()["c-fullstack"]["designation_id"] == "mern_stack_developer"


@pytest.mark.parametrize("bad", [
    {"candidate_ids": ["no-such-record"], "designation_id": "react_js_developer"},
    {"candidate_ids": ["c-azure"], "designation_id": "qa_automation_test_engineer", "status": "verified"},
    {"candidate_ids": [], "designation_id": "react_js_developer"},
])
def test_one_wrong_entry_stops_the_whole_import(store, tmp_path, bad):
    with pytest.raises(cc.ClassificationError, match="nothing was applied"):
        cc.import_apply(_seed(FULL_STACK, bad), cs.list_candidates(stage="all", month="all"), by="Owner")
    assert not (tmp_path / "classifications.json").exists()


# ── The routes ─────────────────────────────────────────────────────────────

@pytest.fixture
def client(store, monkeypatch):
    from api.routers import designations
    from core import dashboard_auth_vps as auth

    role = {"value": "admin"}
    monkeypatch.setattr(auth, "operator_profile_from_cookies",
                        lambda cookies: {"username": "owner", "role": role["value"], "reference": None})
    from core import dashboard_access
    monkeypatch.setattr(dashboard_access, "handler_reference_scope", lambda request, reference: reference)
    monkeypatch.setattr(cs, "get_candidate", lambda cid: next((cs._with_computed(r) for r in store if r["id"] == cid), None))
    app = FastAPI()
    app.include_router(designations.router)
    c = TestClient(app)
    c.role = role
    return c


def test_reading_is_for_every_operator_writing_for_the_administrator(client):
    client.role["value"] = "handler"
    assert client.get("/designations/taxonomy").json()["can_edit"] is False
    assert client.get("/designations/review").json()["count"] == 6
    assert client.get("/candidates/c-azure/classification").status_code == 200
    body = {"designation_id": "azure_data_engineer", "stack_id": "azure_data", "status": "verified",
            "evidence_source": "resume"}
    assert client.put("/candidates/c-azure/classification", json=body).status_code == 403
    assert client.post("/candidates/c-azure/classification/verify", json={}).status_code == 403
    assert client.post("/designations/import/preview", json={"seed": _seed(FULL_STACK)}).status_code == 403

    client.role["value"] = "admin"
    saved = client.put("/candidates/c-azure/classification", json=body).json()
    assert saved["status"] == "ok" and saved["stored"]["designation_id"] == "azure_data_engineer"
    detail = client.get("/candidates/c-azure/classification").json()
    assert detail["classification"]["classification_status"] == "verified"
    assert detail["history"][0]["changed_by"] == "owner"


def test_apply_to_duplicates_records_each_record_without_merging(client):
    body = {"designation_id": "salesforce_developer", "status": "provisional", "apply_to_duplicates": True}
    result = client.put("/candidates/c-sf-a/classification", json=body).json()
    assert result["also_applied_to"] == ["c-sf-b"]
    review = {i["id"]: i for i in client.get("/designations/review").json()["items"]}
    assert review["c-sf-a"]["designation_id"] == review["c-sf-b"]["designation_id"] == "salesforce_developer"
    assert [d["id"] for d in review["c-sf-a"]["duplicates"]] == ["c-sf-b"]


def test_review_queue_puts_verification_required_first(client):
    items = client.get("/designations/review").json()["items"]
    assert items[0]["classification_status"] == "verification_required"
    only = client.get("/designations/review", params={"status": "provisional"}).json()
    assert {i["classification_status"] for i in only["items"]} == {"provisional"}


def test_import_apply_needs_the_explicit_confirmation(client):
    seed = _seed(FULL_STACK)
    assert client.post("/designations/import/apply", json={"seed": seed}).json()["status"] == "error"
    preview = client.post("/designations/import/preview", json={"seed": seed}).json()
    assert preview["accounted_for"] == 6
    applied = client.post("/designations/import/apply", json={"seed": seed, "confirm": "APPLY"}).json()
    assert applied["applied"] == 1


def test_export_and_suggestion(client):
    text = client.get("/designations/export.csv").text.lstrip("﻿")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0][:6] == ["Record ID", "Name", "Stage", "Service", "Technology (as entered)", "Technical Designation"]
    assert len(rows) == 7
    suggestion = client.post("/designations/suggest", json={"skills": "Java, Spring Boot, React"}).json()
    assert suggestion["designation_id"] == "java_full_stack_developer"


@pytest.mark.parametrize("method, path", [
    ("get", "/designations/taxonomy"),
    ("get", "/designations/summary"),
    ("get", "/designations/review"),
    ("get", "/designations/export.csv"),
    ("get", "/candidates/c-1/classification"),
    ("put", "/candidates/c-1/classification"),
    ("post", "/candidates/c-1/classification/verify"),
    ("post", "/designations/import/preview"),
    ("post", "/designations/import/apply"),
])
def test_the_real_app_refuses_every_designation_route_without_sign_in(monkeypatch, method, path):
    """Names, technologies and classifications are behind the dashboard sign-in."""
    pytest.importorskip("fcntl")  # main imports POSIX-only modules
    import main

    monkeypatch.setenv("DASHBOARD_PASSWORD", "synthetic-test-only")
    client = TestClient(main.app)
    response = getattr(client, method)(path, **({} if method == "get" else {"json": {"confirm": "APPLY"}}))
    assert response.status_code == 401


def test_a_designation_without_a_reviewed_stack_claims_no_extra_technology(store):
    """Review of 14 Dec 2026: a stack is what the evidence shows, never the
    designation's usual combination filled in."""
    cc.set_classification("c-fullstack", designation_id="java_full_stack_developer",
                          status="provisional", by="Owner")
    cc.set_classification("c-sf-a", designation_id="salesforce_professional",
                          status="verification_required", by="Owner")
    cc.set_classification("c-blank", designation_id="servicenow_developer",
                          status="provisional", by="Owner")
    rows = listed()
    assert rows["c-fullstack"]["technology_stack"] == "Java full stack (frameworks not recorded)"
    assert rows["c-sf-a"]["technology_stack"] == "Salesforce (skills not recorded)"
    assert rows["c-blank"]["technology_stack"] == "ServiceNow (modules not recorded)"


def test_a_target_designation_is_recorded_shown_and_never_verified(store):
    saved = cc.set_classification("c-azure", designation_id="sap_abap_developer", stack_id="not_recorded",
                                  status="provisional", basis="target", by="Owner")
    assert saved["basis"] == "target"
    row = listed()["c-azure"]
    assert row["designation"] == "SAP ABAP Developer"
    assert row["designation_basis"] == "target"
    assert row["designation_display"] == "SAP ABAP Developer (target role)"
    assert row["technology_stack"] == "Not recorded"
    with pytest.raises(cc.ClassificationError, match="target"):
        cc.set_classification("c-azure", designation_id="sap_abap_developer", status="verified",
                              basis="target", evidence={"source": "resume"}, by="Owner")
    with pytest.raises(cc.ClassificationError, match="target"):
        cc.verify("c-azure", by="Owner", resume_id="r-1")
    with pytest.raises(cc.ClassificationError, match="basis"):
        cc.set_classification("c-azure", designation_id="sap_abap_developer", status="provisional",
                              basis="hoped-for", by="Owner")
    # An experience designation reads as before, and the summary counts the target.
    assert listed()["c-react-1"]["designation_basis"] == "experience"
    abap = next(d for d in cc.summary(list(listed().values()))["by_designation"] if d["id"] == "sap_abap_developer")
    assert abap["target_people"] == 1


def test_an_import_carries_the_target_basis_and_a_rerun_changes_nothing(store):
    rows = list(listed().values())
    seed = {"entries": [{"candidate_ids": ["c-azure"], "designation_id": "sap_abap_developer",
                         "stack_id": "not_recorded", "status": "provisional", "basis": "target"}]}
    preview = cc.import_preview(seed, rows)
    change = next(c for c in preview["changes"] if c["candidate_id"] == "c-azure")
    assert change["action"] == "create" and change["after"]["basis"] == "target"
    cc.import_apply(seed, rows, by="Owner")
    assert listed()["c-azure"]["designation_display"] == "SAP ABAP Developer (target role)"
    assert cc.import_preview(seed, rows)["actions"] == {"unchanged": len(rows)}
    refused = cc.import_preview({"entries": [dict(seed["entries"][0], status="verified",
                                                  evidence={"source": "resume"})]}, rows)
    assert refused["problems"] and "target" in refused["problems"][0]["problem"]


def test_a_verified_classification_never_uses_a_placeholder_stack(store):
    """Review of 14 Dec 2026: a verified ServiceNow record read "ServiceNow
    (modules not recorded)" while its skills listed the modules."""
    with pytest.raises(cc.ClassificationError, match="placeholder"):
        cc.set_classification("c-blank", designation_id="servicenow_developer", status="verified",
                              evidence={"source": "resume"}, by="Owner")
    saved = cc.set_classification("c-blank", designation_id="servicenow_developer",
                                  stack_id="servicenow_itsm_itom_cmdb", status="verified",
                                  evidence={"source": "resume"}, by="Owner")
    assert saved["status"] == "verified"
    assert listed()["c-blank"]["technology_stack"] == "ServiceNow ITSM + ITOM + CMDB"
    # "Verify as shown" on a provisional record with a placeholder stack is refused too.
    cc.set_classification("c-sf-a", designation_id="salesforce_developer", status="provisional", by="Owner")
    with pytest.raises(cc.ClassificationError, match="placeholder"):
        cc.verify("c-sf-a", by="Owner")
    assert t.stack_label("selenium") == "Selenium (language not recorded)"

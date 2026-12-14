"""A profile candidate's interview slots show the candidate's classification.

Review of 14 Dec 2026: a profile candidate's interview slots are separate
stored rows, and the Candidates page lists the newest. The approved
classifications were recorded on the rows listed then, so the person's other
slot rows -- what Bookings Analytics and Daily Ops count -- read their own
free-text technology instead: 67 bookings of verified candidates showed as
Unclassified, and 177 bookings disagreed with their candidate. Every slot row
of one profile candidate now shows that candidate's classification; round-wise
records stay their own, and nothing is merged or written to a row.

Synthetic data only: the repository is public.
"""

import time

import pytest

from features import candidate_classification as cc
from features import candidate_store as cs


def _slot(cid, name, technology, phone, date, **extra):
    return {
        "id": cid, "name": name, "technology": technology, "phone": phone, "stage": "in_progress",
        "task": "in_progress", "reference": "Test Handler", "payment": 0, "service_type": "profile_service",
        "date": date, "time": "10:00", "time_end": "11:00", "slot_confirmed": True,
        "interview_round": "L1", "interview_attendee": "Bhavana", "updated_at": f"{date}T10:00:00", **extra,
    }


ROWS = [
    # One profile candidate, three interview slots, each with whatever technology the invite named.
    _slot("p-1", "Gita Example", "GoogleCloudPlatform(GCP)", "9000000201", "2026-11-01"),
    _slot("p-2", "Gita Example", "Java", "9000000201", "2026-11-05"),
    _slot("p-3", "Gita Example", "Python", "+91 90000 00201", "2026-11-09"),
    # Another person: nothing stored, so their own technology field is read.
    _slot("q-1", "Hema Example", "React JS", "9000000202", "2026-11-02"),
    # Round-wise records are each their own: one never borrows another's.
    _slot("r-1", "Indu Example", "Azure", "9000000203", "2026-11-03", service_type="round_wise"),
    _slot("r-2", "Indu Example", "Azure", "9000000203", "2026-11-04", service_type="round_wise"),
]


@pytest.fixture
def store(monkeypatch, tmp_path):
    rows = [dict(r) for r in ROWS]
    data = {"candidates": rows}
    monkeypatch.setattr(cs, "_load", lambda force=False: data)

    def no_save(*_a, **_k):
        raise AssertionError("the candidate store must never be written by a classification")

    monkeypatch.setattr(cs, "_save", no_save)
    monkeypatch.setattr(cc, "_use_postgres", lambda: False)
    cc.set_file_for_tests(str(tmp_path / "classifications.json"))
    from features import test_record_exclusions
    test_record_exclusions.set_for_tests([])
    yield data
    cc.set_file_for_tests(None)
    test_record_exclusions.set_for_tests(None)


def computed(store):
    return {r["id"]: cs._with_computed(r) for r in store["candidates"]}


def test_every_slot_of_a_profile_candidate_shows_the_candidate_classification(store):
    # Recorded on the row the Candidates page listed at the time (not the newest now).
    cc.set_classification("p-2", designation_id="gcp_data_engineer", stack_id="gcp_data",
                          secondary_skills=["Dataproc"], status="verified",
                          evidence={"source": "resume"}, by="Owner")
    rows = computed(store)
    for cid in ("p-1", "p-2", "p-3"):
        assert rows[cid]["designation_id"] == "gcp_data_engineer", cid
        assert rows[cid]["classification_status"] == "verified", cid
        assert rows[cid]["technology_stack"] == "GCP BigQuery + Dataflow", cid
    # Each keeps exactly the technology it was booked with.
    assert [rows[c]["technology"] for c in ("p-1", "p-2", "p-3")] == ["GoogleCloudPlatform(GCP)", "Java", "Python"]
    # The Candidates page lists the newest slot, which carries no record of its own.
    listed = {r["id"]: r for r in cs.list_candidates(stage="all", month="all")}
    assert "p-3" in listed and "p-2" not in listed
    assert listed["p-3"]["designation_id"] == "gcp_data_engineer"
    assert listed["p-3"]["classification_status"] == "verified"
    # Nothing was copied: only the one record exists.
    assert set(cc.stored_all()) == {"p-2"}


def test_other_people_and_round_wise_records_keep_their_own(store):
    cc.set_classification("p-2", designation_id="gcp_data_engineer", stack_id="gcp_data",
                          status="verified", evidence={"source": "resume"}, by="Owner")
    cc.set_classification("r-1", designation_id="azure_data_engineer", status="provisional", by="Owner")
    rows = computed(store)
    assert rows["q-1"]["designation_id"] == "react_js_developer"
    assert rows["q-1"]["classification_source"] == "technology_field"
    assert rows["r-1"]["designation_id"] == "azure_data_engineer"
    # "Azure" alone names no designation: the other round-wise record does not borrow r-1's.
    assert rows["r-2"]["designation_id"] == "unclassified"


def test_the_latest_decision_for_the_person_is_the_one_shown(store):
    cc.set_classification("p-1", designation_id="data_analyst", status="provisional", by="Owner")
    time.sleep(0.05)  # Windows' clock ticks every ~15 ms; the two decisions must not share a timestamp.
    cc.set_classification("p-3", designation_id="gcp_data_engineer", stack_id="gcp_data",
                          status="verified", evidence={"source": "resume"}, by="Owner")
    rows = computed(store)
    # p-1 keeps its own record; p-2, which has none, shows the latest one.
    assert rows["p-1"]["designation_id"] == "data_analyst"
    assert rows["p-2"]["designation_id"] == "gcp_data_engineer"


def test_bookings_analytics_and_daily_ops_count_the_candidate_designation(store):
    cc.set_classification("p-2", designation_id="gcp_data_engineer", stack_id="gcp_data",
                          status="verified", evidence={"source": "resume"}, by="Owner")
    # The real entry point the Analytics and Daily Ops routes call.
    result = cs.interview_monitor("2026-10-01", "2026-12-31")
    by_id = {r["id"]: r for r in result["interviews"]}
    assert {by_id[c]["designation_id"] for c in ("p-1", "p-2", "p-3")} == {"gcp_data_engineer"}
    narrowed = cs.interview_monitor("2026-10-01", "2026-12-31", filter_designation=["gcp_data_engineer"])
    assert {r["id"] for r in narrowed["interviews"]} == {"p-1", "p-2", "p-3"}

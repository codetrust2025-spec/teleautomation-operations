"""Deleting a payment proof whose screenshot is gone (owner, 7 Dec 2026).

A candidate paid ₹10,000 of ₹20,000: one verified proof with its screenshot
stored, and an older upload (26 May) that was never reviewed and whose image
was lost in the 25 Aug server move. That older record lives in the row's legacy
`proofs` list. The editor lists it; its delete (×) answered "Proof not found",
because the delete looked in `payment_proofs` only.

Wanted, for every candidate: the record goes, from every row that carries a
copy, and stays gone after a refresh; the counts follow at once; the verified
payment and every figure derived from it stay exactly as they were; the
deletion is written to an audit log with the original record whole.

Every test drives the real route, `candidates_delete_proof`.
"""
import asyncio
import copy
import json
import os

import pytest
from starlette.requests import Request

from features import candidate_store
from features.candidate_attachments import AttachmentType

PHONE = "9000000917"
NAME = "Ravi Testcandidate"


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(candidate_store, "_FILE", str(tmp_path / "candidates.json"))
    monkeypatch.setattr(candidate_store, "PROOFS_DIR", str(tmp_path / "proofs"))
    monkeypatch.setenv("PAYMENT_RECALCULATION_AUDIT_FILE", str(tmp_path / "recalc.json"))
    monkeypatch.setenv("PAYMENT_PROOF_DELETION_AUDIT_FILE", str(tmp_path / "deletions.json"))
    monkeypatch.setenv("PAYMENT_VERIFICATION_LEDGER_FILE", str(tmp_path / "ledger.json"))
    monkeypatch.setattr(candidate_store, "_load_cache", None)
    monkeypatch.setattr(candidate_store, "_load_cache_at", 0.0)
    return candidate_store


def verified(pid, owner, amount, utr):
    return {
        "id": pid, "candidate_id": owner, "attachment_type": "payment_proof",
        "filename": f"{pid}.png", "original_name": "gpay.png", "mime_type": "image/png",
        "uploaded_at": "2026-10-02T20:21:06+00:00",
        "url": f"/candidates/{owner}/attachments/payment_proof/{pid}",
        "verification_state": "VERIFIED_COMPANY_PAYMENT", "verified_amount": amount,
        "utr_number": utr, "sha256": f"sha-{pid}",
    }


def legacy_lost(pid, owner):
    # As the pre-typed uploads were stored: no type, no reading, no state.
    return {
        "id": pid, "filename": f"{pid}.jpg", "original_name": "WhatsApp Image.jpg",
        "mime_type": "image/jpeg", "size": 81234, "note": "",
        "uploaded_at": "2026-05-26T11:53:06+00:00",
        "url": f"/candidates/{owner}/proofs/{pid}",
    }


def add_row(store, row_id, *, payment_proofs=(), proofs=(), payment=10000,
            controlled=True, date="2026-10-02", phone=PHONE):
    data = store._load(force=True)
    data.setdefault("candidates", []).append({
        "id": row_id, "name": NAME, "phone": phone, "stage": "in_progress",
        "technology": "Java", "reference": "Karthik",
        "service_type": "profile_service", "expected_payment": 20000,
        "payment": payment, "payment_proof_controlled": controlled,
        "payment_proofs": [dict(p) for p in payment_proofs],
        "proofs": [dict(p) for p in proofs], "date": date,
        "created_at": f"{date}T00:00:00+00:00", "updated_at": f"{date}T00:00:00+00:00",
    })
    store._save(data)


def store_file(store, owner, proof):
    folder = store._attachment_dir(owner, AttachmentType.PAYMENT_PROOF)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, proof["filename"])
    with open(path, "wb") as handle:
        handle.write(b"screenshot")
    return path


def request(view=""):
    query = f"view={view}".encode() if view else b""
    return Request({"type": "http", "method": "DELETE", "path": "/", "headers": [], "query_string": query})


def delete(cid, pid, view=""):
    from api.routers import candidates as route

    return asyncio.run(route.candidates_delete_proof(cid, pid, request(view)))


def shown_ids(candidate):
    from features.candidate_attachments import partition_candidate_attachments

    return sorted(str(p["id"]) for p in partition_candidate_attachments(candidate)["payment_proofs"])


def money(candidate):
    keys = ("payment", "verified_received", "verified_proof_total", "verified_proof_count",
            "balance_due", "expected_minimum", "above_minimum", "payment_status",
            "referral_commission", "company_revenue")
    return {key: candidate.get(key) for key in keys}


def raw_rows(store):
    return copy.deepcopy(store._load(force=True)["candidates"])


def deletion_log(tmp_path):
    path = tmp_path / "deletions.json"
    return json.loads(path.read_text(encoding="utf-8"))["entries"] if path.exists() else []


def recalculations(tmp_path):
    path = tmp_path / "recalc.json"
    return json.loads(path.read_text(encoding="utf-8"))["entries"] if path.exists() else []


PAID = verified("paid10k", "row1", 10000, "529812345678")
LOST = legacy_lost("lost0526", "row1")


@pytest.fixture()
def paid_and_lost(store):
    """₹10,000 of ₹20,000 paid: one verified proof, one lost unreviewed record."""
    add_row(store, "row1", payment_proofs=[PAID], proofs=[LOST])
    store_file(store, "row1", PAID)
    return store


# --- the reported case ---------------------------------------------------------

def test_before_the_delete_the_editor_shows_both_records(paid_and_lost):
    shown = paid_and_lost.get_candidate_detail("row1")
    assert shown_ids(shown) == ["lost0526", "paid10k"]
    assert shown["proof_count"] == 2 and shown["verified_proof_count"] == 1
    assert (shown["payment"], shown["balance_due"], shown["expected_minimum"]) == (10000, 10000, 20000)


def test_the_lost_record_is_deleted_and_the_counts_follow_at_once(paid_and_lost):
    result = delete("row1", "lost0526", view="row1")

    assert result["status"] == "ok", result
    assert shown_ids(result["candidate"]) == ["paid10k"]
    summary = result["payment_summary"]
    assert summary["proof_count"] == 1
    assert summary["verified_proof_count"] == 1
    assert summary["expected_amount"] == 20000
    assert summary["received_total"] == 10000
    assert summary["outstanding_amount"] == 10000
    assert result["deleted"]["screenshot_available"] is False
    assert result["deleted"]["financially_unchanged"] is True


def test_the_deletion_persists_on_a_fresh_read(paid_and_lost):
    delete("row1", "lost0526", view="row1")

    paid_and_lost._load_cache = None
    fresh = paid_and_lost.get_candidate_detail("row1")
    assert shown_ids(fresh) == ["paid10k"]
    assert fresh["proof_count"] == 1
    listed = next(r for r in paid_and_lost.list_candidates(month="all") if r["name"] == NAME)
    assert listed["proof_count"] == 1 and listed["verified_proof_count"] == 1
    stored = paid_and_lost._load(force=True)["candidates"][0]
    assert stored["proofs"] == []


def test_the_verified_payment_and_every_figure_from_it_stay_exactly_as_they_were(paid_and_lost, tmp_path):
    before_row = raw_rows(paid_and_lost)[0]
    before = money(paid_and_lost.get_candidate_detail("row1"))

    delete("row1", "lost0526", view="row1")

    after_row = raw_rows(paid_and_lost)[0]
    assert money(paid_and_lost.get_candidate_detail("row1")) == before
    assert after_row["payment_proofs"] == before_row["payment_proofs"], "the verified proof is untouched"
    assert after_row["payment"] == before_row["payment"] == 10000
    assert after_row["payment_proof_controlled"] is True
    assert recalculations(tmp_path) == [], "no received-total recalculation was run"


def test_the_deletion_is_audited_with_the_original_record_whole(paid_and_lost, tmp_path):
    result = delete("row1", "lost0526", view="row1")

    [entry] = deletion_log(tmp_path)
    assert entry["outcome"] == "deleted"
    assert entry["entry_id"] == result["deleted"]["audit_entry_id"]
    assert entry["proof_id"] == "lost0526"
    assert entry["screenshot_available"] is False
    assert entry["copies"] == [{"row_id": "row1", "field": "proofs", "record": LOST}]
    assert entry["verified_figures"]["candidate"]["before"] == {"verified_total": 10000, "verified_count": 1}
    assert entry["verified_figures"]["candidate"]["after"] == {"verified_total": 10000, "verified_count": 1}
    assert entry["reviewer"] and entry["recorded_at"]


def test_an_unreadable_deletion_log_is_kept_aside_not_written_over(paid_and_lost, tmp_path):
    log = tmp_path / "deletions.json"
    log.write_text('{"entries": [{"proof_id": "earlier"', encoding="utf-8")

    delete("row1", "lost0526", view="row1")

    [kept] = list(tmp_path.glob("deletions.json.unreadable-*"))
    assert kept.read_text(encoding="utf-8") == '{"entries": [{"proof_id": "earlier"'
    assert [e["proof_id"] for e in deletion_log(tmp_path)] == ["lost0526"]


def test_deleting_it_again_answers_not_found_and_changes_nothing(paid_and_lost):
    delete("row1", "lost0526", view="row1")
    rows = raw_rows(paid_and_lost)

    again = delete("row1", "lost0526", view="row1")

    assert again["status"] == "error" and again["message"] == "Proof not found"
    assert raw_rows(paid_and_lost) == rows


# --- the same record on several rows of one candidate -------------------------

def test_every_copy_on_the_candidates_slot_rows_goes(store):
    unread = {**verified("unread", "slot1", 20000, "611122223333"),
              "verification_state": "UNKNOWN_RECEIVER"}
    add_row(store, "slot1", payment_proofs=[PAID, unread], date="2026-10-02")
    add_row(store, "slot2", payment_proofs=[unread], date="2026-10-20")
    store_file(store, "slot1", PAID)

    result = delete("slot1", "unread", view="slot2")

    assert result["status"] == "ok", result
    assert sorted(result["deleted"]["rows"]) == ["slot1", "slot2"]
    for row in raw_rows(store):
        assert "unread" not in [p["id"] for p in row["payment_proofs"]]
    assert shown_ids(store.get_candidate_detail("slot2")) == ["paid10k"]
    assert result["payment_summary"]["proof_count"] == 1


def test_a_copy_whose_owner_row_is_gone_is_deleted_through_the_row_on_screen(store):
    add_row(store, "row1", payment_proofs=[PAID], proofs=[{**LOST, "candidate_id": "removed-row"}])
    store_file(store, "row1", PAID)

    result = delete("removed-row", "lost0526", view="row1")

    assert result["status"] == "ok", result
    assert shown_ids(store.get_candidate_detail("row1")) == ["paid10k"]


# --- verified payments are never removed by deleting a record ------------------

def test_a_verified_payment_whose_screenshot_is_gone_is_kept(store, tmp_path):
    sole = verified("sole20k", "row1", 20000, "700011112222")
    add_row(store, "row1", payment_proofs=[sole], payment=20000)
    rows = raw_rows(store)
    before = money(store.get_candidate_detail("row1"))

    result = delete("row1", "sole20k", view="row1")

    assert result["status"] == "error"
    assert result["reason"] == "verified_payment_evidence"
    assert "₹20,000" in result["message"]
    assert raw_rows(store) == rows, "nothing stored changed"
    assert money(store.get_candidate_detail("row1")) == before
    [entry] = deletion_log(tmp_path)
    assert entry["outcome"] == "refused" and entry["copies"][0]["record"] == sole


def test_a_lost_second_upload_of_a_verified_payment_may_go(store):
    original = verified("first", "row1", 20000, "700011112222")
    again = {**verified("again", "row1", 20000, "700011112222"), "sha256": "sha-again"}
    add_row(store, "row1", payment_proofs=[original, again], payment=20000)
    store_file(store, "row1", original)
    before = money(store.get_candidate_detail("row1"))

    result = delete("row1", "again", view="row1")

    assert result["status"] == "ok", result
    assert money(store.get_candidate_detail("row1")) == before
    assert before["verified_proof_total"] == 20000


# --- a proof whose screenshot is stored is deleted as before ------------------

def test_a_stored_screenshot_still_recalculates_and_its_file_is_set_aside_not_erased(store, tmp_path):
    second = verified("second", "row1", 5000, "811122223333")
    add_row(store, "row1", payment_proofs=[PAID, second], payment=15000)
    store_file(store, "row1", PAID)
    path = store_file(store, "row1", second)

    result = delete("row1", "second", view="row1")

    assert result["status"] == "ok", result
    assert result["payment_summary"]["received_total"] == 10000
    assert not os.path.exists(path)
    kept = os.path.join(os.path.dirname(path), candidate_store.DELETED_PROOF_DIR, "second.png")
    assert os.path.isfile(kept), "the image is moved aside, never erased"
    outcomes = [e["outcome"] for e in deletion_log(tmp_path)]
    assert outcomes == ["deleted", "file_set_aside"]

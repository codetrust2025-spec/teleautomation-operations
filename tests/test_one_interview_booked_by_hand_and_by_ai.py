"""One interview, booked by AI and then by hand, is one booking (11 Dec 2026).

In production one L1 interview at 12:00-12:30 stood twice: the AI booking from
the invitation, marked Attended -- Good, and a hand booking of it, still
Pending. The hand booking spelt the company "HEXWARE"; the invitation said
"Hexaware Technologies". The shared booking rule (`same_interview`) read two
named companies that differ as two interviews, so every booking path let the
second one through and the screens never flagged the pair.

Two gaps, both closed here and driven through the real routes and store:

* a company typed with a slip is the same company ("HEXWARE" / "Hexaware");
* the same full name, with no phone or email saying otherwise, is the same
  person when the interview itself agrees (same end time, company or invite),
  so two rows of one person that no phone links are still compared.

Genuinely different interviews at the same hour -- another company, round,
end time, calendar event, or another person's number -- still book.

And the stored pair is reconciled by the approval-gated tool into one
canonical booking, with a backup first and nothing deleted. Names invented.
"""
from __future__ import annotations

import importlib.util
import json
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers.candidates import router as candidates_router
from core.public_slot_api import install_public_slot_routes
from features import candidate_store as cs
from features import pending_slot_payment as pending

NAME = "Synthetic Candidate Two"
PHONE = "9000000456"
DAY = "2099-12-11"
INVITE_COMPANY = "Hexaware Technologies"
HAND_COMPANY = "HEXWARE"


@pytest.fixture(autouse=True)
def _far_dates_bookable(monkeypatch):
    monkeypatch.setattr(cs, "INTERVIEW_DATE_MAX_DAYS_AHEAD", 10 ** 6)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(cs, "_FILE", str(tmp_path / "candidates.json"))
    monkeypatch.setattr(cs, "PROOFS_DIR", str(tmp_path / "candidate-proofs"))
    monkeypatch.setattr(cs, "_load_cache", None)
    monkeypatch.setattr(cs, "_load_cache_at", 0.0)
    monkeypatch.setattr(pending, "PENDING_PAYMENT_DIR", str(tmp_path / "pending"))
    monkeypatch.setattr(pending, "PENDING_PAYMENT_INDEX", str(tmp_path / "pending" / "index.json"))
    monkeypatch.setattr("core.db.connection.use_postgres", lambda: False)
    monkeypatch.setattr("features.payment_proof_validator.validate_interview_invite", lambda *_a, **_k: (True, ""))
    app = FastAPI()
    install_public_slot_routes(app)
    app.include_router(candidates_router)
    return TestClient(app)


def _profile(**extra) -> dict:
    return cs.create_candidate({
        "name": NAME, "phone": PHONE, "service_type": "profile_service", "technology": "Selenium WebDriver",
        "reference": "Owner", "stage": "in_progress", "payment": 20000, "expected_payment": 20000, **extra,
    })


def _ai_booking(person_id: str, **kw) -> dict:
    """What the AI mail path writes: `assign_interview_slot` with the invite's identity."""
    args = dict(candidate_id=person_id, date=DAY, time="12:00", time_end="12:30",
                interview_company=INVITE_COMPANY, interview_calendar_uid="evt-hexaware-l1",
                interview_source_message_id="msg-invite-1", interview_booking_source="ai_auto_booked",
                notes="Automatically booked from validated interview email (AI Mail Monitoring).")
    args.update(kw)
    return cs.assign_interview_slot(**args)


def _form(client, *, key, company=HAND_COMPANY, round_="L1", time_="12:00 PM", end="12:30 PM",
          invite=b"hand-screenshot", name=NAME):
    return client.post(
        "/bookings/confirm",
        data={"name": name, "service_type": "profile_service", "interview_round": round_, "company": company,
              "date": DAY, "time": time_, "time_end": end, "idempotency_key": key},
        files={"file": ("invite.png", invite, "image/png")},
    ).json()


def _daily_ops(client, candidate_id, *, round_="L1", time_="12:00", end="12:30"):
    return client.post("/candidates/interviews/slots", json={
        "candidate_id": candidate_id, "date": DAY, "time": time_, "time_end": end, "interview_round": round_,
    }).json()


def _standing() -> list[dict]:
    return [r for r in cs._load(force=True)["candidates"] if cs.slot_still_stands(r) and str(r.get("date"))[:10] == DAY]


def _attended_good(row_id: str) -> None:
    cs.set_interview_attendance(row_id, status="attended", remark="Good", by="test", allow_future=True)


# ── the rule: a misspelt company is the same company ─────────────────────────

@pytest.mark.parametrize("a, b, differ", [
    ("HEXWARE", "Hexaware Technologies", False),        # the reported pair
    ("Hexaware", "Hexaware Technologies Ltd", False),
    ("Accenure", "Accenture", False),
    ("Cognizant", "Cognizant Technology Solutions", False),
    ("Hexaware", "Hexagon", True),                      # two companies stay two
    ("Infosys", "Wipro", True),
    ("TCS", "TCL", True),                               # short names are never guessed alike
    ("Tech Mahindra", "Tata Consultancy", True),
    ("", "Hexaware", False),                            # a blank never separates
])
def test_company_spelling(a, b, differ):
    assert cs._companies_differ(a, b) is differ
    assert cs._companies_differ(b, a) is differ


# ── the reported scenario, on every path ─────────────────────────────────────

def test_the_reported_pair_cannot_be_booked_again_by_hand_on_the_form(client):
    person = _profile()
    ai = _ai_booking(person["id"])
    _attended_good(ai["id"])

    hand = _form(client, key="hand-1")

    assert hand["status"] == "ok" and hand["already_booked"] is True
    assert hand["candidate"]["id"] == ai["id"]
    assert len(_standing()) == 1
    assert cs.get_candidate(ai["id"])["interview_attendance_status"] == "attended"


def test_the_reported_pair_cannot_be_booked_again_from_daily_ops(client):
    person = _profile()
    ai = _ai_booking(person["id"])
    _attended_good(ai["id"])

    again = _daily_ops(client, person["id"])

    assert again["already_booked"] is True and again["candidate"]["id"] == ai["id"]
    assert len(_standing()) == 1


def test_an_invite_after_the_hand_booking_with_a_misspelt_company_is_that_booking(client):
    person = _profile()
    hand = _form(client, key="hand-first")
    assert hand["status"] == "ok" and not hand.get("already_booked")

    with pytest.raises(cs.DuplicateBookingError) as refused:
        _ai_booking(person["id"])
    assert refused.value.existing["id"] == hand["candidate"]["id"]
    assert len(_standing()) == 1


def test_a_reminder_of_the_same_invitation_is_the_same_booking(client):
    person = _profile()
    ai = _ai_booking(person["id"])
    with pytest.raises(cs.DuplicateBookingError) as refused:
        _ai_booking(person["id"], interview_source_message_id="msg-reminder-2", interview_company="Hexaware")
    assert refused.value.existing["id"] == ai["id"]


def test_a_second_record_of_the_same_person_without_a_phone_is_still_that_person(client):
    person = _profile()
    ai = _ai_booking(person["id"])
    _attended_good(ai["id"])
    # Another stored row of the same full name that no phone or identity link joins.
    other = cs.create_candidate({"name": NAME, "service_type": "round_wise", "technology": "Selenium WebDriver",
                                 "stage": "in_progress"})

    again = _daily_ops(client, other["id"])

    assert again["already_booked"] is True and again["candidate"]["id"] == ai["id"]
    assert len(_standing()) == 1


def test_moving_another_booking_onto_the_reported_interview_is_refused(client):
    person = _profile()
    ai = _ai_booking(person["id"])
    later = _daily_ops(client, person["id"], time_="17:00", end="17:30")["candidate"]

    onto_it = client.patch(f"/candidates/interviews/slots/{later['id']}", json={
        "date": DAY, "time": "12:00", "time_end": "12:30", "interview_round": "L1",
        "technology": "Selenium WebDriver", "interview_company": HAND_COMPANY,
    }).json()

    assert onto_it["status"] == "error" and "already holds this interview" in onto_it["message"]
    assert cs.get_candidate(later["id"])["time"] == "17:00"
    assert cs.get_candidate(ai["id"])["time"] == "12:00"


def test_the_form_and_daily_ops_at_the_same_moment_book_once(client, monkeypatch):
    person = _profile()
    real = cs.find_duplicate_booking
    gate = threading.Barrier(2, timeout=5)

    def slow(*a, **k):
        try:
            gate.wait()
        except threading.BrokenBarrierError:
            pass        # the lock held the other request out: it never got here at the same time
        return real(*a, **k)

    monkeypatch.setattr(cs, "find_duplicate_booking", slow)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(_form(client, key="race-form"))),
        threading.Thread(target=lambda: results.append(_daily_ops(client, person["id"]))),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)

    assert len(results) == 2
    assert len(_standing()) == 1


# ── genuinely different interviews at the same hour still book ──────────────

def test_a_different_company_at_the_same_hour_books(client):
    person = _profile()
    _ai_booking(person["id"])
    other = _form(client, key="other-company", company="Hexagon Capability Centre", invite=b"another-invite")
    assert other["status"] == "ok" and not other.get("already_booked")
    assert len(_standing()) == 2


def test_a_different_round_at_the_same_hour_books(client):
    person = _profile()
    _ai_booking(person["id"], interview_round="L1")
    l2 = _form(client, key="l2", round_="L2", invite=b"l2-invite")
    assert l2["status"] == "ok" and not l2.get("already_booked")
    assert len(_standing()) == 2


def test_a_different_calendar_event_at_the_same_hour_books(client):
    person = _profile()
    first = _ai_booking(person["id"])
    second = _ai_booking(person["id"], interview_calendar_uid="evt-other", interview_source_message_id="msg-other")
    assert first["id"] != second["id"]
    assert len(_standing()) == 2


def test_another_person_of_the_same_name_with_another_number_books(client):
    person = _profile()
    _ai_booking(person["id"])
    namesake = cs.create_candidate({"name": NAME, "phone": "9000000999", "service_type": "round_wise",
                                    "technology": "Java", "stage": "in_progress"})
    theirs = _daily_ops(client, namesake["id"])
    assert theirs["status"] == "ok" and not theirs.get("already_booked")
    assert len(_standing()) == 2


def test_a_name_alone_with_nothing_about_the_interview_in_common_is_not_one_person(client):
    person = _profile()
    _ai_booking(person["id"], time_end="13:00")
    namesake = cs.create_candidate({"name": NAME, "service_type": "round_wise", "technology": "Java",
                                    "stage": "in_progress"})
    theirs = _daily_ops(client, namesake["id"], end="12:45")      # another end time, no company to compare
    assert theirs["status"] == "ok" and not theirs.get("already_booked")
    assert len(_standing()) == 2


def test_a_one_word_name_never_links_two_records(client):
    first = cs.create_candidate({"name": "Kumar", "phone": "9000000111", "service_type": "round_wise",
                                 "technology": "Java", "stage": "in_progress"})
    cs.assign_interview_slot(candidate_id=first["id"], date=DAY, time="12:00", time_end="12:30")
    second = cs.create_candidate({"name": "Kumar", "service_type": "round_wise", "technology": "Java",
                                  "stage": "in_progress"})
    theirs = _daily_ops(client, second["id"])
    assert theirs["status"] == "ok" and not theirs.get("already_booked")


# ── the stored pair: flagged, then reconciled into one booking ───────────────

def _stored_pair(tmp_path=None):
    """The production pair as it stands: written past the guard, as it once got past it."""
    person = _profile()
    ai = _ai_booking(person["id"])
    _attended_good(ai["id"])
    hand = cs._duplicate_candidate_slot(
        cs.get_candidate(ai["id"]), date=DAY, time="12:00", time_end="12:30", interview_round="L1",
        interview_company=HAND_COMPANY, interview_booking_source="candidate_booked",
        notes="Booked by hand from the candidate's screenshot.",
    )
    return person, cs.get_candidate(ai["id"]), cs.get_candidate(hand["id"])


def _tool():
    spec = importlib.util.spec_from_file_location(
        "pending_corrections", Path(__file__).resolve().parent.parent / "scripts" / "pending_corrections.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_stored_pair_is_flagged_on_the_screens(client):
    _person, ai, hand = _stored_pair()
    rows = cs.annotate_duplicate_bookings([dict(r) for r in _standing()])
    flagged = {r["id"]: r for r in rows if r.get("duplicate_count")}
    assert set(flagged) == {ai["id"], hand["id"]}
    assert flagged[hand["id"]]["duplicate_of"] == ai["id"]


def test_the_stored_pair_is_reconciled_into_one_booking_with_a_backup_and_nothing_lost(client, tmp_path, capsys):
    _person, ai, hand = _stored_pair()
    screenshot_dir = Path(cs._attachment_dir(hand["id"], cs.AttachmentType.SLOT_SCREENSHOT_PROOF))
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    (screenshot_dir / "hand.png").write_bytes(b"hand-screenshot")
    cs._patch_row_fields(hand["id"], {"slot_screenshot_proofs": [
        {"id": "shot-1", "filename": "hand.png", "sha256": "f" * 64, "uploaded_at": "2099-12-11T07:00:00Z"}]})
    tool = _tool()

    assert tool.main(["--item", "DUP", "--show-ids"]) == 0
    plan = capsys.readouterr().out
    assert "item DUP: 1 change(s)" in plan and hand["id"] in plan and ai["id"] in plan
    assert "GROUP" in plan and "candidate_booked" in plan and "ai_auto_booked" in plan

    assert tool.main(["--item", "DUP", "--apply", "--confirm", "1"]) == 2       # no backup, no write
    assert "needs --backup" in capsys.readouterr().out
    assert not cs.get_candidate(hand["id"]).get("duplicate_of_booking_id")

    backup = tmp_path / "backup" / "before-dup.json"
    assert tool.main(["--item", "DUP", "--apply", "--confirm", "1", "--backup", str(backup)]) == 0
    saved = json.loads(backup.read_text())
    assert {r["id"] for r in saved["candidates"]} >= {ai["id"], hand["id"]}
    assert next(r for r in saved["candidates"] if r["id"] == hand["id"]).get("duplicate_of_booking_id", "") == ""

    kept, copy = cs.get_candidate(ai["id"]), cs.get_candidate(hand["id"])
    # The canonical booking keeps its outcome and feedback, and gains what it lacked.
    assert kept["interview_attendance_status"] == "attended"
    assert kept["interview_attendance_remark"] == "Good"
    assert kept["interview_round"] == "L1"
    assert kept["interview_company"] == INVITE_COMPANY                       # never overwritten
    assert "Booked by hand from the candidate's screenshot." in kept["notes"]
    assert [m["booking_id"] for m in kept["merged_duplicate_bookings"]] == [hand["id"]]
    assert any(s.get("merged_from_booking_id") == hand["id"] for s in kept["slot_screenshot_proofs"])
    assert (Path(cs._attachment_dir(ai["id"], cs.AttachmentType.SLOT_SCREENSHOT_PROOF)) / "hand.png").is_file()
    # The copy is kept whole, names the booking kept, and holds no hour.
    assert copy["duplicate_of_booking_id"] == ai["id"]
    assert copy["interview_company"] == HAND_COMPANY and copy["notes"]
    assert copy["slot_screenshot_proofs"] and (screenshot_dir / "hand.png").is_file()
    assert not cs.slot_still_stands(copy)
    assert len(_standing()) == 1

    capsys.readouterr()
    assert tool.main(["--item", "DUP"]) == 0
    assert "item DUP: 0 change(s)" in capsys.readouterr().out                # done once


def test_after_reconciling_every_counter_counts_the_interview_once(client):
    _person, ai, hand = _stored_pair()
    before = cs.interview_global_summary("2099-12-01", "2099-12-31")
    cs.reconcile_duplicate_booking(ai["id"], hand["id"], by="test")
    after = cs.interview_global_summary("2099-12-01", "2099-12-31")
    monitor = cs.interview_monitor("2099-12-01", "2099-12-31")
    pending_view = cs.interview_monitor("2099-12-01", "2099-12-31", pending_status=True)
    public = cs.public_booked_interview_slots(days=10 ** 5)["slots"]

    def ids(view):
        return {r["id"] for rows in view["interviews"].values() for r in rows} if isinstance(view["interviews"], dict) \
            else {r["id"] for r in view["interviews"]}

    assert before["interviews"]["pending_count"] == 1 and before["interviews"]["attended_count"] == 1
    assert after["interviews"]["pending_count"] == 0 and after["interviews"]["attended_count"] == 1
    assert ids(monitor) == {ai["id"]}
    assert hand["id"] not in ids(pending_view)
    assert all(s["date"] != DAY for s in public)        # the attended one is no longer upcoming; the copy never shows


def test_one_persons_history_explains_the_pair(client, capsys):
    _person, ai, hand = _stored_pair()
    assert _tool().main(["--item", "DUP", "--name", NAME, "--show-ids"]) == 0
    out = capsys.readouterr().out
    person_lines = [line for line in out.splitlines() if line.startswith("PERSON")]
    assert len(person_lines) == 2
    assert any("ai_auto_booked" in line and ai["id"] in line and "attended" in line for line in person_lines)
    assert any("candidate_booked" in line and hand["id"] in line and HAND_COMPANY in line for line in person_lines)
    assert "item DUP: 1 change(s)" in out


def test_a_copy_with_its_own_outcome_is_left_to_the_owner(client, capsys):
    _person, ai, hand = _stored_pair()
    cs.set_interview_attendance(hand["id"], status="not_attended", remark="?", by="test", allow_future=True)
    assert _tool().main(["--item", "DUP"]) == 0
    out = capsys.readouterr().out
    assert "left for your decision" in out and "item DUP: 0 change(s)" in out
    with pytest.raises(cs.DuplicateMergeRefused):
        cs.reconcile_duplicate_booking(ai["id"], hand["id"], by="test")


def test_a_copy_holding_its_own_payment_is_left_to_the_owner(client, capsys):
    _person, ai, hand = _stored_pair()
    cs._patch_row_fields(hand["id"], {"payment_proofs": [{"id": "pay-only-on-copy", "sha256": "a" * 64}]})
    assert _tool().main(["--item", "DUP"]) == 0
    out = capsys.readouterr().out
    assert "holds a payment" in out and "item DUP: 0 change(s)" in out


def test_different_interviews_at_one_time_are_listed_for_review_and_never_merged(client, capsys):
    person = _profile()
    _ai_booking(person["id"])
    cs.assign_interview_slot(candidate_id=person["id"], date=DAY, time="12:00", time_end="12:30",
                             interview_company="Hexagon Capability Centre")
    assert _tool().main(["--item", "DUP"]) == 0
    out = capsys.readouterr().out
    assert "item DUP: 0 change(s)" in out
    assert "REVIEW" in out and "different interview" in out

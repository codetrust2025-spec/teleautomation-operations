"""Ending a salary that kept accruing after someone left, and the all-time balance.

Shape of the case this was written for, on synthetic people: a member is paid
commission and, from September, a monthly salary with no end month. September
is settled in full by a final payout on 30 September, the member is recorded as
having left from October, and the salary keeps accruing October onward.

Covered:
* salary is owed per calendar month, so a month nobody registered a candidate
  in still chains into the next opening balance;
* ``end_salary`` removes only the months after the new end month, backs the
  store up and audits the change before writing, keeps the original on the
  record, and refuses anything other than a pure shortening of the reviewed
  record -- touching no payout, ledger or candidate record;
* the all-time balance equals the running ledger's closing balance, keeps a
  former member's history from before they left, and never turns settled
  history into an amount to recover;
* every salary write -- edit, removal, correction -- is backed up and audited
  in a hash-chained log with a recorded outcome, a damaged store is never
  overwritten, an edit cannot reopen an ended salary, and the audit can be
  verified against the backups and the current records;
* only the payroll administrator can reach the correction or the audit, and
  anyone else sees only their own salary, without its change history.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pytest

from features import candidate_store as cs
from features import handler_salaries
from features import referrer_registry

SALARY = {"monthly_salary": 40_000, "active_from": "2026-09", "active_until": ""}


def _candidate(cid: str, reference: str, month: str, payment: int) -> dict:
    return {
        "id": cid,
        "name": f"Candidate {cid}",
        "reference": reference,
        "date": f"{month}-15",
        "stage": "completed",
        "payment": payment,
        "expected_payment": payment,
        "service_type": "round_wise",
    }


def _expense(eid: str, reference: str, date: str, amount: int) -> dict:
    return {"id": eid, "reference": reference, "amount": amount, "category": "commission",
            "note": "payout", "date": date}


class _December(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)


@pytest.fixture()
def books(tmp_path, monkeypatch):
    """Synthetic books on scratch files; 'now' is 15 Dec 2026."""
    from features import handler_expenses

    files = {
        "expenses": tmp_path / "handler_expenses.json",
        "salaries": tmp_path / "data" / "handler_salaries.json",
        "ledger": tmp_path / "ledger.json",
        "registry": tmp_path / "referrers.json",
        "audit": tmp_path / "data" / "handler_salary_audit.jsonl",
        "backups": tmp_path / "data" / "handler_salary_backups",
    }
    files["salaries"].parent.mkdir()
    monkeypatch.setattr(handler_expenses, "_FILE", str(files["expenses"]))
    monkeypatch.setattr(handler_expenses, "PROOFS_DIR", str(tmp_path / "proofs"))
    monkeypatch.setattr(handler_salaries, "_FILE", str(files["salaries"]))
    monkeypatch.setattr(handler_salaries, "datetime", _December)
    monkeypatch.setattr(
        handler_salaries, "_generic_admin_reference_keys",
        lambda: {"operations admin", "operations_admin"},
    )
    monkeypatch.setenv("HANDLER_SALARY_AUDIT_FILE", str(files["audit"]))
    monkeypatch.setenv("HANDLER_SALARY_BACKUP_DIR", str(files["backups"]))
    monkeypatch.setenv("PAYMENT_VERIFICATION_LEDGER_FILE", str(files["ledger"]))
    monkeypatch.setenv("PAYMENT_RECEIVER_REGISTRY_FILE", str(tmp_path / "accounts.json"))
    monkeypatch.setenv("REFERRER_REGISTRY_FILE", str(files["registry"]))
    (tmp_path / "accounts.json").write_text('{"accounts":[]}', encoding="utf-8")
    files["ledger"].write_text(
        json.dumps({"schema_version": 2, "entries": [], "payments": [],
                    "evidence": [], "entitlements": []}),
        encoding="utf-8",
    )
    files["registry"].write_text(json.dumps({"version": 1, "referrers": [
        {"id": "referrer-sam", "name": "Sam Former", "aliases": [], "is_active": True},
        {"id": "referrer-ana", "name": "Ana Active", "aliases": [], "is_active": True},
    ]}), encoding="utf-8")
    monkeypatch.setattr(referrer_registry, "_dynamic_reference_names", lambda: [])
    monkeypatch.setattr(referrer_registry, "_current_month", lambda: "2026-12")
    referrer_registry.set_referrer_lifecycle(
        "Sam Former", status="INACTIVE", effective_month="2026-10", actor="admin",
    )

    monkeypatch.setattr(cs, "_load", lambda **_: {"candidates": [
        # April: settled before the ledger began.
        _candidate("s-apr", "Sam Former", "2026-04", 20_000),   # 10,000 commission
        _candidate("s-jun", "Sam Former", "2026-06", 40_000),   # 20,000
        _candidate("s-sep", "Sam Former", "2026-09", 15_000),   # 7,500
        _candidate("a-may", "Ana Active", "2026-05", 20_000),   # 10,000, settled
        # Nobody registers a candidate in October.
        _candidate("a-nov", "Ana Active", "2026-11", 10_000),   # 5,000
    ]})
    files["expenses"].write_text(json.dumps({"expenses": [
        _expense("p1", "Sam Former", "2026-08-31", 20_000),
        # Final settlement: September 7,500 + September salary 40,000.
        _expense("p2", "Sam Former", "2026-09-30", 47_500),
        _expense("p3", "Ana Active", "2026-11-30", 2_000),
    ]}), encoding="utf-8")
    files["salaries"].write_text(json.dumps({"salaries": {
        "sam former": {"reference": "Sam Former", **SALARY},
    }}), encoding="utf-8")
    return files


def _row(month: str | None, name: str) -> dict:
    performers = cs.stats(month=month)["top_performers"]
    return next((p for p in performers if p["name"] == name), {})


def _end(**overrides):
    kwargs = dict(
        active_until="2026-09",
        reason="Left from October 2026; September salary already paid in final settlement.",
        actor="operations_admin",
        expected=dict(SALARY),
        now=datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc),
    )
    kwargs.update(overrides)
    return handler_salaries.end_salary("Sam Former", **kwargs)


# ── The accrual before the correction ──────────────────────────────────────

def test_salary_chains_through_a_month_with_no_candidates(books):
    """October had no candidates anywhere; its salary still opens November."""
    assert _row("2026-09", "Sam Former")["net_payable"] == 0
    assert _row("2026-10", "Sam Former")["net_payable"] == 40_000
    assert _row("2026-11", "Sam Former")["prior_salary"] == 80_000  # Sep + Oct
    assert _row("2026-11", "Sam Former")["net_payable"] == 80_000
    assert _row("2026-12", "Sam Former")["net_payable"] == 120_000


def test_all_time_equals_the_current_months_closing_balance(books):
    assert _row(None, "Sam Former")["net_payable"] == _row("2026-12", "Sam Former")["net_payable"]
    assert _row(None, "Ana Active")["net_payable"] == _row("2026-12", "Ana Active")["net_payable"] == 3_000


# ── The correction ─────────────────────────────────────────────────────────

def test_ending_the_salary_removes_only_the_months_after_it(books):
    expenses_before = books["expenses"].read_bytes()
    original = books["salaries"].read_bytes()

    entry = _end()

    assert entry["months_no_longer_counted"] == ["2026-10", "2026-11", "2026-12"]
    assert entry["amount_no_longer_counted"] == 120_000
    assert entry["before"]["active_until"] == "" and entry["after"]["active_until"] == "2026-09"
    assert entry["payouts_or_ledger_changed"] is False
    # Recoverable: the backup is the store exactly as it was.
    assert os.path.basename(entry["backup_file"]) == entry["backup_file"]  # no server path
    assert (books["backups"] / entry["backup_file"]).read_bytes() == original
    assert entry["outcome"] == "APPLIED"
    # Audited before the write, and readable back.
    assert handler_salaries.salary_audit_events("sam former")[0]["id"] == entry["id"]
    # The original stays on the record.
    record = handler_salaries.list_salaries()[0]
    assert record["history"][0]["before"] == {"reference": "Sam Former", **SALARY}
    assert record["history"][0]["audit_id"] == entry["id"]
    # Payouts untouched.
    assert books["expenses"].read_bytes() == expenses_before

    september = _row("2026-09", "Sam Former")
    assert september["salary_total"] == 40_000          # paid month kept
    assert september["paid_out_total"] == 47_500
    assert september["net_payable"] == 0
    for month in ("2026-10", "2026-11", "2026-12"):
        assert _row(month, "Sam Former").get("net_payable", 0) == 0
    assert handler_salaries.salary_owed_by_handler("2027-01") == {}
    assert handler_salaries.salary_owed_by_handler("2026-09")["sam former"]["owed"] == 40_000


def test_all_time_after_the_correction_is_settled_not_a_recovery(books):
    _end()
    sam = _row(None, "Sam Former")
    # History from before leaving is in the all-time view.
    assert sam["commission_total"] == 37_500             # Apr + Jun + Sep
    assert sam["salary_total"] == 40_000                 # September only
    assert sam["paid_out_total"] == 67_500
    assert sam["net_payable"] == 0
    assert sam["carry_forward_receivable"] == 0
    # Earned minus paid is 10,000: April, settled before the ledger. Reported.
    assert sam["settled_before_ledger"] == 10_000

    stats = cs.stats()
    december = cs.stats(month="2026-12")
    assert stats["net_handler_payout"] == december["net_handler_payout"] == 3_000
    assert stats["handler_carry_forward_receivable"] == 0
    assert stats["handler_settled_before_ledger_total"] == 20_000  # Sam April + Ana May


def test_other_members_are_unchanged_by_the_correction(books):
    before = {m: _row(m, "Ana Active").get("net_payable") for m in (None, "2026-11", "2026-12")}
    _end()
    after = {m: _row(m, "Ana Active").get("net_payable") for m in (None, "2026-11", "2026-12")}
    assert before == after


# ── Refusals: nothing changes ──────────────────────────────────────────────

@pytest.mark.parametrize("overrides, message", [
    ({"expected": {**SALARY, "monthly_salary": 35_000}}, "not the one reviewed"),
    ({"active_until": "2026-08"}, "before the salary starts"),
    ({"active_until": "2026-9"}, "YYYY-MM"),
    ({"reason": "wrong"}, "reason"),
])
def test_refused_corrections_change_nothing(books, overrides, message):
    original = books["salaries"].read_bytes()
    with pytest.raises(handler_salaries.SalaryCorrectionError, match=message):
        _end(**overrides)
    assert books["salaries"].read_bytes() == original
    assert not books["audit"].exists()
    assert not books["backups"].exists()


def test_a_correction_cannot_extend_or_repeat(books):
    _end()
    with pytest.raises(handler_salaries.SalaryCorrectionError, match="not the one reviewed"):
        _end()  # the reviewed record no longer matches
    with pytest.raises(handler_salaries.SalaryCorrectionError, match="only ends a salary earlier"):
        _end(active_until="2026-11", expected={**SALARY, "active_until": "2026-09"})


def test_unknown_reference_is_refused(books):
    with pytest.raises(handler_salaries.SalaryCorrectionError, match="No salary record"):
        handler_salaries.end_salary("Nobody", active_until="2026-09", reason="x" * 20,
                                    actor="admin", expected=SALARY)


def test_unwritable_audit_changes_nothing(books):
    original = books["salaries"].read_bytes()
    books["audit"].mkdir(parents=True)  # a directory where the audit file should be
    with pytest.raises(handler_salaries.SalaryAuditUnavailable):
        _end()
    assert books["salaries"].read_bytes() == original


def test_later_salary_edits_keep_the_correction_history(books):
    entry = _end()
    handler_salaries.set_salary("Sam Former", 40_000, "2026-09", "2026-09")
    assert handler_salaries.list_salaries()[0]["history"][0]["audit_id"] == entry["id"]


# ── Audit consistency ──────────────────────────────────────────────────────

def _lines(books) -> list[str]:
    return books["audit"].read_text(encoding="utf-8").splitlines()


def test_every_write_is_audited_in_one_verified_chain(books):
    handler_salaries.set_salary("Ana Active", 30_000, "2026-11", actor="operations_admin")
    _end()
    handler_salaries.delete_salary("Ana Active", actor="operations_admin")

    actions = [json.loads(line)["action"] for line in _lines(books)]
    assert actions == ["SET_SALARY", "APPLIED", "END_SALARY", "APPLIED", "DELETE_SALARY", "APPLIED"]
    events = handler_salaries.salary_audit_events()
    assert [e["action"] for e in events] == ["DELETE_SALARY", "END_SALARY", "SET_SALARY"]
    assert all(e["outcome"] == "APPLIED" and e["backup_sha256"] for e in events)
    assert events[0]["before"]["reference"] == "Ana Active" and events[0]["after"] is None
    result = handler_salaries.verify_salary_audit()
    assert result == {"ok": True, "changes": 3, "problems": [],
                      "references_checked": ["Ana Active", "Sam Former"]}


@pytest.mark.parametrize("damage, problem", [
    ("edit_line", "does not follow the line before it"),
    ("drop_line", "does not follow the line before it"),
    ("edit_backup", "no longer matches its sha256"),
    ("remove_backup", "is missing"),
    ("edit_record", "differs from its last audited change"),
])
def test_verification_reports_any_divergence(books, damage, problem):
    entry = _end()
    lines = _lines(books)
    backup = books["backups"] / entry["backup_file"]
    if damage == "edit_line":
        lines[0] = lines[0].replace("120000", "80000")
        books["audit"].write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif damage == "drop_line":
        books["audit"].write_text(lines[1] + "\n", encoding="utf-8")
    elif damage == "edit_backup":
        backup.write_text("{}", encoding="utf-8")
    elif damage == "remove_backup":
        backup.unlink()
    else:  # a change made to the store outside the audit
        payload = json.loads(books["salaries"].read_text(encoding="utf-8"))
        payload["salaries"]["sam former"]["active_until"] = ""
        books["salaries"].write_text(json.dumps(payload), encoding="utf-8")
    result = handler_salaries.verify_salary_audit()
    assert result["ok"] is False
    assert any(problem in item for item in result["problems"]), result


def test_an_edit_cannot_reopen_an_ended_salary(books):
    entry = _end()
    original = books["salaries"].read_bytes()
    for until in ("", "2026-12"):
        with pytest.raises(handler_salaries.SalaryCorrectionError, match=entry["id"]):
            handler_salaries.set_salary("Sam Former", 40_000, "2026-09", until)
    assert books["salaries"].read_bytes() == original
    assert handler_salaries.salary_owed_by_handler("2026-10") == {}


def test_a_damaged_store_is_never_overwritten(books):
    books["salaries"].write_text("{not json", encoding="utf-8")
    with pytest.raises(handler_salaries.SalaryAuditUnavailable):
        handler_salaries.set_salary("Ana Active", 30_000, "2026-11")
    with pytest.raises(handler_salaries.SalaryAuditUnavailable):
        handler_salaries.delete_salary("Sam Former")
    assert books["salaries"].read_text(encoding="utf-8") == "{not json"


def test_a_failed_store_write_is_audited_as_not_applied(books, monkeypatch):
    original = books["salaries"].read_bytes()

    def disk_full(_rows):
        raise OSError("disk full")

    monkeypatch.setattr(handler_salaries, "_save_records", disk_full)
    with pytest.raises(handler_salaries.SalaryAuditUnavailable, match="could not be written"):
        _end()
    assert books["salaries"].read_bytes() == original
    assert [json.loads(line)["action"] for line in _lines(books)] == ["END_SALARY", "NOT_APPLIED"]
    assert handler_salaries.salary_audit_events()[0]["outcome"] == "NOT_APPLIED"
    assert handler_salaries.verify_salary_audit()["ok"] is True


def test_a_write_that_does_not_land_as_audited_is_put_back(books, monkeypatch):
    original = books["salaries"].read_bytes()
    real_save = handler_salaries._save_records

    def wrong_write(rows):
        real_save([dict(row, monthly_salary=1) for row in rows])

    monkeypatch.setattr(handler_salaries, "_save_records", wrong_write)
    with pytest.raises(handler_salaries.SalaryAuditUnavailable):
        _end()
    assert books["salaries"].read_bytes() == original


@pytest.mark.skipif(os.name == "nt", reason="Windows has no POSIX file modes")
def test_the_audit_and_backups_are_private(books):
    entry = _end()
    assert books["audit"].stat().st_mode & 0o077 == 0
    assert (books["backups"] / entry["backup_file"]).stat().st_mode & 0o077 == 0
    assert books["backups"].stat().st_mode & 0o077 == 0
    assert books["salaries"].stat().st_mode & 0o077 == 0


# ── Who can reach it ───────────────────────────────────────────────────────

@pytest.fixture()
def client(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    from core import dashboard_auth_vps as auth

    monkeypatch.setattr(auth, "_refresh_dashboard_env_from_file", lambda: None)
    monkeypatch.setenv("DASHBOARD_PASSWORD", "test-password")
    monkeypatch.setenv("DASHBOARD_AUTH_SECRET", "test-secret")
    monkeypatch.setenv("DASHBOARD_COOKIE_SECURE", "false")
    test_client = TestClient(main.app)

    def sign_in(username, role, reference=None):
        test_client.cookies.clear()
        test_client.cookies.set(
            auth.SESSION_COOKIE,
            auth.create_session_token(username, role=role, reference=reference),
        )
        return test_client

    return sign_in


def _body():
    return {"active_until": "2026-09", "expected": dict(SALARY),
            "reason": "Left from October 2026; September already settled."}


def test_handlers_cannot_end_a_salary_or_read_its_audit(books, client):
    original = books["salaries"].read_bytes()
    handler = client("sam", "handler", "Sam Former")
    assert handler.post("/handler-salaries/Sam Former/end", json=_body()).status_code == 403
    assert handler.get("/handler-salaries/audit").status_code == 403
    assert books["salaries"].read_bytes() == original


def test_salaries_are_private_to_their_owner(books, client):
    _end()
    handler_salaries.set_salary("Ana Active", 30_000, "2026-11")

    ana = client("ana", "handler", "Ana Active").get("/handler-salaries").json()
    assert [row["reference"] for row in ana["salaries"]] == ["Ana Active"]
    assert list(ana["by_handler"]) == ["ana active"]
    assert ana["total_for_view"] == 30_000 * 2      # Nov + Dec

    nobody = client("viewer", "viewer").get("/handler-salaries").json()
    assert nobody["salaries"] == [] and nobody["by_handler"] == {} and nobody["total_for_view"] == 0

    admin = client("operations_admin", "admin").get("/handler-salaries").json()
    assert {row["reference"] for row in admin["salaries"]} == {"Sam Former", "Ana Active"}
    # Change history (who, why) is only in the audit.
    assert all("history" not in row for row in admin["salaries"] + ana["salaries"])


def test_salary_edits_through_the_route_are_audited_with_the_actor(books, client):
    admin = client("operations_admin", "admin")
    response = admin.post("/handler-salaries", json={
        "reference": "Ana Active", "monthly_salary": 30_000, "active_from": "2026-11",
        "reason": "Joined payroll in November",
    })
    assert response.json() == {"status": "ok", "salary": {
        "reference": "Ana Active", "monthly_salary": 30_000,
        "active_from": "2026-11", "active_until": ""}}
    assert admin.delete("/handler-salaries/Ana Active").json()["status"] == "ok"
    events = handler_salaries.salary_audit_events("Ana Active")
    assert [(e["action"], e["actor"]) for e in events] == [
        ("DELETE_SALARY", "operations_admin"), ("SET_SALARY", "operations_admin")]
    assert events[1]["reason"] == "Joined payroll in November"


def test_the_payroll_admin_ends_a_salary_through_the_route(books, client):
    admin = client("operations_admin", "admin")
    stale = admin.post("/handler-salaries/Sam Former/end",
                       json={**_body(), "expected": {**SALARY, "active_until": "2026-12"}})
    assert stale.status_code == 400
    response = admin.post("/handler-salaries/Sam Former/end", json=_body())
    assert response.status_code == 200, response.text
    audit = response.json()["audit"]
    assert audit["actor"] == "operations_admin"
    assert audit["amount_no_longer_counted"] == 120_000
    assert (books["backups"] / audit["backup_file"]).exists()
    body = admin.get("/handler-salaries/audit", params={"reference": "Sam Former"}).json()
    assert [e["id"] for e in body["events"]] == [audit["id"]]
    assert body["events"][0]["outcome"] == "APPLIED"
    assert body["verification"]["ok"] is True, body["verification"]

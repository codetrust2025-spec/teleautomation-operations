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
* only the payroll administrator can reach the correction.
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
    assert open(entry["backup_file"], "rb").read() == original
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
    assert os.path.exists(audit["backup_file"])
    events = admin.get("/handler-salaries/audit", params={"reference": "Sam Former"}).json()["events"]
    assert [e["id"] for e in events] == [audit["id"]]

"""Team management on the Attendance page: synthetic members only.

Every store is a real one pointed at a temporary directory: the handler login
store and its Data Room mirror, the referrer registry, the salary store and the
team audit log. Requests go through the real FastAPI app and its session
cookies, so the permission checks tested are the ones production runs.

What is pinned:
  - former members leave current views by default, never their history;
  - offboarding records a confirmed last working day, switches sign-in off
    without deleting it, ends live sessions, and changes no financial record;
  - outstanding balances and salary still counted after leaving are shown,
    never hidden or recalculated;
  - reactivation restores membership, and sign-in only when asked;
  - only the payroll administrator can do any of it;
  - duplicates are refused, and the global attendance shutdown is read, never
    changed.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from core import dashboard_auth_vps as auth
from features import candidate_store
from features import data_room_credentials_store as creds
from features import handler_salaries
from features import referrer_registry
from features import team_membership as team


ADMIN = "operations_admin"


@pytest.fixture
def stores(monkeypatch, tmp_path):
    volume = tmp_path / "volume"
    volume.mkdir()
    monkeypatch.setenv("DASHBOARD_USERNAME", ADMIN)
    monkeypatch.setenv("DASHBOARD_PASSWORD", "admin-password")
    monkeypatch.setenv("DASHBOARD_AUTH_SECRET", "session-secret")
    monkeypatch.setenv("DASHBOARD_COOKIE_SECURE", "false")
    monkeypatch.setattr(auth, "_refresh_dashboard_env_from_file", lambda: None)
    monkeypatch.setattr(auth, "_load_admin_credentials_override", lambda: None)
    monkeypatch.setattr(auth, "DATA_DIR", str(volume))
    monkeypatch.setattr(auth, "BASE_DIR", str(tmp_path / "image"))
    monkeypatch.setattr(creds, "_FILE", str(volume / "data_room" / "credentials.json"))

    registry = tmp_path / "referrers.json"
    registry.write_text(json.dumps({"version": 1, "referrers": [
        {"id": "referrer-alpha-member", "name": "Alpha Member", "aliases": [], "is_active": True},
        {"id": "referrer-beta-member", "name": "Beta Member", "aliases": ["B Member"], "is_active": True},
    ]}), encoding="utf-8")
    monkeypatch.setenv("REFERRER_REGISTRY_FILE", str(registry))
    monkeypatch.setenv("PAYMENT_RECEIVER_REGISTRY_FILE", str(tmp_path / "accounts.json"))
    monkeypatch.setattr(referrer_registry, "_dynamic_reference_names", lambda: [])
    monkeypatch.setattr(referrer_registry, "_current_month", lambda: "2026-12")

    salaries = tmp_path / "handler_salaries.json"
    salaries.write_text(json.dumps({"salaries": {
        "Beta Member": {"reference": "Beta Member", "monthly_salary": 40000, "active_from": "2026-09"},
    }}), encoding="utf-8")
    monkeypatch.setattr(handler_salaries, "_FILE", str(salaries))

    audit = tmp_path / "team_audit.jsonl"
    monkeypatch.setenv("TEAM_MEMBERSHIP_AUDIT_FILE", str(audit))
    monkeypatch.setattr(team, "_today", lambda: date(2026, 12, 14))
    # Balances as Earnings computes them, synthetic: Beta is owed ₹80,000.
    balances = {
        "alpha member": {"month": "2026-12", "net_payable": 0, "cash_payout": 0,
                         "carry_forward_receivable": 0, "prior_balance": 0,
                         "salary_total": 0, "paid_out_total": 0},
        "beta member": {"month": "2026-12", "net_payable": 80000, "cash_payout": 80000,
                        "carry_forward_receivable": 0, "prior_balance": 40000,
                        "salary_total": 40000, "paid_out_total": 0},
    }
    monkeypatch.setattr(team, "current_balances", lambda month=None: balances)

    auth.reload_handler_accounts()
    assert creds.create_handler_login({"username": "alpha", "password": "alpha-pass-1", "reference": "Alpha Member"})[1] is None
    assert creds.create_handler_login({"username": "beta", "password": "beta-pass-12", "reference": "Beta Member"})[1] is None
    yield {"registry": registry, "audit": audit, "salaries": salaries, "volume": volume}
    auth.reload_handler_accounts()


@pytest.fixture
def client(stores, monkeypatch):
    import main
    from api.routers import attendance as attendance_api

    state = {"global": {"active": True, "scope": "GLOBAL", "global_active": True}}
    calls = []

    def fake_controls(profiles):
        return {"status": "ok", "global": state["global"], "handlers": {}, "audit_events": []}

    def fake_set_shutdown(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("team management must never change attendance shutdown")

    monkeypatch.setattr(attendance_api.attendance, "shutdown_controls", fake_controls)
    monkeypatch.setattr(attendance_api.attendance, "set_shutdown", fake_set_shutdown)
    test_client = TestClient(main.app)
    test_client.shutdown_calls = calls
    return test_client


def sign_in_as_admin(client):
    client.cookies.clear()
    client.cookies.set(auth.SESSION_COOKIE, auth.create_session_token(ADMIN, role="admin"))
    return client


def sign_in_as_handler(client, username="alpha", reference="Alpha Member"):
    client.cookies.clear()
    client.cookies.set(auth.SESSION_COOKIE, auth.create_session_token(
        username, role="handler", reference=reference, account_id=f"handler:{username}"))
    return client


def offboard(client, member_id="referrer-beta-member", **overrides):
    body = {"last_working_date": "2026-09-30", "confirm_name": "Beta Member", "note": "synthetic"}
    body.update(overrides)
    return client.post(f"/attendance/admin/team/{member_id}/offboard", json=body)


def financial_snapshot(stores):
    return {
        "salaries": stores["salaries"].read_text(encoding="utf-8"),
    }


# ── Listing and the filter ───────────────────────────────────────────────────

def test_active_is_the_default_and_former_members_are_listed_apart(client, stores):
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200

    default = client.get("/attendance/admin/team").json()
    assert default["filter"] == "active"
    assert [m["name"] for m in default["members"]] == ["Alpha Member"]
    assert default["counts"] == {"active": 1, "former": 1, "all": 2, "with_sign_in": 1}

    former = client.get("/attendance/admin/team", params={"status": "former"}).json()
    assert [m["name"] for m in former["members"]] == ["Beta Member"]
    everyone = client.get("/attendance/admin/team", params={"status": "all"}).json()
    assert {m["name"] for m in everyone["members"]} == {"Alpha Member", "Beta Member"}
    assert client.get("/attendance/admin/team", params={"status": "gone"}).status_code == 400


def test_the_global_shutdown_is_explained_and_never_changed(client):
    sign_in_as_admin(client)
    payload = client.get("/attendance/admin/team").json()
    assert payload["attendance_global_shutdown"]["global_active"] is True
    # Membership is independent of it: both members are listed as active.
    assert payload["counts"]["active"] == 2
    assert offboard(client).status_code == 200
    assert client.post("/attendance/admin/team/referrer-beta-member/reactivate",
                       json={"confirm_name": "Beta Member"}).status_code == 200
    assert client.shutdown_calls == []


# ── Offboarding ──────────────────────────────────────────────────────────────

def test_offboarding_needs_a_confirmed_name_and_a_real_last_working_day(client, stores):
    sign_in_as_admin(client)
    wrong_name = offboard(client, confirm_name="Alpha Member")
    assert wrong_name.status_code == 400 and "Beta Member" in wrong_name.json()["detail"]
    assert offboard(client, last_working_date="").status_code == 400
    assert offboard(client, last_working_date="2026-13-01").status_code == 400
    # Far in the future is refused: offboarding records what happened.
    assert offboard(client, last_working_date="2027-06-30").status_code == 400
    assert not stores["audit"].exists()
    assert referrer_registry.resolve_referrer("Beta Member")["lifecycle_status"] == "ACTIVE"


def test_offboarding_keeps_every_month_worked_and_changes_no_money(client, stores):
    sign_in_as_admin(client)
    before = financial_snapshot(stores)
    response = offboard(client, last_working_date="2026-09-15")
    assert response.status_code == 200
    member = response.json()["member"]
    # Worked part of September: September stays theirs, inactive from October.
    assert member["inactive_effective_month"] == "2026-10"
    assert member["last_working_date"] == "2026-09-15"
    row = referrer_registry.resolve_referrer("Beta Member")
    assert referrer_registry.is_referrer_active_for_month(row, "2026-09") is True
    assert referrer_registry.is_referrer_active_for_month(row, "2026-10") is False
    assert financial_snapshot(stores) == before
    audit = team.audit_events()
    assert audit[0]["action"] == "OFFBOARD"
    assert audit[0]["financial_records_changed"] is False
    assert audit[0]["actor"] == ADMIN


def test_former_members_outstanding_balance_and_salary_after_leaving_stay_visible(client):
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    member = client.get("/attendance/admin/team", params={"status": "former"}).json()["members"][0]
    # Owed money is shown as Earnings computes it -- not hidden, not changed.
    assert member["balance"]["net_payable"] == 80000
    # The open-ended salary is still counted from the leaving month through
    # now; the page says so and leaves the decision to a person.
    after = member["salary"]["after_leaving"]
    assert after == {"months": 3, "monthly_salary": 40000, "amount": 120000,
                     "from_month": "2026-10", "through_month": "2026-12", "salary_end_month": None}
    assert any(w["code"] == "salary_after_leaving" for w in member["warnings"])


def test_offboarding_switches_sign_in_off_without_deleting_it(client, stores):
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    assert auth.resolve_operator_login("beta", "beta-pass-12") is None
    stored = {row["username"]: row for row in auth.handler_login_rows()}
    assert "beta" in stored and stored["beta"]["disabled_at"]
    assert stored["beta"]["account_id"] == "handler:beta"
    # The mirror says so too, so a recovery cannot switch it back on.
    mirror = {row["username"]: row for row in creds.handler_login_rows()}
    assert mirror["beta"]["disabled_at"]
    assert {row["username"]: row for row in auth._handlers_from_credentials_copy()}["beta"]["disabled_at"]
    # A self-service reset is no way back in.
    assert auth.handler_self_reset_password("beta", "Beta Member", "new-pass-123") == auth.RESET_NO_MATCH


def test_a_former_members_existing_session_stops_working(client):
    token = auth.create_session_token("beta", role="handler", reference="Beta Member", account_id="handler:beta")
    assert auth.parse_session_token(token)["username"] == "beta"
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    assert auth.parse_session_token(token) is None
    client.cookies.clear()
    client.cookies.set(auth.SESSION_COOKIE, token)
    assert client.get("/attendance/status").status_code == 401


def test_former_member_leaves_current_attendance_but_keeps_history(client, monkeypatch):
    from api.routers import attendance as attendance_api

    monkeypatch.setattr(attendance_api.attendance, "admin_overview",
                        lambda rows: {"status": "ok", "users": rows})
    monkeypatch.setattr(attendance_api.attendance, "admin_history",
                        lambda profile: {"status": "ok", "profile": profile, "records": [{"attendance_date": "2026-09-01"}]})
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    overview = client.get("/attendance/admin/overview").json()["users"]
    assert [row["username"] for row in overview] == ["alpha"]
    history = client.get("/attendance/admin/history", params={"account_id": "handler:beta"})
    assert history.status_code == 200
    assert history.json()["records"] == [{"attendance_date": "2026-09-01"}]


def test_offboarding_twice_is_refused(client):
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    again = offboard(client, last_working_date="2026-08-31")
    assert again.status_code == 400
    assert "Reactivate first" in again.json()["detail"]
    assert referrer_registry.resolve_referrer("Beta Member")["inactive_effective_month"] == "2026-10"


# ── Reactivation ─────────────────────────────────────────────────────────────

def test_reactivation_restores_membership_and_sign_in_only_when_asked(client):
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    back = client.post("/attendance/admin/team/referrer-beta-member/reactivate",
                       json={"confirm_name": "Beta Member"})
    assert back.status_code == 200
    member = back.json()["member"]
    assert member["status"] == "active" and member["sign_in"] == "disabled"
    assert auth.resolve_operator_login("beta", "beta-pass-12") is None

    with_sign_in = client.post("/attendance/admin/team/referrer-beta-member/reactivate",
                               json={"confirm_name": "Beta Member", "restore_sign_in": True})
    assert with_sign_in.status_code == 200
    assert with_sign_in.json()["member"]["sign_in"] == "enabled"
    profile = auth.resolve_operator_login("beta", "beta-pass-12")
    assert profile["account_id"] == "handler:beta"
    history = referrer_registry.resolve_referrer("Beta Member")["lifecycle_history"]
    assert [h["to_status"] for h in history] == ["INACTIVE", "ACTIVE"]
    assert history[0]["last_working_date"] == "2026-09-30"
    assert [e["action"] for e in team.audit_events()] == ["REACTIVATE", "REACTIVATE", "OFFBOARD"]


def test_reactivating_an_active_member_is_refused(client):
    sign_in_as_admin(client)
    response = client.post("/attendance/admin/team/referrer-alpha-member/reactivate",
                           json={"confirm_name": "Alpha Member"})
    assert response.status_code == 400


# ── Permissions ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,path,body", [
    ("get", "/attendance/admin/team", None),
    ("get", "/attendance/admin/team/audit", None),
    ("post", "/attendance/admin/team", {"name": "Intruder"}),
    ("patch", "/attendance/admin/team/referrer-beta-member", {"password": "taken-over-1"}),
    ("post", "/attendance/admin/team/referrer-beta-member/offboard",
     {"last_working_date": "2026-09-30", "confirm_name": "Beta Member"}),
    ("post", "/attendance/admin/team/referrer-beta-member/reactivate", {"confirm_name": "Beta Member"}),
])
def test_only_the_payroll_administrator_can_manage_the_team(client, stores, method, path, body):
    sign_in_as_handler(client)
    kwargs = {"json": body} if body is not None else {}
    assert getattr(client, method)(path, **kwargs).status_code == 403
    client.cookies.clear()
    assert getattr(client, method)(path, **kwargs).status_code == 401
    assert not stores["audit"].exists()
    assert referrer_registry.resolve_referrer("Beta Member")["lifecycle_status"] == "ACTIVE"
    assert auth.resolve_operator_login("beta", "beta-pass-12") is not None


def test_a_member_cannot_offboard_the_administrator(client):
    sign_in_as_admin(client)
    response = client.post("/attendance/admin/team/admin:operations_admin/offboard",
                           json={"last_working_date": "2026-09-30", "confirm_name": "Operations Admin"})
    assert response.status_code == 404


# ── Adding and editing; duplicates ───────────────────────────────────────────

def test_adding_a_member_with_a_sign_in(client):
    sign_in_as_admin(client)
    response = client.post("/attendance/admin/team", json={
        "name": "Gamma Member", "username": "gamma", "password": "gamma-pass-1"})
    assert response.status_code == 200
    member = response.json()["member"]
    assert member["status"] == "active" and member["sign_in"] == "enabled"
    assert auth.resolve_operator_login("gamma", "gamma-pass-1")["reference"] == "Gamma Member"
    assert "password" not in json.dumps(response.json()).replace("password_reset", "")
    assert "gamma-pass-1" not in (team._audit_path() and open(team._audit_path(), encoding="utf-8").read())


@pytest.mark.parametrize("body,fragment", [
    ({"name": "beta member"}, "already in the team list"),
    ({"name": "B Member"}, "already in the team list"),          # an alias
    ({"name": "Delta Member", "username": "BETA", "password": "delta-pass-1"}, "already taken"),
    ({"name": "Delta Member", "username": ADMIN, "password": "delta-pass-1"}, "administrator"),
    ({"name": "Delta Member", "username": "delta", "password": "short"}, "at least 8"),
])
def test_duplicates_and_weak_sign_ins_are_refused(client, stores, body, fragment):
    sign_in_as_admin(client)
    response = client.post("/attendance/admin/team", json=body)
    assert response.status_code == 400
    assert fragment in response.json()["detail"]
    assert referrer_registry.resolve_referrer("Delta Member") is None
    assert not stores["audit"].exists()


def test_a_former_member_is_reactivated_not_re_added(client):
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    response = client.post("/attendance/admin/team", json={"name": "Beta Member"})
    assert response.status_code == 400
    assert "former" in response.json()["detail"]


def test_editing_renames_the_sign_in_and_keeps_the_identity(client):
    sign_in_as_admin(client)
    response = client.patch("/attendance/admin/team/referrer-alpha-member",
                            json={"username": "alpha.member", "password": "alpha-pass-2"})
    assert response.status_code == 200
    profile = auth.resolve_operator_login("alpha.member", "alpha-pass-2")
    assert profile["account_id"] == "handler:alpha"
    assert auth.resolve_operator_login("alpha", "alpha-pass-1") is None
    renamed = client.patch("/attendance/admin/team/referrer-alpha-member", json={"name": "Someone Else"})
    assert renamed.status_code == 400
    assert "earnings identity" in renamed.json()["detail"]


def test_a_former_member_gets_no_new_sign_in(client, stores):
    sign_in_as_admin(client)
    assert client.post("/attendance/admin/team", json={"name": "Epsilon Member"}).status_code == 200
    member_id = referrer_registry.resolve_referrer("Epsilon Member")["id"]
    assert offboard(client, member_id=member_id, confirm_name="Epsilon Member").status_code == 200
    response = client.patch(f"/attendance/admin/team/{member_id}",
                            json={"username": "epsilon", "password": "epsilon-pass-1"})
    assert response.status_code == 400
    assert auth.resolve_operator_login("epsilon", "epsilon-pass-1") is None


def test_duplicate_sign_ins_for_one_member_are_flagged(client, stores):
    # Created outside team management, as the Data Room form allows.
    auth_rows = auth._load_handlers_yaml()
    auth_rows.append({"username": "beta2", "reference": "B Member",
                      "password": auth.hash_password("beta2-pass-1"), "account_id": "handler:beta2"})
    auth._save_handlers_yaml(auth_rows)
    auth.reload_handler_accounts()
    sign_in_as_admin(client)
    beta = next(m for m in client.get("/attendance/admin/team").json()["members"] if m["name"] == "Beta Member")
    assert {login["username"] for login in beta["logins"]} == {"beta", "beta2"}
    assert any(w["code"] == "duplicate_sign_in" for w in beta["warnings"])


# ── New assignments ──────────────────────────────────────────────────────────

def test_new_candidates_cannot_be_assigned_to_a_former_member(client, monkeypatch):
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    created = []
    monkeypatch.setattr(candidate_store, "create_candidate", lambda body: created.append(body) or body)
    response = client.post("/candidates", json={"name": "Synthetic Candidate", "reference": "Beta Member"})
    assert response.json()["status"] == "error"
    assert response.json()["former_member"] is True
    assert created == []
    assert team.assignment_block_reason("Alpha Member") is None
    assert team.assignment_block_reason("Someone Nobody Knows") is None


def test_reassigning_to_a_former_member_is_refused_but_their_rows_keep_their_name(client, monkeypatch):
    sign_in_as_admin(client)
    assert offboard(client).status_code == 200
    rows = {
        "c-old": {"id": "c-old", "name": "Old Candidate", "reference": "Beta Member"},
        "c-new": {"id": "c-new", "name": "New Candidate", "reference": "Alpha Member"},
    }
    updated = []
    monkeypatch.setattr(candidate_store, "get_candidate", lambda cid: rows.get(cid))
    monkeypatch.setattr(candidate_store, "update_candidate", lambda cid, body: updated.append(cid) or {**rows[cid], **body})
    monkeypatch.setattr(candidate_store, "validate_profile_ctc_percentage", lambda body, existing=None: body.get("ctc_percentage"))
    moved = client.patch("/candidates/c-new", json={"reference": "Beta Member"})
    assert moved.json()["status"] == "error" and moved.json()["former_member"] is True
    kept = client.patch("/candidates/c-old", json={"reference": "Beta Member", "notes": "still theirs"})
    assert kept.json()["status"] == "ok"
    assert updated == ["c-old"]


# ── Earnings labels ──────────────────────────────────────────────────────────

def test_earnings_label_former_members_without_changing_any_figure(stores, monkeypatch):
    candidates = [
        {"id": "c-beta-sep", "name": "Cand Beta", "reference": "Beta Member", "stage": "completed",
         "payment": 10000, "technology": "Java", "date": "2026-09-10", "logged_date": "2026-09-10",
         "service_type": "round_wise"},
        {"id": "c-alpha-sep", "name": "Cand Alpha", "reference": "Alpha Member", "stage": "completed",
         "payment": 6000, "technology": "Java", "date": "2026-09-11", "logged_date": "2026-09-11",
         "service_type": "round_wise"},
    ]
    monkeypatch.setattr(candidate_store, "_load", lambda *a, **k: {"candidates": candidates})
    candidate_store.reload_reference_aliases()
    before = candidate_store.stats("2026-09")
    referrer_registry.set_referrer_lifecycle("Beta Member", status="INACTIVE",
                                             effective_month="2026-10", actor="admin")
    candidate_store.reload_reference_aliases()
    after = candidate_store.stats("2026-09")
    strip = lambda stats: [{k: v for k, v in p.items() if not k.startswith("team_")}
                           for p in stats["top_performers"]]
    assert strip(after) == strip(before)
    assert after["revenue_total"] == before["revenue_total"] == 16000
    labels = {p["name"]: (p["team_status"], p["team_inactive_from"]) for p in after["top_performers"]}
    assert labels["Beta Member"] == ("former", "2026-10")
    assert labels["Alpha Member"] == ("active", None)


# ── Data Room: switched off, audited, never deleted ──────────────────────────

def test_data_room_remove_switches_the_sign_in_off_and_keeps_the_login(client, stores):
    sign_in_as_admin(client)
    before = financial_snapshot(stores)
    response = client.delete("/data-room/credentials/handlers/beta")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok" and payload["switched_off"] is True
    # The row, its stable id and the mirror all stay; only sign-in is off.
    stored = {row["username"]: row for row in auth.handler_login_rows()}
    assert stored["beta"]["disabled_at"] and stored["beta"]["account_id"] == "handler:beta"
    assert {row["username"]: row for row in creds.handler_login_rows()}["beta"]["disabled_at"]
    assert auth.resolve_operator_login("beta", "beta-pass-12") is None
    assert "beta" in {row["username"] for row in payload["credentials"]["handlers"]}
    entry = team.audit_events()[0]
    assert entry["action"] == "SIGN_IN_OFF" and entry["source"] == "data_room"
    assert entry["member_id"] == "referrer-beta-member" and entry["sign_ins"] == ["beta"]
    assert entry["actor"] and entry["financial_records_changed"] is False
    assert financial_snapshot(stores) == before
    # Team management sees a former sign-in it can switch back on.
    member = client.get("/attendance/admin/team", params={"status": "all"}).json()
    beta = next(m for m in member["members"] if m["id"] == "referrer-beta-member")
    assert beta["logins"][0]["sign_in_enabled"] is False


def test_data_room_remove_twice_writes_one_audit_entry(client):
    sign_in_as_admin(client)
    assert client.delete("/data-room/credentials/handlers/beta").json()["status"] == "ok"
    assert client.delete("/data-room/credentials/handlers/BETA").json()["status"] == "ok"
    assert [e["action"] for e in team.audit_events()] == ["SIGN_IN_OFF"]
    assert client.delete("/data-room/credentials/handlers/nobody").json() == {
        "status": "error", "message": "Handler not found"}


def test_data_room_remove_changes_nothing_when_the_audit_cannot_be_written(client, monkeypatch):
    sign_in_as_admin(client)

    def refuse(event):
        raise team.AuditUnavailable("The team audit log could not be written; nothing was changed.")

    monkeypatch.setattr(team, "_record", refuse)
    assert client.delete("/data-room/credentials/handlers/beta").status_code == 503
    assert auth.resolve_operator_login("beta", "beta-pass-12") is not None


def test_a_password_change_in_data_room_does_not_switch_a_login_back_on(client):
    sign_in_as_admin(client)
    assert client.delete("/data-room/credentials/handlers/beta").json()["status"] == "ok"
    saved = client.patch("/data-room/credentials/handlers/beta", json={"password": "fresh-pass-123"})
    assert saved.json()["status"] == "ok"
    assert auth.resolve_operator_login("beta", "fresh-pass-123") is None
    assert {row["username"]: row for row in auth.handler_login_rows()}["beta"]["disabled_at"]


def test_nothing_in_the_app_can_delete_a_login_any_more():
    assert not hasattr(creds, "delete_handler_login")
    assert not hasattr(auth, "admin_remove_handler")


@pytest.mark.parametrize("method,path,body", [
    ("post", "/data-room/credentials/handlers", {"username": "intruder", "password": "intruder-pass-1", "reference": "Intruder"}),
    ("patch", "/data-room/credentials/handlers/beta", {"password": "taken-over-1"}),
    ("delete", "/data-room/credentials/handlers/beta", None),
    ("post", "/referrers/referrer-beta-member/lifecycle", {"status": "INACTIVE", "effective_month": "2026-10"}),
    ("post", "/api/referrers/referrer-beta-member/lifecycle", {"status": "INACTIVE", "effective_month": "2026-10"}),
    ("get", "/referrers/referrer-beta-member/payment-accounts", None),
    ("post", "/referrers/referrer-beta-member/payment-accounts", {"upi_id": "attacker@upi"}),
    ("patch", "/referrer-payment-accounts/acct-1", {"upi_id": "attacker@upi"}),
    ("delete", "/referrer-payment-accounts/acct-1", None),
])
def test_only_the_payroll_administrator_changes_sign_ins_lifecycles_and_payout_accounts(client, stores, method, path, body):
    sign_in_as_handler(client)
    kwargs = {"json": body} if body is not None else {}
    assert getattr(client, method)(path, **kwargs).status_code == 403
    client.cookies.clear()
    assert getattr(client, method)(path, **kwargs).status_code == 401
    assert not stores["audit"].exists()
    assert referrer_registry.resolve_referrer("Beta Member")["lifecycle_status"] == "ACTIVE"
    assert auth.resolve_operator_login("beta", "beta-pass-12") is not None
    assert "intruder" not in {row["username"] for row in auth.handler_login_rows()}


def test_the_payroll_administrator_still_sets_a_lifecycle(client):
    sign_in_as_admin(client)
    response = client.post("/referrers/referrer-alpha-member/lifecycle",
                           json={"status": "INACTIVE", "effective_month": "2026-11"})
    assert response.status_code == 200
    assert referrer_registry.resolve_referrer("Alpha Member")["lifecycle_status"] == "INACTIVE"

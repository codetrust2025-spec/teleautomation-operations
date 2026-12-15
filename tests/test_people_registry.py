"""The people registry: names that business rules depend on, kept out of code.

Every name here is synthetic (tests/fixtures/people_registry.json); the real
registry is private, on the Operations data volume, because this repository is
public.
"""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

import pytest

from features import candidate_store, people_registry

SYNTHETIC = Path(__file__).parent / "fixtures" / "people_registry.json"


@pytest.fixture()
def registry_file(tmp_path, monkeypatch):
    path = tmp_path / "people_registry.json"
    monkeypatch.setenv("PEOPLE_REGISTRY_FILE", str(path))
    people_registry._current = None
    yield path
    people_registry._current = None


def _write(path, **changes):
    data = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")
    people_registry.reload()
    return data


# ── The file is required ────────────────────────────────────────────────────


def test_the_synthetic_registry_is_valid_and_is_what_tests_read():
    status = people_registry.require()
    assert status["source"] == "file"
    assert status["file_present"] is True


def test_without_the_file_the_service_refuses_to_start(registry_file):
    assert not registry_file.exists()
    with pytest.raises(people_registry.RegistryUnavailable, match="not found"):
        people_registry.require()


def test_a_malformed_file_is_refused(registry_file):
    registry_file.write_text("{not json", encoding="utf-8")
    with pytest.raises(people_registry.RegistryUnavailable, match="unreadable"):
        people_registry.require()


def test_a_file_missing_a_field_is_refused_and_names_the_field(registry_file):
    data = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    del data["interview_attendee_staff"]
    registry_file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(people_registry.RegistryUnavailable, match="interview_attendee_staff"):
        people_registry.require()


def test_a_default_attendee_who_is_not_staff_is_refused(registry_file):
    data = json.loads(SYNTHETIC.read_text(encoding="utf-8"))
    data["default_interview_attendee"] = "Someone Else"
    registry_file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(people_registry.RegistryUnavailable, match="default_interview_attendee"):
        people_registry.require()


def test_the_status_never_names_anyone():
    text = json.dumps(people_registry.require())
    values = people_registry.get().values
    names = {values[f] for f, kind in people_registry.FIELDS.items() if kind == "str"}
    for field, kind in people_registry.FIELDS.items():
        if kind == "list":
            names |= set(values[field])
        elif kind == "map":
            names |= set(values[field]) | set(values[field].values())
    for name in filter(None, names):
        assert name not in text


def test_startup_requires_the_registry():
    import inspect

    import main

    assert "people_registry.require()" in inspect.getsource(main.startup)


# ── The code reads the file (each fails on the code before the registry) ────


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(candidate_store, "_FILE", str(tmp_path / "candidates.json"))
    monkeypatch.setattr(candidate_store, "PROOFS_DIR", str(tmp_path / "proofs"))
    monkeypatch.setenv("PAYMENT_RECALCULATION_AUDIT_FILE", str(tmp_path / "recalc.json"))
    monkeypatch.setattr(candidate_store, "_load_cache", None)
    monkeypatch.setattr(candidate_store, "_load_cache_at", 0.0)
    return candidate_store


def test_a_form_booking_is_referred_by_the_registrys_default_booker(registry_file, store, monkeypatch):
    _write(registry_file, default_slot_booker_reference="Synthetic Booker")
    monkeypatch.setattr(store, "slot_booking_payment_block_reason", lambda *a, **k: None)
    row, _action = store.import_confirmed_interview_slot(
        name="Registry Testcase", date="2026-12-01", time="10:00 AM", time_end="11:00 AM",
        phone="9000000761", interview_round="L1", service_type="round_wise", technology="Java",
    )
    assert store.get_candidate(row["id"])["reference"] == "Synthetic Booker"


def test_attendees_and_their_default_come_from_the_registry(registry_file):
    _write(registry_file, interview_attendee_staff=["Staff One", "Staff Two"],
           default_interview_attendee="Staff Two")
    assert candidate_store.interview_attendee_names() == ("Staff One", "Staff Two", "Tool")
    assert candidate_store.normalise_interview_attendee_name("staff one") == "Staff One"
    assert candidate_store.infer_interview_attendee(name="Asha Sample") == "Staff Two"
    with pytest.raises(ValueError, match="Staff One, Staff Two, or Tool"):
        candidate_store.normalise_interview_attendee_name("Someone Else")


def test_name_rules_come_from_the_registry(registry_file):
    _write(registry_file,
           candidate_name_aliases={"sample asha": "Asha Sample"},
           candidate_name_patterns=[{"pattern": r"^(?=.*kiran)(?=.*sample)", "name": "Kiran Sample"}],
           free_service_name_fragments=["freebie"],
           low_priority_slot_booker_fragments=["lastly"],
           candidate_search_hints={"ash": ["asha"]})
    assert candidate_store.canonical_candidate_name("SAMPLE  ASHA") == "Asha Sample"
    assert candidate_store.canonical_candidate_name("sample kiran r") == "Kiran Sample"
    assert candidate_store.canonical_candidate_name("ravi teja") == "Ravi Teja"
    assert candidate_store.is_free_service_candidate("Freebie Sample")
    assert candidate_store.is_low_priority_slot_booker("Lastly Sample")
    assert candidate_store.candidate_matches_search("Asha Sample", "ash")


def test_company_payee_aliases_come_from_the_registry_unless_the_env_names_them(registry_file, monkeypatch):
    from features import payment_verification_engine as engine

    monkeypatch.delenv("COMPANY_PAYMENT_RECEIVER_NAMES", raising=False)
    _write(registry_file, company_payment_receiver_names=["Synthetic Payee", "S Payee"])
    names = engine._split_env("COMPANY_PAYMENT_RECEIVER_NAMES") or list(
        people_registry.get().values["company_payment_receiver_names"])
    assert names == ["Synthetic Payee", "S Payee"]


def test_the_payment_prompt_takes_its_example_payee_from_the_registry(registry_file):
    from features import ollama_payment_extract as ope

    assert ope.PAYMENT_EXTRACTION_PROMPT.count("{payee_example}") == 2
    _write(registry_file, payment_prompt_payee_example="Synthetic Payee")
    text = ope.PAYMENT_EXTRACTION_PROMPT.format(
        today=datetime.date(2026, 12, 15).isoformat(),
        payee_example=people_registry.get().values["payment_prompt_payee_example"],
    )
    assert '"Banking Name : Synthetic Payee"' in text
    assert 'receiver_name is "Synthetic Payee"' in text


# ── Routes ───────────────────────────────────────────────────────────────────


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


def test_only_an_administrator_reads_the_registry_status(client):
    assert client("sam", "handler", "Sam Sample").get("/api/people-registry/status").status_code == 403
    response = client("ada", "admin").get("/api/people-registry/status")
    assert response.status_code == 200
    registry = response.json()["registry"]
    assert registry["source"] == "file"
    assert registry["counts"]["interview_attendee_staff"] == 2
    assert "Staff One" not in response.text


def test_the_interviews_read_carries_the_attendees(registry_file, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routers import candidates as router_module

    _write(registry_file, interview_attendee_staff=["Staff One", "Staff Two"],
           default_interview_attendee="Staff One")
    monkeypatch.setattr(router_module, "_viewer_reference", lambda request: None)
    monkeypatch.setattr(candidate_store, "interview_global_summary", lambda *a, **k: {"booking_overview": {}})
    app = FastAPI()
    app.include_router(router_module.router)
    body = TestClient(app).get("/candidates/interviews/global?from=2026-12-01&to=2026-12-02").json()
    assert body["attendee_options"] == ["Staff One", "Staff Two", "Tool"]
    assert body["default_attendee"] == "Staff One"

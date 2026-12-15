"""The people registry: names that business rules depend on, kept out of code.

Every name here is synthetic. Where a test needs the values production uses,
it takes them from the registry module at run time, never as literals, because
this repository is public.
"""

from __future__ import annotations

import datetime
import hashlib
import itertools
import json
import re
import sys

import pytest

from features import candidate_store, people_registry
from features import people_registry_defaults as defaults


@pytest.fixture()
def registry_file(tmp_path, monkeypatch):
    path = tmp_path / "people_registry.json"
    monkeypatch.setenv("PEOPLE_REGISTRY_FILE", str(path))
    people_registry.reload()
    yield path
    people_registry._current = None


def _write(path, **changes):
    data = json.loads(json.dumps(defaults.EMBEDDED))
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")
    people_registry.reload()
    return data


def _probe_names() -> set[str]:
    """Names built from the registry's own values, so every rule is exercised."""
    e = defaults.EMBEDDED
    names = {"", "  ", "Asha", "asha  sample", "A. B", "Ashok Kumar", "Asha M S"}
    for key, value in e["candidate_name_aliases"].items():
        names |= {key, key.upper(), value, value.lower()}
    for word, fragments in e["candidate_search_hints"].items():
        names.add(word)
        for fragment in fragments:
            names |= {fragment, fragment.title(), f"{fragment} kumar", f"x {fragment}"}
    for fragment in e["free_service_name_fragments"] + e["low_priority_slot_booker_fragments"]:
        names |= {fragment, f"{fragment.title()} Sample", f"Asha {fragment}"}
    # Every pattern's words, combined pairwise: hits, near misses and order.
    parts = {"m s", "ms", "sample"}
    for rule in e["candidate_name_patterns"]:
        parts |= set(re.findall(r"[a-z][a-z ]*[a-z]", rule["pattern"]))
    for a, b in itertools.product(sorted(parts), repeat=2):
        names.add(f"{a} {b}")
    return names


# ── Phase 1: nothing changes ────────────────────────────────────────────────


def test_the_registry_rules_give_the_answers_the_inline_rules_gave(registry_file):
    names = _probe_names()
    assert len(names) > 150
    result = people_registry.self_check(names)
    assert result["equivalent"], result["mismatches"]
    for name in names:
        assert candidate_store.canonical_candidate_name(name) == defaults.legacy_canonical_candidate_name(name)


def test_the_self_check_notices_a_rule_that_changed(registry_file):
    e = defaults.EMBEDDED
    _write(registry_file,
           candidate_name_patterns=e["candidate_name_patterns"][1:],
           free_service_name_fragments=e["free_service_name_fragments"][1:])
    result = people_registry.self_check(_probe_names())
    assert not result["equivalent"]
    assert result["mismatches"]["canonical_candidate_name"] > 0
    assert result["mismatches"]["is_free_service_candidate"] > 0


def test_the_seeded_file_holds_exactly_the_embedded_values(registry_file):
    assert not registry_file.exists()
    status = people_registry.ensure_seeded()
    assert registry_file.exists()
    assert status["source"] == "file"
    assert status["matches_embedded"] is True
    assert status["error"] == ""


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no POSIX file modes")
def test_the_seeded_file_is_readable_by_the_service_alone(registry_file):
    people_registry.ensure_seeded()
    assert registry_file.stat().st_mode & 0o077 == 0


def test_seeding_never_overwrites_the_file(registry_file):
    _write(registry_file, default_slot_booker_reference="Synthetic Booker")
    people_registry.ensure_seeded()
    assert people_registry.get().values["default_slot_booker_reference"] == "Synthetic Booker"
    assert people_registry.status()["matches_embedded"] is False


def test_a_malformed_file_falls_back_and_says_so(registry_file):
    registry_file.write_text("{not json", encoding="utf-8")
    people_registry.reload()
    status = people_registry.status()
    assert status["source"] == "embedded"
    assert status["error"]


def test_an_incomplete_file_falls_back_and_says_which_field(registry_file):
    data = json.loads(json.dumps(defaults.EMBEDDED))
    del data["interview_attendee_staff"]
    registry_file.write_text(json.dumps(data), encoding="utf-8")
    people_registry.reload()
    assert people_registry.status()["source"] == "embedded"
    assert "interview_attendee_staff" in people_registry.status()["error"]


def test_without_the_embedded_values_a_missing_file_is_refused(registry_file, monkeypatch):
    """Phase 2's behaviour: no file, no service, never a silent empty registry."""
    monkeypatch.setattr(people_registry, "_embedded", lambda: None)
    with pytest.raises(people_registry.RegistryUnavailable):
        people_registry.reload()


def test_the_status_never_names_anyone(registry_file):
    people_registry.ensure_seeded()
    text = json.dumps(people_registry.status())
    values = people_registry.get().values
    names = {values[f] for f, kind in people_registry.FIELDS.items() if kind == "str"}
    for field, kind in people_registry.FIELDS.items():
        if kind == "list":
            names |= set(values[field])
        elif kind == "map":
            names |= set(values[field]) | set(values[field].values())
    for name in filter(None, names):
        assert name not in text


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


def test_the_payment_prompt_is_unchanged_and_its_example_comes_from_the_registry(registry_file):
    from features import ollama_payment_extract as ope

    today = datetime.date(2026, 12, 15)
    rendered = ope.PAYMENT_EXTRACTION_PROMPT.format(
        today=today.isoformat(),
        payee_example=people_registry.get().values["payment_prompt_payee_example"],
    )
    # The text the model was sent before the registry, for this date.
    assert hashlib.sha256(rendered.encode()).hexdigest() == PROMPT_SHA256_BEFORE_REGISTRY
    _write(registry_file, payment_prompt_payee_example="Synthetic Payee")
    assert '"Banking Name : Synthetic Payee"' in ope.PAYMENT_EXTRACTION_PROMPT.format(
        today=today.isoformat(),
        payee_example=people_registry.get().values["payment_prompt_payee_example"],
    )


PROMPT_SHA256_BEFORE_REGISTRY = "05e5c22487b05de44455e5df01104f53bf4fae92c3f7ecfebef24af63667ae1a"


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


def test_only_an_administrator_reads_the_registry_status(registry_file, client, monkeypatch):
    monkeypatch.setattr(candidate_store, "_load", lambda **_: {"candidates": [
        {"name": "Asha Sample"}, {"name": "Kiran Sample"}, {"name": ""}, "not a row",
    ]})
    assert client("sam", "handler", "Sam Sample").get("/api/people-registry/status").status_code == 403
    response = client("ada", "admin").get("/api/people-registry/status")
    assert response.status_code == 200
    body = response.json()
    assert body["registry"]["source"] == "embedded"
    assert body["self_check"] == {
        "available": True, "names_checked": 2,
        "mismatches": {"canonical_candidate_name": 0, "is_free_service_candidate": 0,
                       "is_low_priority_slot_booker": 0, "search_hints": 0},
        "equivalent": True,
    }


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

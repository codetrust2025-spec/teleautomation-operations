"""Migration 043 and the classification store, on real PostgreSQL.

The tables are built by running the migration itself (twice: it must be
re-runnable), then written and read through `candidate_classification` as
production does. The history is append-only at the database: an UPDATE,
DELETE or TRUNCATE of it is refused by the trigger, not merely avoided.
"""
from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

import pytest

from features import candidate_classification as cc

MIGRATION = Path(__file__).resolve().parents[1] / "core" / "migrations" / "043_candidate_classifications.sql"


@pytest.fixture
def pg(monkeypatch):
    url = os.getenv("AUDIT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Dedicated PostgreSQL tests run in CI")
    target = urlparse(url)
    assert target.hostname in {"localhost", "127.0.0.1"} and target.path == "/business_ci"
    import psycopg2
    from psycopg2 import sql

    schema = "classification_" + uuid.uuid4().hex

    @contextmanager
    def connect():
        conn = psycopg2.connect(url)
        try:
            with conn.cursor() as cur:
                cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    with psycopg2.connect(url) as conn, conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    try:
        for _ in range(2):  # re-runnable
            with connect() as conn, conn.cursor() as cur:
                cur.execute(MIGRATION.read_text(encoding="utf-8"))
        from core.db import connection
        monkeypatch.setattr(connection, "get_connection", connect)
        monkeypatch.setattr(cc, "_use_postgres", lambda: True)
        cc.invalidate()
        yield connect
    finally:
        cc.invalidate()
        assert schema.startswith("classification_") and len(schema) == 47
        with psycopg2.connect(url) as conn, conn.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_set_verify_and_read_back(pg):
    cc.set_classification("c-1", designation_id="react_js_developer", secondary_skills=["React", "Redux"],
                          status="provisional", evidence={"source": "technology_field"},
                          source_technology="React JS", by="Owner")
    cc.verify("c-1", by="Owner", resume_id="r-1", row={"id": "c-1", "technology": "React JS"})
    stored = cc.stored_all(force=True)["c-1"]
    assert stored["designation_id"] == "react_js_developer"
    assert stored["status"] == "verified"
    assert stored["secondary_skills"] == ["React.js", "Redux"]
    assert stored["evidence"] == {"source": "resume", "resume_id": "r-1"}
    assert stored["verified_by"] == "Owner" and stored["verified_at"]
    assert [h["action"] for h in cc.history("c-1")] == ["verify", "set"]


def test_the_database_refuses_a_status_the_rules_do_not_know(pg):
    import psycopg2

    with pytest.raises(psycopg2.errors.CheckViolation):
        with pg() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO candidate_classifications (candidate_id, designation_id, status, updated_by) "
                "VALUES ('c-2', 'react_js_developer', 'certain', 'x')"
            )


def test_a_target_designation_round_trips_and_is_never_verified_at_the_database(pg):
    import psycopg2

    cc.set_classification("c-4", designation_id="sap_abap_developer", stack_id="not_recorded",
                          status="provisional", basis="target", by="Owner")
    cc.invalidate()
    assert cc.stored("c-4")["basis"] == "target"
    assert cc.resolve({"id": "c-4", "technology": "SAPABAP"})["designation_display"] == "SAP ABAP Developer (target role)"
    for bad in ("'verified', 'target'", "'provisional', 'hoped-for'"):
        with pytest.raises(psycopg2.errors.CheckViolation):
            with pg() as conn, conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO candidate_classifications (candidate_id, designation_id, status, basis, updated_by) "
                    f"VALUES ('c-5', 'sap_abap_developer', {bad}, 'x')"
                )


@pytest.mark.parametrize("statement", [
    "UPDATE candidate_classification_history SET changed_by = 'someone else'",
    "DELETE FROM candidate_classification_history",
    "TRUNCATE candidate_classification_history",
])
def test_history_is_append_only_at_the_database(pg, statement):
    import psycopg2

    cc.set_classification("c-3", designation_id="servicenow_developer", status="provisional", by="Owner")
    with pytest.raises(psycopg2.Error, match="append-only"):
        with pg() as conn, conn.cursor() as cur:
            cur.execute(statement)
    assert len(cc.history("c-3")) == 1


def test_a_read_failure_falls_back_to_the_provisional_reading(monkeypatch):
    from core.db import connection

    def broken():
        raise RuntimeError("no database")

    monkeypatch.setattr(cc, "_use_postgres", lambda: True)
    monkeypatch.setattr(connection, "get_connection", broken)
    cc.invalidate()
    try:
        assert cc.stored_all(force=True) == {}
        assert cc.resolve({"id": "c-9", "technology": "React JS"})["classification_status"] == "provisional"
    finally:
        cc.invalidate()

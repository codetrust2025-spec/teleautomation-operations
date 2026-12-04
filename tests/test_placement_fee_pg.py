"""placement_offer_rows, run as the real query on the real schema.

The placement fee is worked out from the CTC an offer case states: a VERIFIED
one, or one still awaiting review. These tests build `offer_verification_cases` and
`candidate_identity_links` from the migrations that define them and read them
the way GET /candidates/placement-fees does. Invented ids and amounts.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
from urllib.parse import urlparse
import uuid

import pytest

from core import recruitment_mail_store as store
from features import placement_fee as pf

MIGRATIONS = Path(__file__).resolve().parents[1] / "core" / "migrations"


def _create_table(migration: str, table: str) -> str:
    """One CREATE TABLE as its migration writes it, without the foreign keys."""
    ddl = (MIGRATIONS / migration).read_text()
    start = ddl.index(f"CREATE TABLE IF NOT EXISTS {table}")
    depth = 0
    for index in range(start, len(ddl)):
        depth += (ddl[index] == "(") - (ddl[index] == ")")
        if depth == 0 and ddl[index] == ")":
            return re.sub(r"\s+REFERENCES\s+\w+\(\w+\)", "", ddl[start:index + 1]) + ";"
    raise AssertionError(f"{table} is never closed")  # pragma: no cover


def schema_ddl() -> list[str]:
    offers = _create_table("001_recruitment_mail_tracking.sql", "offer_verification_cases")
    alters = re.findall(
        r"ALTER TABLE offer_verification_cases[^;]*;",
        (MIGRATIONS / "003_recruitment_mail_selection_offer_precision.sql").read_text(),
    )
    links = _create_table("010_recruitment_mail_lifecycle_truth.sql", "candidate_identity_links")
    return [offers, *alters, links]


@pytest.fixture
def db(monkeypatch):
    url = os.getenv("AUDIT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Dedicated PostgreSQL tests run in CI")
    target = urlparse(url)
    assert target.hostname in {"localhost", "127.0.0.1"} and target.path == "/business_ci"
    import psycopg2
    from psycopg2 import sql

    schema = "placement_fee_" + uuid.uuid4().hex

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
        with connect() as conn, conn.cursor() as cur:
            for statement in schema_ddl():
                cur.execute(statement)
        monkeypatch.setattr(store, "get_connection", connect)
        yield connect
    finally:
        assert schema.startswith("placement_fee_") and len(schema) == 46
        with psycopg2.connect(url) as conn, conn.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def add_offer(connect, candidate_id, status, ctc, *, currency="INR"):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO offer_verification_cases(
                   id, candidate_id, ai_recruitment_event_id, company_name, job_title,
                   offered_ctc, currency, offer_date, joining_date, verification_status,
                   confidence, reviewed_by, reviewed_at)
               VALUES (%s,%s,%s,'Example Systems','Engineer',%s,%s,'2026-11-20','2026-12-15',%s,0.95,'admin1',now())""",
            (uuid.uuid4().hex, candidate_id, uuid.uuid4().hex, ctc, currency, status),
        )


def test_verified_and_pending_offers_are_read_with_their_canonical_candidate(db):
    add_offer(db, "c1", "VERIFIED", 1200000)
    add_offer(db, "c2", "PENDING_REVIEW", 900000)
    add_offer(db, "c3", "IGNORED", 800000)
    add_offer(db, "alias-9", "VERIFIED", 12, currency="LPA")
    with db() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO candidate_identity_links(alias_candidate_id, canonical_candidate_id, match_method, match_priority) VALUES ('alias-9','c4','explicit',1)"
        )

    rows = {r["candidate_id"]: r for r in store.placement_offer_rows()}
    assert set(rows) == {"c1", "c2", "alias-9"}
    assert rows["c2"]["verification_status"] == "PENDING_REVIEW"
    assert rows["alias-9"]["canonical_candidate_id"] == "c4"
    assert rows["c1"]["canonical_candidate_id"] == "c1"
    assert rows["c1"]["offer_date"] == "2026-11-20"
    # numeric comes back as Decimal; the fee reads it either way.
    assert pf.annual_ctc_rupees(rows["c1"]["offered_ctc"], rows["c1"]["currency"]) == 1_200_000
    assert pf.annual_ctc_rupees(rows["alias-9"]["offered_ctc"], rows["alias-9"]["currency"]) == 1_200_000

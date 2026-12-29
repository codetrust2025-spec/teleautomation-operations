"""PostgreSQL persistence for candidate mailbox recruitment tracking."""

from __future__ import annotations

import itertools
import hashlib
import json
import logging
import os
import re
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from typing import Any
from collections import Counter

from core.db.connection import get_connection, use_postgres

logger = logging.getLogger(__name__)
from core.recruitment_offer_visibility import (
    qualified_event_sql,
    should_show_in_selection_offer_review,
)


CANONICAL_CLASSIFICATIONS = {
    "job_selection_confirmed", "offer_received", "offer_accepted",
    "offer_declined", "offer_revoked", "joining_confirmed",
    "joining_date_updated", "onboarding_started", "background_verification",
    "document_verification", "compensation_confirmation", "interview_update",
    "interview_shortlisted", "interview_confirmed", "interview_rescheduled",
    "interview_cancelled", "candidate_rejected",
    "not_relevant", "ai_retry_pending", "final_round_cleared", "hr_confirmation",
    "post_interview_shortlisted",
    # A mail the reader gave up on that plainly describes an interview. Not
    # `ai_retry_pending`: that one means another attempt is coming, and for
    # these there is none -- a person has to read it.
    "interview_needs_reading",
    # The Selection counterpart: a parked mail that plainly states an offer, a
    # joining arrangement or a background check (`services.unread_selection_mail`).
    "selection_needs_reading",
    # Generic walk-in recruitment campaign retained in All Alerts as an
    # informative audit record, but excluded from Unread Invitations.
    "recruitment_walkin",
}

# Mail Monitoring Notifications track only auto interview slot booking and
# job confirmed monitoring mails. Other classifications are still processed
# for candidate status and offer tracking but do not produce user-facing
# notifications.
TRACKED_NOTIFICATION_CLASSIFICATIONS = {
    "job_selection_confirmed", "offer_received", "offer_accepted",
    "offer_declined", "offer_revoked", "joining_confirmed",
    "joining_date_updated", "onboarding_started", "background_verification",
    "document_verification", "compensation_confirmation",
    "interview_shortlisted", "interview_confirmed", "interview_rescheduled",
    "interview_cancelled",
    "final_round_cleared", "hr_confirmation",
    # A shortlist that follows the interviews (HR discussion, documents,
    # a cleared evaluation). Selection Related, unlike interview_shortlisted.
    "post_interview_shortlisted",
    # An interview mail the reader could not read. Tracked because the
    # alternative is what happened to three of one candidate's interviews in
    # September: the pipeline gave up on the invitations, wrote the analysis,
    # and told nobody -- no alert, no booking, no row anywhere a person looks.
    # Only mail carrying real interview evidence is ever filed under it
    # (`services.unread_interview_mail`), so it is a short queue, not a dump.
    "interview_needs_reading",
    # A Selection mail the reader could not read (owner, 13 Nov 2026): a VHS
    # offer letter, its revised date of joining and a BGV request were parked
    # with no alert anywhere. Selection Related, as the computed residual.
    "selection_needs_reading",
    # NOTE: "recruitment_walkin" is intentionally absent here.
    # Walk-in audit records are written directly by record_walkin_alert() and
    # appear in All Alerts, but must never appear in Unread Invitations or drive
    # the unread counter. Including it here would place it in
    # SELECTION_RELATED_CLASSIFICATIONS (the computed residual) and surface it
    # under the Selection Related filter -- misleading to operators.
    # The "interview" and "selection" groups partition this set exactly;
    # a test in test_mail_alert_groups.py asserts that invariant.
}
# candidate_rejected is deliberately absent. A rejection is an outcome to
# record, not something to interrupt an administrator for: it needs no action,
# and an alert queue that announces them buries the offers and interviews that
# do. The event, the candidate status and the history are all still written -
# only the notification, the sound and the counters are not.
# The two groups the Mail Alerts filter offers in place of eighteen individual
# classifications. They partition TRACKED_NOTIFICATION_CLASSIFICATIONS exactly:
# every tracked classification belongs to one group and none to both, so
# "Selection Related" plus "Interview Related" shows the same set as no filter
# at all. A test asserts that, because a classification added later would
# otherwise become invisible to both filters without anything failing.
INTERVIEW_RELATED_CLASSIFICATIONS = {
    "interview_shortlisted", "interview_confirmed",
    "interview_rescheduled", "interview_cancelled",
    # An unread interview invitation is interview work, and belongs with the
    # interviews rather than in a group of its own.
    "interview_needs_reading",
    # Owner, 12 Nov 2026: Selection is only selected, offer, joining and the
    # final HR confirmation. A shortlist after the interviews and a cleared
    # round are interview progress, never a confirmed selection.
    "post_interview_shortlisted", "final_round_cleared",
}
SELECTION_RELATED_CLASSIFICATIONS = (
    TRACKED_NOTIFICATION_CLASSIFICATIONS - INTERVIEW_RELATED_CLASSIFICATIONS
)
CLASSIFICATION_GROUPS = {
    "selection": SELECTION_RELATED_CLASSIFICATIONS,
    "interview": INTERVIEW_RELATED_CLASSIFICATIONS,
}

IMPORTANT_ALERT_EVIDENCE_MEANINGS = {
    "SELECTED", "FINAL_SELECTION_CONFIRMED", "JOB_SELECTION_CONFIRMED",
    "FINAL_ROUND_CLEARED", "INTERVIEW_CLEARED",
    "OFFER_INDICATION", "OFFER_IN_PROGRESS", "OFFER_APPROVED",
    "OFFER_LETTER_RECEIVED", "APPOINTMENT_LETTER_RECEIVED",
    "OFFER_RECEIVED", "OFFER_ACCEPTED", "OFFER_DECLINED", "OFFER_REVOKED",
    "JOINING_CONFIRMED", "JOINING_DATE_UPDATED", "POST_SELECTION_ONBOARDING",
    "ONBOARDING_STARTED", "BACKGROUND_VERIFICATION", "DOCUMENT_VERIFICATION",
    "HR_CONFIRMATION", "COMPENSATION_CONFIRMATION", "INTERVIEW_SHORTLISTED",
    "INTERVIEW_CONFIRMED", "INTERVIEW_RESCHEDULED", "INTERVIEW_CANCELLED",
    "CANDIDATE_REJECTED",
}

_STATUS_CLASSIFICATION = {
    "SELECTED": "job_selection_confirmed",
    "FINAL_SELECTION_CONFIRMED": "job_selection_confirmed",
    "FINAL_ROUND_CLEARED": "final_round_cleared",
    "OFFER_INDICATION": "offer_received",
    "OFFER_IN_PROGRESS": "offer_received",
    "OFFER_APPROVED": "offer_received",
    "OFFER_LETTER_RECEIVED": "offer_received",
    "APPOINTMENT_LETTER_RECEIVED": "offer_received",
    "OFFER_RECEIVED": "offer_received",
    "OFFER_ACCEPTED": "offer_accepted",
    "OFFER_DECLINED": "offer_declined",
    "OFFER_REVOKED": "offer_revoked",
    "JOINING_CONFIRMED": "joining_confirmed",
    "JOINING_DATE_UPDATED": "joining_confirmed",
    "POST_SELECTION_ONBOARDING": "joining_confirmed",
    "JOINED": "joining_confirmed",
    "BACKGROUND_VERIFICATION": "joining_confirmed",
    "DOCUMENT_VERIFICATION": "hr_confirmation",
    "HR_CONFIRMATION": "hr_confirmation",
    "COMPENSATION_CONFIRMATION": "hr_confirmation",
    "INTERVIEW_UPDATE": "interview_update",
    "INTERVIEW_SHORTLISTED": "interview_shortlisted",
    "ASSESSMENT_INVITED": "assessment_invited",
    "INTERVIEW_CONFIRMED": "interview_confirmed",
    "INTERVIEW_RESCHEDULED": "interview_rescheduled",
    "INTERVIEW_CANCELLED": "interview_cancelled",
    "CANDIDATE_REJECTED": "candidate_rejected",
    "MANUAL_REVIEW_REQUIRED": "ai_retry_pending",
    "IGNORED_LOW_CONFIDENCE": "ai_retry_pending",
    "IGNORED_NOT_OFFER_RELATED": "not_relevant",
    "AI_RETRY_PENDING": "ai_retry_pending",
}

_CLASSIFICATION_STATUS = {
    "job_selection_confirmed": "Selected",
    "offer_received": "Offer Received",
    "offer_accepted": "Offer Accepted",
    "offer_declined": "Offer Declined",
    "offer_revoked": "Offer Revoked",
    "joining_confirmed": "Joining Confirmed",
    "joining_date_updated": "Joining Confirmed",
    "onboarding_started": "Joining Confirmed",
    "background_verification": "Joining Confirmed",
    "document_verification": "HR Confirmation",
    "compensation_confirmation": "HR Confirmation",
    "final_round_cleared": "Final Round Cleared",
    "hr_confirmation": "HR Confirmation",
    "interview_update": "Interview In Progress",
    "interview_shortlisted": "Interview Shortlisted",
    "post_interview_shortlisted": "Shortlisted After Interview",
    "assessment_invited": "Assessment Pending",
    "interview_confirmed": "Interview Confirmed",
    "interview_rescheduled": "Interview Rescheduled",
    "interview_cancelled": "Interview Cancelled",
    "interview_needs_reading": "Needs reading",
    "selection_needs_reading": "Needs reading",
    "recruitment_walkin": "Walk-in Drive",
    "candidate_rejected": "Rejected",
    "needs_review": "AI Retry Pending",
    "ai_retry_pending": "AI Retry Pending",
    "not_relevant": "Profile Active",
}

_STATUS_RANK = {
    "Profile Active": 10, "Interview In Progress": 20,
    "Assessment Pending": 22,
    "Interview Confirmed": 25, "Interview Rescheduled": 25,
    "Interview Cancelled": 20,
    "Interview Shortlisted": 30, "Final Round Cleared": 35, "Rejected": 35, "Selected": 40,
    "HR Confirmation": 45,
    "Offer Received": 50, "Offer Accepted": 60, "Offer Declined": 65,
    "Offer Revoked": 65, "Joining Confirmed": 70,
    "Onboarding Started": 80, "Joined": 90, "Needs Review": 0,
}


def stage_rank(status: str | None) -> int | None:
    """How far along the hiring process a raw AI status claims the candidate is.

    The same ordering `advance_candidate_status` uses, exposed so a caller can
    compare two readings of one mail without reaching into the private tables.
    `None` means the status has no place in the progression -- a review or
    retry marker, or something unrecognised -- and must not be ranked against
    anything.
    """
    classification = _STATUS_CLASSIFICATION.get(str(status or "").upper())
    if classification in (None, "needs_review", "ai_retry_pending"):
        return None
    return _STATUS_RANK.get(_CLASSIFICATION_STATUS.get(classification, ""))


def _id() -> str:
    return str(uuid.uuid4())


def now() -> datetime:
    return datetime.now(timezone.utc)


def canonical_candidate_id(candidate_id: str) -> str:
    """Resolve a recruitment event to one strong, persisted person identity."""
    from services.recruitment_identity import canonical_candidate_id as resolve
    return resolve(candidate_id)


@contextmanager
def candidate_booking_lock(candidate_id: str):
    """Cross-process PostgreSQL lock for one candidate's booking transaction."""
    if not use_postgres():
        yield
        return
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(hashtext(%s))", (f"ai-mail-booking:{candidate_id}",))
        try:
            yield
        finally:
            cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (f"ai-mail-booking:{candidate_id}",))


class BookingClaimTaken(Exception):
    """An interview key is already held by a booking that still stands."""

    def __init__(self, claim_key: str, booking_id: str):
        super().__init__(f"{claim_key} is held by booking {booking_id}")
        self.claim_key = claim_key
        self.booking_id = booking_id


def claim_booking_keys(
    keys: list[str], *, candidate_id: str, source_message_id: str, booking_stands,
) -> None:
    """Claim every key of one interview before its slot is written.

    `interview_booking_claims.claim_key` is the primary key, so two claims of
    one key cannot both succeed. A key already claimed is honoured only while
    the booking it names still stands (`booking_stands(booking_id)`); a claim
    left by a booking that was cancelled, released or never written (a crash
    between claim and write) is taken over, so an interview that is really
    gone can be booked again. Call under `candidate_booking_lock`.
    """
    if not keys or not use_postgres():
        return
    with get_connection() as conn, conn.cursor() as cur:
        for key in keys:
            cur.execute(
                """INSERT INTO interview_booking_claims(claim_key,candidate_id,source_message_id)
                   VALUES(%s,%s,%s) ON CONFLICT(claim_key) DO NOTHING RETURNING claim_key""",
                (key, candidate_id, source_message_id),
            )
            if cur.fetchone():
                continue
            cur.execute(
                "SELECT booking_id FROM interview_booking_claims WHERE claim_key=%s FOR UPDATE", (key,),
            )
            held = str((cur.fetchone() or [None])[0] or "")
            if held and booking_stands(held):
                # Raising rolls back every key this call claimed.
                raise BookingClaimTaken(key, held)
            cur.execute(
                """UPDATE interview_booking_claims
                      SET source_message_id=%s, booking_id=NULL, updated_at=now()
                    WHERE claim_key=%s""",
                (source_message_id, key),
            )


def settle_booking_claims(keys: list[str], *, booking_id: str) -> None:
    """Record the slot an interview's claimed keys now point at."""
    if not keys or not booking_id or not use_postgres():
        return
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE interview_booking_claims SET booking_id=%s, updated_at=now()
                WHERE claim_key = ANY(%s)""",
            (booking_id, list(keys)),
        )


def ensure_schema() -> None:
    # Route installation and startup both call this. Re-executing historical
    # SQL here restored retired review flags and re-queued old messages after
    # the tracked migration runner had already applied the cleanup. Schema and
    # data migrations must share the same checksum ledger on every entry path.
    from core.migrations.runner import apply_migrations
    apply_migrations()


def _rows(cur) -> list[dict[str, Any]]:
    names = [d.name for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def mailbox_for_candidate(candidate_id: str) -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM candidate_mailboxes WHERE candidate_id=%s ORDER BY created_at DESC LIMIT 1", (candidate_id,))
        rows = _rows(cur)
    return rows[0] if rows else None


def mailbox_for_candidates(candidate_ids: list[str]) -> dict[str, Any] | None:
    """Find the best single mailbox across legacy rows for one phone identity (backward-compat)."""
    ids = [str(value) for value in candidate_ids if value]
    if not ids:
        return None
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM candidate_mailboxes WHERE candidate_id=ANY(%s)
               ORDER BY (connection_status='CONNECTED') DESC,
                        monitoring_enabled DESC,
                        (credential_ciphertext IS NOT NULL) DESC,
                        last_successful_sync_at DESC NULLS LAST,
                        updated_at DESC LIMIT 1""",
            (ids,),
        )
        rows = _rows(cur)
    return rows[0] if rows else None


def candidate_ids_with_mail(candidate_ids: list[str]) -> set[str]:
    """Which of these ids hold alerts or recruitment events.

    A person's history is asked for per id, and a person has an id per booking
    row -- twenty-five for one candidate -- while their mail sits under one or
    two of them. One query finds those, so the timeline stops making two
    queries for every booking row.
    """
    ids = [str(value) for value in candidate_ids if value]
    if not ids:
        return set()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT candidate_id FROM mail_monitoring_notifications WHERE candidate_id = ANY(%s)
               UNION
               SELECT candidate_id FROM ai_recruitment_events WHERE candidate_id = ANY(%s)""",
            (ids, ids),
        )
        return {str(row[0]) for row in cur.fetchall()}


def mailboxes_for_candidates(candidate_ids: list[str]) -> list[dict[str, Any]]:
    """Return ALL mailboxes across identity rows — supports multiple emails per candidate."""
    ids = [str(value) for value in candidate_ids if value]
    if not ids:
        return []
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM candidate_mailboxes WHERE candidate_id=ANY(%s)
               ORDER BY (connection_status='CONNECTED') DESC,
                        monitoring_enabled DESC,
                        (credential_ciphertext IS NOT NULL) DESC,
                        last_successful_sync_at DESC NULLS LAST,
                        updated_at DESC""",
            (ids,),
        )
        rows = _rows(cur)
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        key = str(row.get("email_address") or "").strip().casefold()
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        unique.append(row)
    return unique


#: A candidate at one of these stages has left the pipeline, so their Gmail is
#: history rather than something to monitor, chase or reconnect.
TERMINAL_CANDIDATE_STAGES = frozenset({"completed", "fail", "dropped"})


_TERMINAL_MEMO: tuple | None = None


def terminal_mailbox_ids(rows) -> set[str]:
    """Which of these mailboxes belong to a candidate who has left the pipeline.

    Takes rows that have already been fetched rather than querying: the mailbox
    overview is polled while syncs run and once starved the API worker, so this
    must not add a round trip to it. `rows` need only expose `id`,
    `candidate_id` and `canonical_candidate_id`.

    Stage lives in the candidate store, not in this schema, and a mailbox's
    candidate_id is frequently an alias -- 11 of 21 production mailboxes did not
    resolve through the identity-link column alone and needed
    `canonical_candidate_identity_id`. Every one of those was in_progress.

    So an unresolved mailbox is treated as ACTIVE, never terminal. Guessing the
    other way would silently stop monitoring a live candidate's mail, which is
    far worse than leaving a closed one listed.
    """
    global _TERMINAL_MEMO
    from features import candidate_store

    # The scheduler asks every few seconds and every health poll asks again;
    # the answer only changes when the candidate store or the mailboxes do.
    snapshot = candidate_store._load()
    shape = tuple(
        (str(row.get("id") or ""), str(row.get("candidate_id") or ""), str(row.get("canonical_candidate_id") or ""))
        for row in rows
    )
    memo = _TERMINAL_MEMO
    if memo is not None and memo[0] is snapshot and memo[1] == shape:
        return set(memo[2])
    with candidate_store.shared_read_snapshot():
        stages = {
            str(row.get("id")): str(row.get("stage") or "").strip().lower()
            for row in candidate_store.list_candidates(stage="all", month="all")
        }
        stage_by_mailbox: dict[str, str | None] = {}
        unresolved: list[str] = []
        for row in rows:
            mailbox_id = str(row.get("id") or "")
            candidate_id = str(row.get("candidate_id") or "")
            canonical_id = str(row.get("canonical_candidate_id") or "")
            stage = None
            for key in (canonical_id, candidate_id):
                if key and key in stages:
                    stage = stages[key]
                    break
            stage_by_mailbox[mailbox_id] = stage
            if stage is None and candidate_id:
                unresolved.append(candidate_id)
        # The alias column is not enough on its own; this is the resolver the
        # candidates page itself uses, asked once for every unresolved mailbox.
        # Asked one mailbox at a time it recomputed the whole candidate list
        # per mailbox: 19 s for 24 mailboxes, on every health poll.
        try:
            resolved = candidate_store.canonical_candidate_identity_ids(unresolved) if unresolved else {}
        except Exception:
            resolved = {}
    terminal: set[str] = set()
    for row in rows:
        mailbox_id = str(row.get("id") or "")
        stage = stage_by_mailbox.get(mailbox_id)
        candidate_id = str(row.get("candidate_id") or "")
        if stage is None and candidate_id and resolved.get(candidate_id):
            stage = stages.get(str(resolved[candidate_id]))
        if stage in TERMINAL_CANDIDATE_STAGES:
            terminal.add(mailbox_id)
    _TERMINAL_MEMO = (snapshot, shape, frozenset(terminal))
    return terminal


#: Google expires a refresh token seven days after consent while the OAuth app
#: is in Testing mode. Measured across 54 reconnects the median gap is 7.0 days,
#: which is what the countdown counts down to.
GMAIL_GRANT_DAYS = 7


def _relabel_legacy_expiry_errors(rows: list[dict[str, Any]]) -> None:
    """Show an expired grant recorded before 9 Sep under its real name.

    Until 29b60d9 the worker raised a plain RuntimeError for an expired or
    revoked grant, so a mailbox that failed then -- and has not synced since,
    e.g. because its candidate finished -- still reads "RuntimeError" while
    saying "Gmail authorization expired or was revoked". Read-time only.
    """
    for row in rows:
        message = str(row.get("last_error_message") or "").lower()
        if row.get("last_error_code") == "RuntimeError" and "authorization" in message and (
            "expired" in message or "revoked" in message
        ):
            row["last_error_code"] = "GmailAuthorizationExpired"


def _annotate_grant_expiry(rows: list[dict[str, Any]]) -> None:
    """Say whether grants still expire, and drop the deadline once they do not.

    Testing mode lets no mailbox sync past its seventh day after consent: up to
    11 Oct the longest gap across 24 mailboxes was 7.0 days. A sync more than a
    day beyond that is something Google allows only once the app is published,
    so from then on there is no deadline to count down to, and a working
    mailbox must not keep reappearing as "expiring" every week.
    """
    limit = timedelta(days=GMAIL_GRANT_DAYS + 1)
    published = any(
        row.get("authorized_at") and row.get("last_successful_sync_at")
        and row["last_successful_sync_at"] - row["authorized_at"] > limit
        for row in rows
    )
    for row in rows:
        row["grant_expires"] = not published
        if published:
            row["grant_expires_at"] = None


def _mailbox_health_rows(cur) -> list[dict[str, Any]]:
    cur.execute(
        """SELECT m.id,m.candidate_id,
                  COALESCE(l.canonical_candidate_id,m.candidate_id)
                    AS canonical_candidate_id,
                  m.email_address,m.connection_status,
                  m.monitoring_enabled,m.last_error_code,m.last_error_message,
                  m.last_successful_sync_at,m.updated_at,
                  a.authorized_at,
                  -- The moment the grant dies, decided here rather than in the
                  -- browser: a countdown that disagrees with the server about
                  -- when it reaches zero is worse than no countdown.
                  a.authorized_at + make_interval(days => %(grant_days)s)
                    AS grant_expires_at
           FROM candidate_mailboxes m
           LEFT JOIN candidate_identity_links l
             ON l.alias_candidate_id=m.candidate_id
           -- When this mailbox was last authorised, which is the only thing
           -- that predicts when its grant dies. The OAuth app is in Testing
           -- mode, so Google expires refresh tokens seven days after consent:
           -- measured across 54 reconnects the median gap is 7.0 days. There
           -- is no authorised-at column, and the audit log already records it.
           -- One pass over the log for every mailbox: a per-mailbox lookup
           -- scanned all of it once per mailbox (0.5 s for 24 mailboxes).
           LEFT JOIN (
             SELECT source_id, max(created_at) AS authorized_at
               FROM recruitment_audit_log
              WHERE action='MAILBOX_CONNECTED'
              GROUP BY source_id
           ) a ON a.source_id=m.id
           WHERE m.credential_ciphertext IS NOT NULL
             AND m.connection_status <> 'SUPERSEDED'
           ORDER BY m.updated_at DESC""",
        {"grant_days": GMAIL_GRANT_DAYS},
    )
    rows = _rows(cur)
    # Annotated, not filtered: the mailbox stays listed so its history and
    # Gmail linkage remain visible and reconnectable, but everything that
    # counts active work skips it. Derived from stage on every read, so
    # returning a candidate to in_progress restores monitoring with no
    # migration and no flag to remember to unset.
    terminal = terminal_mailbox_ids(rows)
    for row in rows:
        row["monitoring_excluded"] = str(row.get("id")) in terminal
    _relabel_legacy_expiry_errors(rows)
    _annotate_grant_expiry(rows)
    return rows


def offer_stage_rows() -> list[dict[str, Any]]:
    """Candidates the mail pipeline has moved to an offer stage, read-only.

    candidate_job_status is written only for high-confidence, validated,
    monotonic transitions (apply_candidate_job_status); these are the rows
    whose status says an offer exists. Keyed by canonical Candidate ID.
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT candidate_id, status, confidence, source_id,
                      updated_at::text AS updated_at
                 FROM candidate_job_status
                WHERE status IN ('Offer Received', 'Offer Accepted', 'Joining Confirmed',
                                 'Onboarding Started', 'Joined')"""
        )
        return _rows(cur)


def placement_offer_rows() -> list[dict[str, Any]]:
    """Offer cases that can still describe a placement, with their Candidate IDs.

    Read-only. VERIFIED cases, and PENDING_REVIEW ones whose CTC the AI read
    from the letter; ignored, rejected, duplicate and disputed cases are not
    offers. The placement fee (features/placement_fee.py) is worked out from
    the CTC stated here.
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT c.candidate_id,
                      COALESCE(l.canonical_candidate_id, c.candidate_id) AS canonical_candidate_id,
                      c.company_name, c.job_title, c.offered_ctc, c.currency,
                      c.offer_date::text AS offer_date, c.joining_date::text AS joining_date,
                      c.verification_status, c.confidence,
                      c.reviewed_by, c.reviewed_at::text AS reviewed_at,
                      c.updated_at::text AS updated_at
                 FROM offer_verification_cases c
                 LEFT JOIN candidate_identity_links l ON l.alias_candidate_id = c.candidate_id
                WHERE c.verification_status IN ('VERIFIED', 'PENDING_REVIEW')"""
        )
        return _rows(cur)


def mailbox_health_rows() -> list[dict[str, Any]]:
    """Return credential-free mailbox state for lightweight health polling."""
    with get_connection() as conn, conn.cursor() as cur:
        return _mailbox_health_rows(cur)


def mailbox_overview_rows() -> list[dict[str, Any]]:
    """Return every active mailbox and its counters without exposing credentials.

    This is intentionally a bulk operation for the dashboard.  The old client
    loaded up to 500 candidates and then called the single-candidate mailbox
    endpoint once per candidate, which made the initial render depend on
    hundreds of HTTP round trips.

    Keep the server-side implementation bulk as well.  Opening one PostgreSQL
    connection and running three queries per mailbox made this endpoint issue
    37 sequential connections for 18 production mailboxes.  The UI polls this
    view while a sync is active, so those requests overlapped and starved the
    single API worker.  Four set-oriented queries on one connection keep the
    cost bounded as the mailbox count grows.
    """
    with get_connection() as conn, conn.cursor() as cur:
        mailboxes = _mailbox_health_rows(cur)
        mailbox_ids = [str(mailbox["id"]) for mailbox in mailboxes]
        if not mailbox_ids:
            return []

        predicate, params = qualified_event_sql("e")
        cur.execute(
            f"""SELECT m.mailbox_id,
              count(*) FILTER(WHERE {predicate}) important_emails,
              count(*) FILTER(WHERE e.primary_status IN('SELECTED','FINAL_SELECTION_CONFIRMED') AND {predicate}) selection_events,
              count(*) FILTER(WHERE e.primary_status IN('OFFER_INDICATION','OFFER_IN_PROGRESS','OFFER_APPROVED','OFFER_LETTER_RECEIVED','APPOINTMENT_LETTER_RECEIVED','OFFER_ACCEPTED') AND {predicate}) offer_events,
              count(*) FILTER(WHERE e.primary_status='OFFER_LETTER_RECEIVED' AND {predicate}) offer_letters
              FROM ai_recruitment_events e
              JOIN mailbox_messages m ON m.id=e.mailbox_message_id
              WHERE m.mailbox_id=ANY(%s)
              GROUP BY m.mailbox_id""",
            params * 4 + [mailbox_ids],
        )
        # Every count needs an event, so the walk starts from the events and
        # looks each message up by id; starting from the messages read the whole
        # mail archive on every poll. A mailbox with no events gets no row here
        # and reads as zero below, exactly as before.
        event_stats = {str(row["mailbox_id"]): row for row in _rows(cur)}

        cur.execute(
            """SELECT gmail_account_id AS mailbox_id,count(*) AS pending_reviews
              FROM mail_monitoring_notifications
              WHERE gmail_account_id=ANY(%s)
                AND priority='review_required'
                AND NOT is_reviewed
                AND dismissed_at IS NULL
                AND COALESCE(booking_status,'') <> 'Historical Skipped'
              GROUP BY gmail_account_id""",
            (mailbox_ids,),
        )
        pending_reviews = {
            str(row["mailbox_id"]): int(row["pending_reviews"] or 0)
            for row in _rows(cur)
        }

        # Each mailbox's newest job. Sorting the whole job history to find it
        # spilled 77k rows to disk (0.7 s on every overview poll); taking the
        # newest time per mailbox first leaves one row each to sort.
        cur.execute(
            """SELECT DISTINCT ON (j.mailbox_id)
              j.mailbox_id,j.id,j.status,j.job_type,j.created_at,j.started_at,j.completed_at,
              j.messages_fetched,j.messages_processed,j.events_detected,j.error_message
              FROM mailbox_sync_jobs j
              JOIN (
                SELECT mailbox_id,max(created_at) AS created_at
                  FROM mailbox_sync_jobs
                 WHERE mailbox_id=ANY(%s)
                 GROUP BY mailbox_id
              ) latest ON latest.mailbox_id=j.mailbox_id AND latest.created_at=j.created_at
              ORDER BY j.mailbox_id,j.created_at DESC""",
            (mailbox_ids,),
        )
        latest_jobs = {str(row["mailbox_id"]): row for row in _rows(cur)}

    result = []
    for mailbox in mailboxes:
        mailbox_id = str(mailbox["id"])
        aggregate = event_stats.get(mailbox_id) or {}
        stats = {
            "important_emails": int(aggregate.get("important_emails") or 0),
            "selection_events": int(aggregate.get("selection_events") or 0),
            "offer_events": int(aggregate.get("offer_events") or 0),
            "offer_letters": int(aggregate.get("offer_letters") or 0),
            "pending_reviews": pending_reviews.get(mailbox_id, 0),
        }
        job = latest_jobs.get(mailbox_id)
        if job:
            stats.update({
                "latest_sync_job_id": job.get("id"),
                "latest_sync_status": job.get("status"),
                "latest_sync_job_type": job.get("job_type") or "INCREMENTAL_SYNC",
                "latest_sync_created_at": job.get("created_at"),
                "latest_sync_started_at": job.get("started_at"),
                "latest_sync_completed_at": job.get("completed_at"),
                "latest_sync_messages_fetched": job.get("messages_fetched") or 0,
                "latest_sync_messages_processed": job.get("messages_processed") or 0,
                "latest_sync_events_detected": job.get("events_detected") or 0,
                "latest_sync_error": job.get("error_message"),
            })
        result.append({"mailbox": mailbox, "stats": stats})
    return result


def mailboxes_due_for_watch_renewal(*, before: datetime, limit: int = 100) -> list[dict[str, Any]]:
    """Connected mailboxes whose Gmail push watch lapses before `before`.

    Unlike `mailbox_health_rows` this deliberately returns the credential
    ciphertext, because renewing a watch means calling Google as that mailbox.

    A NULL expiration sorts first and is treated as due: it means the mailbox
    either predates watch tracking or its registration never completed, and both
    need a watch registered rather than skipped.
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM candidate_mailboxes
               WHERE credential_ciphertext IS NOT NULL
                 AND monitoring_enabled=true
                 AND connection_status='CONNECTED'
                 AND (gmail_watch_expiration IS NULL OR gmail_watch_expiration < %s)
               ORDER BY gmail_watch_expiration ASC NULLS FIRST
               LIMIT %s""",
            (before, limit),
        )
        return _rows(cur)


def mailbox_by_id(mailbox_id: str) -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM candidate_mailboxes WHERE id=%s", (mailbox_id,))
        rows = _rows(cur)
    return rows[0] if rows else None


def mailbox_by_email(email_address: str) -> dict[str, Any] | None:
    """Resolve a connected mailbox for a Gmail Pub/Sub emailAddress."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM candidate_mailboxes
               WHERE lower(email_address)=lower(%s) AND monitoring_enabled=true
               ORDER BY (connection_status='CONNECTED') DESC, updated_at DESC LIMIT 1""",
            (str(email_address or "").strip(),),
        )
        rows = _rows(cur)
    return rows[0] if rows else None


def upsert_mailbox(candidate_id: str, email: str, **fields: Any) -> dict[str, Any]:
    mailbox_id = fields.pop("id", None) or _id()
    supplied_identity_ids = fields.pop("identity_ids", None)
    email = str(email or "").strip().lower()
    with get_connection() as conn, conn.cursor() as cur:
        # Reconnecting through a legacy candidate alias must reuse the Gmail
        # mailbox already attached to the same verified person identity.
        cur.execute(
            "SELECT canonical_candidate_id FROM candidate_identity_links WHERE alias_candidate_id=%s",
            (candidate_id,),
        )
        identity = cur.fetchone()
        canonical_id = str(identity[0]) if identity and identity[0] else str(candidate_id)
        cur.execute(
            "SELECT alias_candidate_id FROM candidate_identity_links WHERE canonical_candidate_id=%s",
            (canonical_id,),
        )
        identity_ids = {canonical_id, str(candidate_id), *(str(value[0]) for value in cur.fetchall())}
        if supplied_identity_ids:
            identity_ids.update(str(value) for value in supplied_identity_ids if value)
        cur.execute(
            """SELECT * FROM candidate_mailboxes
               WHERE candidate_id=ANY(%s) AND lower(email_address)=lower(%s)
               ORDER BY (connection_status='CONNECTED') DESC,
                        monitoring_enabled DESC,
                        (credential_ciphertext IS NOT NULL) DESC,
                        last_successful_sync_at DESC NULLS LAST,
                        updated_at DESC LIMIT 1 FOR UPDATE""",
            (list(identity_ids), email),
        )
        existing = _rows(cur)
        if existing:
            cur.execute(
                """UPDATE candidate_mailboxes SET monitoring_enabled=COALESCE(%s,monitoring_enabled),
                     connection_status=%s,
                     credential_ciphertext=COALESCE(%s,credential_ciphertext),
                     updated_at=now() WHERE id=%s RETURNING *""",
                (
                    fields.get("monitoring_enabled"),
                    fields.get("connection_status", "PENDING"),
                    fields.get("credential_ciphertext"),
                    existing[0]["id"],
                ),
            )
            return _rows(cur)[0]
        cur.execute("""
            INSERT INTO candidate_mailboxes(id,candidate_id,provider,email_address,connection_type,monitoring_enabled,connection_status,credential_ciphertext,created_at,updated_at)
            VALUES(%s,%s,'gmail',%s,'oauth2',%s,%s,%s,now(),now())
            ON CONFLICT(candidate_id, lower(email_address)) DO UPDATE SET
              monitoring_enabled=EXCLUDED.monitoring_enabled, connection_status=EXCLUDED.connection_status,
              credential_ciphertext=COALESCE(EXCLUDED.credential_ciphertext,candidate_mailboxes.credential_ciphertext), updated_at=now()
            RETURNING *
        """, (mailbox_id,candidate_id,email,bool(fields.get("monitoring_enabled",False)),fields.get("connection_status","PENDING"),fields.get("credential_ciphertext")))
        row=_rows(cur)[0]
        cur.execute("SELECT candidate_id FROM candidate_mailboxes WHERE lower(email_address)=lower(%s) AND NOT (candidate_id=ANY(%s)) LIMIT 1",(email,list(identity_ids)));duplicate=cur.fetchone()
        if duplicate:
            cur.execute("""INSERT INTO recruitment_review_flags(id,candidate_id,flag_type,severity,details,created_at)
              VALUES(%s,%s,'POSSIBLE_DUPLICATE_CANDIDATE','HIGH',%s::jsonb,now()) ON CONFLICT(candidate_id,event_id,flag_type) DO NOTHING""",(_id(),candidate_id,json.dumps({'matching_candidate_id':duplicate[0],'reason':'same_mailbox_email'})))
        return row


def supersede_duplicate_mailboxes(
    candidate_ids: list[str], email_address: str, keep_mailbox_id: str,
) -> int:
    """Disable stale copies of one mailbox across legacy rows for the same person."""
    ids = [str(value) for value in candidate_ids if value]
    if not ids:
        return 0
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE candidate_mailboxes
               SET monitoring_enabled=false,
                   connection_status='SUPERSEDED',
                   next_sync_at=NULL,
                   last_error_code=NULL,
                   last_error_message=NULL,
                   updated_at=now()
               WHERE candidate_id=ANY(%s)
                 AND lower(email_address)=lower(%s)
                 AND id<>%s""",
            (ids, str(email_address or "").strip(), keep_mailbox_id),
        )
        return int(cur.rowcount or 0)


def update_mailbox(mailbox_id: str, values: dict[str, Any]) -> dict[str, Any]:
    allowed={"monitoring_enabled","connection_status","credential_ciphertext","sync_cursor","provider_history_id","last_sync_attempt_at","last_successful_sync_at","next_sync_at","failed_sync_count","last_error_code","last_error_message","gmail_watch_expiration","gmail_watch_topic","last_push_history_id"}
    clean={k:v for k,v in values.items() if k in allowed}
    if not clean:
        return mailbox_by_id(mailbox_id) or {}
    assignments=", ".join(f"{k}=%s" for k in clean)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE candidate_mailboxes SET {assignments},updated_at=now() WHERE id=%s RETURNING *", (*clean.values(),mailbox_id))
        rows=_rows(cur)
    return rows[0] if rows else {}


def stage_gmail_messages_and_advance_cursor(
    mailbox_id: str, refs: list[dict[str, Any]], cursor: str | None,
) -> int:
    """Atomically persist every discovered Gmail ID, then advance its cursor."""
    unique_ids = list(dict.fromkeys(str(ref.get("id") or "") for ref in refs if ref.get("id")))
    with get_connection() as conn, conn.cursor() as cur:
        inserted = 0
        for provider_message_id in unique_ids:
            cur.execute(
                """INSERT INTO gmail_message_ingestion_queue(
                       id,mailbox_id,provider_message_id,source_history_id,discovery_source,status,discovered_at,updated_at)
                   VALUES(%s,%s,%s,%s,'GMAIL_HISTORY','QUEUED',now(),now())
                   ON CONFLICT(mailbox_id,provider_message_id) DO NOTHING""",
                (_id(), mailbox_id, provider_message_id, cursor),
            )
            inserted += int(cur.rowcount or 0)
        cur.execute(
            """UPDATE candidate_mailboxes SET provider_history_id=%s,sync_cursor=%s,
                 updated_at=now() WHERE id=%s""",
            (cursor, cursor, mailbox_id),
        )
    return inserted


def stage_gmail_messages(
    mailbox_id: str, refs: list[dict[str, Any]], *, discovery_source: str = "RECOVERY_AUDIT",
    source_history_id: str | None = None,
) -> int:
    """Durably stage explicitly selected Gmail IDs without changing the cursor."""
    unique_ids = list(dict.fromkeys(str(ref.get("id") or "") for ref in refs if ref.get("id")))
    with get_connection() as conn, conn.cursor() as cur:
        inserted = 0
        for provider_message_id in unique_ids:
            cur.execute(
                """INSERT INTO gmail_message_ingestion_queue(
                       id,mailbox_id,provider_message_id,source_history_id,discovery_source,status,discovered_at,updated_at)
                   VALUES(%s,%s,%s,%s,%s,'QUEUED',now(),now())
                   ON CONFLICT(mailbox_id,provider_message_id) DO NOTHING""",
                (_id(), mailbox_id, provider_message_id, source_history_id, discovery_source),
            )
            inserted += int(cur.rowcount or 0)
    return inserted


def claim_gmail_ingestion(mailbox_id: str, *, limit: int) -> list[dict[str, Any]]:
    """Claim a bounded durable batch, recovering rows abandoned by a crash."""
    lease_minutes = max(1, min(30, int(os.getenv("AI_MAIL_INGESTION_LEASE_MINUTES", "5"))))
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE gmail_message_ingestion_queue SET status='QUEUED',started_at=NULL,updated_at=now(),
                 last_error_message='Recovered after interrupted processing'
               WHERE mailbox_id=%s AND status='RUNNING'
                 AND updated_at<now()-(%s||' minutes')::interval""",
            (mailbox_id, lease_minutes),
        )
        cur.execute(
            """SELECT id FROM gmail_message_ingestion_queue
               WHERE mailbox_id=%s AND status='QUEUED'
               ORDER BY discovered_at,id FOR UPDATE SKIP LOCKED LIMIT %s""",
            (mailbox_id, max(1, min(int(limit), 500))),
        )
        ids = [row[0] for row in cur.fetchall()]
        if not ids:
            return []
        cur.execute(
            """UPDATE gmail_message_ingestion_queue SET status='RUNNING',attempts=attempts+1,
                 started_at=now(),updated_at=now() WHERE id=ANY(%s) RETURNING *""",
            (ids,),
        )
        rows = _rows(cur)
    order = {value: index for index, value in enumerate(ids)}
    return sorted(rows, key=lambda row: order[row["id"]])


def finish_gmail_ingestion(
    ingestion_id: str, *, status: str, error: Exception | None = None, max_attempts: int = 5,
) -> str:
    """Complete, tombstone, or safely requeue one staged Gmail message."""
    requested = str(status).upper()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT attempts FROM gmail_message_ingestion_queue WHERE id=%s FOR UPDATE", (ingestion_id,))
        row = cur.fetchone()
        attempts = int(row[0] if row else max_attempts)
        final = requested
        if requested == "QUEUED" and attempts >= max_attempts:
            final = "DEAD_LETTER"
        cur.execute(
            """UPDATE gmail_message_ingestion_queue SET status=%s,
                 completed_at=CASE WHEN %s IN ('COMPLETED','DELETED','DEAD_LETTER') THEN now() ELSE NULL END,
                 started_at=CASE WHEN %s='QUEUED' THEN NULL ELSE started_at END,
                 last_error_code=%s,last_error_message=%s,updated_at=now() WHERE id=%s""",
            (final, final, final, type(error).__name__ if error else None, str(error)[:400] if error else None, ingestion_id),
        )
    return final


def pending_gmail_ingestion_count(mailbox_id: str) -> int:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM gmail_message_ingestion_queue WHERE mailbox_id=%s AND status IN ('QUEUED','RUNNING')",
            (mailbox_id,),
        )
        row = cur.fetchone()
    return int(row[0] if row else 0)


def record_pubsub_delivery(
    pubsub_message_id: str, *, subscription: str, email_address: str,
    history_id: str, mailbox_id: str | None, status: str,
    error_code: str | None = None,
) -> bool:
    """Persist the push envelope; False means Google retried an existing ID."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO gmail_pubsub_deliveries(pubsub_message_id,subscription,email_address,
                 history_id,mailbox_id,delivery_status,error_code,received_at,processed_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,now(),CASE WHEN %s='QUEUED' THEN now() ELSE NULL END)
               ON CONFLICT(pubsub_message_id) DO NOTHING RETURNING pubsub_message_id""",
            (pubsub_message_id, subscription, email_address, history_id, mailbox_id, status, error_code, status),
        )
        return cur.fetchone() is not None


def enqueue_sync(mailbox_id: str, *, requested_by: str, scheduled_for: datetime | None=None) -> dict[str, Any]:
    job_id=_id()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM mailbox_sync_jobs WHERE mailbox_id=%s AND status IN('QUEUED','RUNNING') ORDER BY created_at DESC LIMIT 1 FOR UPDATE",(mailbox_id,))
        existing=_rows(cur) if cur.description else []
        if existing:return existing[0]
        cur.execute("""INSERT INTO mailbox_sync_jobs(id,mailbox_id,status,scheduled_for,requested_by,created_at)
          VALUES(%s,%s,'QUEUED',%s,%s,now()) RETURNING *""",(job_id,mailbox_id,scheduled_for or now(),requested_by))
        return _rows(cur)[0]


def enqueue_historical_rescan(mailbox_id: str, *, requested_by: str, range_start: date, range_end: date) -> dict[str, Any]:
    job_id = _id()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM mailbox_sync_jobs WHERE mailbox_id=%s AND job_type='HISTORICAL_RESCAN' AND status IN('QUEUED','RUNNING') ORDER BY created_at DESC LIMIT 1 FOR UPDATE", (mailbox_id,))
        existing = _rows(cur) if cur.description else []
        if existing:
            return existing[0]
        cur.execute("""INSERT INTO mailbox_sync_jobs(id,mailbox_id,status,scheduled_for,requested_by,job_type,range_start,range_end,created_at)
          VALUES(%s,%s,'QUEUED',now(),%s,'HISTORICAL_RESCAN',%s,%s,now()) RETURNING *""",
          (job_id, mailbox_id, requested_by, range_start, range_end))
        return _rows(cur)[0]


def claim_job() -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT j.id FROM mailbox_sync_jobs j WHERE j.status='QUEUED' AND j.scheduled_for<=now()
          AND NOT EXISTS(SELECT 1 FROM mailbox_sync_jobs active WHERE active.mailbox_id=j.mailbox_id AND active.status='RUNNING')
          ORDER BY j.scheduled_for FOR UPDATE OF j SKIP LOCKED LIMIT 1""")
        row=cur.fetchone()
        if not row:return None
        cur.execute("UPDATE mailbox_sync_jobs SET status='RUNNING',started_at=now(),attempts=attempts+1 WHERE id=%s RETURNING *",(row[0],))
        return _rows(cur)[0]


def recover_interrupted_jobs() -> int:
    """Requeue jobs that belonged to a previous backend process."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE mailbox_sync_jobs SET status='QUEUED',scheduled_for=now(),
          started_at=NULL,completed_at=NULL,error_message='Backend restarted; job resumed automatically'
          WHERE status='RUNNING'""")
        return int(cur.rowcount or 0)


def finish_job(job_id: str, *, status: str, counts: dict[str,int]|None=None, error: str|None=None) -> None:
    c=counts or {}
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE mailbox_sync_jobs SET status=%s,completed_at=now(),messages_fetched=%s,messages_processed=%s,
          events_detected=%s,error_message=%s WHERE id=%s""",(status,c.get('fetched',0),c.get('processed',0),c.get('events',0),error,job_id))


def retry_job(job_id:str,*,delay_minutes:int,error:str,max_attempts:int=5)->str:
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute("SELECT attempts FROM mailbox_sync_jobs WHERE id=%s FOR UPDATE",(job_id,));row=cur.fetchone();attempts=int(row[0] if row else max_attempts)
        status='DEAD_LETTER' if attempts>=max_attempts else 'QUEUED'
        cur.execute("UPDATE mailbox_sync_jobs SET status=%s,scheduled_for=now()+(%s||' minutes')::interval,completed_at=CASE WHEN %s='DEAD_LETTER' THEN now() ELSE NULL END,error_message=%s WHERE id=%s",(status,delay_minutes,status,error,job_id))
    return status


def insert_message(mailbox: dict[str,Any], message: dict[str,Any], score: float) -> tuple[dict[str,Any],bool]:
    mid=_id()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO mailbox_messages(id,mailbox_id,candidate_id,provider_message_id,provider_thread_id,sender_name,sender_email,
          recipient_email,subject,sent_at,message_hash,body_hash,recruitment_relevance_score,processing_status,body_text,html_body_text,
          authentication_results,received_spf,rfc_message_id,message_direction,gmail_label_ids,to_metadata,
          reply_to_email,return_path_email,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'FILTERED',%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,now(),now())
          ON CONFLICT(mailbox_id,provider_message_id) DO UPDATE SET
            body_text=COALESCE(NULLIF(EXCLUDED.body_text,''),mailbox_messages.body_text),
            html_body_text=COALESCE(NULLIF(EXCLUDED.html_body_text,''),mailbox_messages.html_body_text),
            body_hash=CASE WHEN NULLIF(EXCLUDED.body_text,'') IS NOT NULL THEN EXCLUDED.body_hash ELSE mailbox_messages.body_hash END,
            authentication_results=COALESCE(EXCLUDED.authentication_results,mailbox_messages.authentication_results),
            received_spf=COALESCE(EXCLUDED.received_spf,mailbox_messages.received_spf),
            reply_to_email=COALESCE(EXCLUDED.reply_to_email,mailbox_messages.reply_to_email),
            return_path_email=COALESCE(EXCLUDED.return_path_email,mailbox_messages.return_path_email),
            rfc_message_id=COALESCE(EXCLUDED.rfc_message_id,mailbox_messages.rfc_message_id),
            message_direction=COALESCE(EXCLUDED.message_direction,mailbox_messages.message_direction),
            gmail_label_ids=CASE WHEN EXCLUDED.gmail_label_ids<>'[]'::jsonb THEN EXCLUDED.gmail_label_ids ELSE mailbox_messages.gmail_label_ids END,
            to_metadata=CASE WHEN EXCLUDED.to_metadata<>'[]'::jsonb THEN EXCLUDED.to_metadata ELSE mailbox_messages.to_metadata END,
            recruitment_relevance_score=GREATEST(COALESCE(mailbox_messages.recruitment_relevance_score,0),EXCLUDED.recruitment_relevance_score),updated_at=now()
          RETURNING *, (xmax = 0) AS was_created""",
          (mid,mailbox['id'],mailbox['candidate_id'],message['provider_message_id'],message.get('provider_thread_id'),message.get('sender_name'),message.get('sender_email'),message.get('recipient_email'),message.get('subject'),message.get('sent_at'),message['message_hash'],message['body_hash'],score,message.get('body'),message.get('html_body'),message.get('authentication_results'),message.get('received_spf'),message.get('rfc_message_id'),message.get('message_direction'),json.dumps(message.get('gmail_label_ids') or []),json.dumps(message.get('to_metadata') or []),message.get('reply_to_email'),message.get('return_path_email')))
        rows=_rows(cur) if cur.description else []
    if not rows:return {},False
    row=rows[0];created=bool(row.pop('was_created',False));return row,created


def mark_reprocessed(message_id: str, previous_status: str | None, new_status: str, reason: str) -> None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE mailbox_messages SET previous_processing_status=%s,processing_status=%s,
          reprocessed_at=now(),reprocessing_reason=%s,reprocessing_prompt_version='recruitment_email_status_extraction_v3',
          semantic_classifier_version='v3',updated_at=now()
          WHERE id=%s""", (previous_status,new_status,reason,message_id))


def stored_message(mailbox_id: str, provider_message_id: str) -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM mailbox_messages WHERE mailbox_id=%s AND provider_message_id=%s", (mailbox_id,provider_message_id))
        rows=_rows(cur)
    return rows[0] if rows else None


#: Operations time. "Today" means the operator's day, not UTC's.
_QUEUE_TIMEZONE = "Asia/Kolkata"

#: When a mail became this pipeline's work.
#:
#: Usually that is when it was sent, but mail does not always reach us as it is
#: written. A mailbox reconnects after its token expired, a Gmail history gap is
#: backfilled, a sync catches up -- and a batch lands carrying a `sent_at` from
#: days ago. Such a mail has never been read, never been classified, and may
#: describe something that has not happened yet, so as far as the queue is
#: concerned it arrived when we received it, not when it was written.
#:
#: Bounded by how stale it already was on arrival, because a genuine archive
#: sweep also lands with a recent `created_at`. Without that bound, importing an
#: old mailbox would promote thousands of dead mails ahead of live ones and
#: recreate the exact stall this tiering exists to prevent.
_QUEUE_ARRIVAL_SQL = """CASE
      WHEN COALESCE(sent_at,created_at) >= created_at-(%s||' days')::interval
        THEN GREATEST(COALESCE(sent_at,created_at),created_at)
      ELSE COALESCE(sent_at,created_at) END"""

#: A job board addresses nobody: it blasts vacancies, and its subjects say
#: "interview" as often as a real invitation does. 1,231 of the 2,082 mails
#: queued on 2026-09-16 were this shape. Naming them is what lets the tier below
#: promote an invitation without promoting the catalogue it arrived beside.
_JOB_BOARD_SQL = (
    r"(sender_email ~* '(naukri|hirist|indeed|shine|foundit|monster|timesjobs|jobrapido|"
    "ambitionbox|flexjobs|ziprecruiter|glassdoor|jobalert)'"
    r" OR subject ~* '^(\W*)?job \||job alert|top .*(jobs|roles)|apply now|jobs? (for|picked)')"
)

#: An interview or an assessment has an hour attached to it, so it is worth
#: nothing once that hour passes. Measured on the production queue, mail whose
#: subject names one and whose sender is not a job board averaged 0.59
#: recruitment relevance against 0.01 for the noise -- 144 mails out of 2,082.
_TIME_CRITICAL_SQL = (
    "(subject ~* '(interview|assessment|coding test|online test|walk-?in)' AND NOT "
    + _JOB_BOARD_SQL + ")"
)

#: Tier 0 cannot wait, tier 1 just arrived, tier 2 is the rest of today, tier 3
#: is history. Tier 0 is deliberately narrow: recent, and about this person's
#: own interview or test.
_TIER_SQL = f"""CASE
      WHEN {_QUEUE_ARRIVAL_SQL} >= now()-(%s||' days')::interval AND {_TIME_CRITICAL_SQL} THEN 0
      WHEN {_QUEUE_ARRIVAL_SQL} >= now()-(%s||' hours')::interval THEN 1
      WHEN {_QUEUE_ARRIVAL_SQL} >= (date_trunc('day', now() AT TIME ZONE %s) AT TIME ZONE %s) THEN 2
      ELSE 3 END"""

#: Rotates across claims so one in every `_backlog_share()` goes to history.
#: Process-local, which is enough: the worker is one process, and several
#: workers would each keep their own rotation and still average the same split.
_claim_rotation = itertools.count()


def _live_mail_window_hours() -> int:
    """How recent a mail must be to count as just-arrived (tier 1).

    Two hours. A mail that lands now must reach the model in minutes, and the
    only way to promise that is a tier small enough to be nearly empty: at ~50
    messages/hour of throughput, two hours of arrivals is a handful of rows.
    """
    try:
        return max(1, min(720, int(os.getenv("AI_MAIL_LIVE_WINDOW_HOURS", "2"))))
    except (TypeError, ValueError):
        return 2


def _ingest_freshness_days() -> int:
    """How stale a mail may already be on arrival and still count as new work.

    Three days. Measured against the production queue on 2026-09-10, where
    2,456 mails were claimable: three days promotes 49 of them and leaves 2,405
    in history, including the 116 ingested that same day whose `sent_at` ran
    back to 2026-08-27. It is wide enough to cover a mailbox that reconnects
    after a weekend, and narrow enough that the promoted set drains in about an
    hour at the measured 54 analyses/hour.

    Zero disables the promotion entirely and restores tiering by `sent_at`.
    """
    try:
        return max(0, min(30, int(os.getenv("AI_MAIL_INGEST_FRESHNESS_DAYS", "3"))))
    except (TypeError, ValueError):
        return 3


def _time_critical_days() -> int:
    """How recently an interview or assessment mail must have arrived to lead.

    Three days. An invitation for tomorrow can arrive today, and a reminder for
    today can arrive overnight; beyond that the hour it names has usually gone,
    and promoting it would only push live mail behind history again.
    """
    try:
        return max(1, min(30, int(os.getenv("AI_MAIL_TIME_CRITICAL_DAYS", "3"))))
    except (TypeError, ValueError):
        return 3


def _backlog_share() -> int:
    """One claim in N is spent on history, so it can never starve.

    Five by default -- 80% of capacity to live and today's mail, 20% to the
    backlog. The backlog is never excluded from a claim either: when no live
    mail is waiting the ordinary turns fall through to it as well, so the split
    is a floor on history's share, not a ceiling.
    """
    try:
        return max(2, min(50, int(os.getenv("AI_MAIL_BACKLOG_SHARE", "5"))))
    except (TypeError, ValueError):
        return 5


def _busy_backlog_percent() -> int:
    """History's share while it is deep enough to need one.

    Thirty percent. The backlog cleared at 20% too slowly to matter -- 1,861
    mails at one turn in five -- and every point taken from live mail is a point
    of delay for an interview, so this is a lift rather than a reversal, and it
    lasts only while the backlog is deep.
    """
    try:
        return max(10, min(60, int(os.getenv("AI_MAIL_BACKLOG_BUSY_PERCENT", "30"))))
    except (TypeError, ValueError):
        return 30


def _backlog_relief_below() -> int:
    """How small history has to get before its share returns to normal."""
    try:
        return max(50, min(10000, int(os.getenv("AI_MAIL_BACKLOG_RELIEF_BELOW", "500"))))
    except (TypeError, ValueError):
        return 500


def _backlog_percent(history_waiting: int | None = None) -> int:
    """History's share of claims, lifted only while history is deep.

    The lift is measured, not scheduled: the claim counts what is actually
    waiting in tier 3 and the share follows it, so it returns to normal by
    itself the moment the backlog is down. Nothing has to remember to undo it.
    """
    normal = max(2, round(100 / _backlog_share()))
    if history_waiting is None or history_waiting < _backlog_relief_below():
        return normal
    return max(normal, _busy_backlog_percent())


def _claim_prefers_backlog(history_waiting: int | None = None) -> bool:
    """Whether this turn goes to history first, spread evenly across turns.

    A share of 20% falls on every fifth turn and 30% on turns 3, 6 and 9 of
    every ten -- never bunched, because a clump of history turns is exactly the
    delay live mail cannot afford.
    """
    percent = _backlog_percent(history_waiting)
    turn = next(_claim_rotation)
    return (turn + 1) * percent // 100 > turn * percent // 100


def _max_ai_attempts() -> int:
    """Attempts before a message is parked terminally rather than requeued.

    Twelve. This existed for weeks without a single caller, so nothing ever
    stopped: one mail reached 43 attempts, and on 2026-09-16 the 559 messages
    carrying a retry count had consumed 4,731 model runs between them -- most of
    the pipeline's capacity spent re-reading mail it had already failed to read.
    """
    try:
        return max(3, min(50, int(os.getenv("AI_MAIL_MAX_AI_ATTEMPTS", "12"))))
    except (TypeError, ValueError):
        return 12


#: Outcomes that are a verdict about the mail, not a failure to read it.
#:
#: The evidence guard fires when the quoted evidence does not support the
#: transition the model claimed; relevance-unresolved means the pipeline could
#: not establish the mail is recruitment at all. Neither is transient: the same
#: mail, the same model and the same prompt reach the same answer, so a retry
#: is a re-run of a question already answered.
#:
#: Measured on the production queue, 2026-09-17: 408 messages carried
#: EVIDENCE_DOES_NOT_ENTAIL_TRANSITION at an average of 5.7 attempts each and
#: exactly one had ever come back from it; 156 carried
#: RECRUITMENT_RELEVANCE_UNRESOLVED, average 6.4 attempts, and none had. That is
#: roughly 3,200 model runs spent, with thousands more scheduled, at a recovery
#: rate of one in 565 -- against a pipeline that manages about 900 runs a day.
#:
#: EVIDENCE_NOT_ENTAILED is the same verdict under the name the agent has used
#: since 6 Nov 2026 (f22c7cf). Missing from this set, it was budgeted like a
#: transient failure: on 12 Nov an Altimetrik interview reminder, read as
#: SELECTED by both models and refused by the evidence check each time, was on
#: its fourth of twelve runs with the same answer every time.
DETERMINISTIC_AI_FAILURE_CODES = frozenset({
    "EVIDENCE_DOES_NOT_ENTAIL_TRANSITION",
    "EVIDENCE_NOT_ENTAILED",
    "RECRUITMENT_RELEVANCE_UNRESOLVED",
})


def _deterministic_ai_attempts() -> int:
    """Attempts allowed for a verdict rather than a failure.

    Two, not one: a node answers deterministically for a given model load, so a
    second attempt can land on a different node and legitimately differ. Two
    keeps that chance and stops there, which is where the measured recovery
    rate said the value had already run out.
    """
    try:
        return max(1, min(12, int(os.getenv("AI_MAIL_DETERMINISTIC_ATTEMPTS", "2"))))
    except (TypeError, ValueError):
        return 2


def claim_ai_messages(limit: int = 1, *, lease_seconds: int = 150) -> list[dict[str, Any]]:
    """Lease queued semantic work so crashes/timeouts cannot lose or duplicate it."""
    with get_connection() as conn, conn.cursor() as cur:
        # No semantic outcome may be abandoned in a terminal manual-review
        # bucket.  Leases are reclaimed as retry work and exponential backoff
        # controls load; retry count is diagnostic, not a reason to lose mail.
        cur.execute("""UPDATE mailbox_messages SET processing_status='AI_QUEUED',ai_lease_expires_at=NULL,
              updated_at=now(),ai_last_error_code='LEASE_EXPIRED'
            WHERE processing_status='AI_RUNNING' AND ai_lease_expires_at<now()""")
        # Mail already past the attempt cap is parked here rather than analysed
        # once more and parked afterwards. When the cap was first enforced, 120
        # of the 2,082 queued messages were already over it; making each of them
        # spend one more model run to learn that would have cost most of a day
        # of capacity that live mail needed.
        cur.execute("""UPDATE mailbox_messages SET processing_status='AI_PROCESSING_FAILED',
              ai_last_error_code='AI_ATTEMPTS_EXHAUSTED',ai_retry_after=NULL,ai_lease_expires_at=NULL,
              updated_at=now()
            WHERE processing_status IN ('AI_QUEUED','AI_RETRY_PENDING') AND ai_retry_count>=%s""",
            (_max_ai_attempts(),))
        # The same argument for the smaller budget: a mail already past it
        # would otherwise spend one more model run to be told again what it was
        # told the first two times. Its own reason is kept -- that is what makes
        # the parked set readable afterwards.
        cur.execute("""UPDATE mailbox_messages SET processing_status='AI_PROCESSING_FAILED',
              ai_retry_after=NULL,ai_lease_expires_at=NULL,updated_at=now()
            WHERE processing_status IN ('AI_QUEUED','AI_RETRY_PENDING')
              AND ai_last_error_code=ANY(%s) AND ai_retry_count>=%s""",
            (sorted(DETERMINISTIC_AI_FAILURE_CODES),
             min(_deterministic_ai_attempts(), _max_ai_attempts())))
        # Live mail first, then the backlog -- each oldest-first within itself.
        #
        # Strict `ORDER BY sent_at ASC` is FIFO over the whole table, so a large
        # historical backlog blocks the head of the queue and today's mail waits
        # behind all of it. On 2026-09-09 that stopped Mail Alerts dead: 3,403
        # messages were queued, 2,871 of them older than two days, and the 117
        # mails that arrived after 11:00 sat untouched behind them. Nothing was
        # broken -- ingestion, classification, notifications and the API were all
        # healthy -- there was simply nothing new to show, and at ~174/hour it
        # would have been about twenty hours before live mail was even reached.
        #
        # Recent mail is therefore claimed first. The backlog still drains,
        # because it is claimed whenever no live mail is waiting, and inbound
        # (~300/day) sits well under capacity. COALESCE guards a null sent_at,
        # which would otherwise make the tier NULL and sort to the very front.
        # Three tiers, and one claim in five reserved for history.
        #
        # Ordering by tier alone would let a large backlog wait forever behind
        # steady arrivals; ordering by age alone is what stalled Mail Alerts for
        # six hours on 2026-09-09. So most turns take the newest tier available
        # and every fifth turn takes history first. Neither side can starve: the
        # backlog has a guaranteed share, and a history turn still falls through
        # to live mail when nothing old is waiting, because no tier is filtered
        # out of the claim.
        #
        # FIFO is preserved inside each tier -- `sent_at ASC` after the tier --
        # so a thread is still processed in the order it arrived.
        #
        # A tier is decided by when the mail reached us, not only by when it
        # was written -- see `_QUEUE_ARRIVAL_SQL`. A candidate's HCLTech
        # interview was missed because those two are not the same thing. The
        # invitation was sent on 2026-09-08 and ingested on 2026-09-10; tiering
        # on `sent_at` alone filed a mail we had owned for four minutes as
        # history, at rank 2279 of 2456. At ~60 analyses/hour the model would
        # have reached it about 33 hours later -- a full day after the 12:00
        # interview it was announcing.
        live_hours=_live_mail_window_hours()
        fresh_days=_ingest_freshness_days()
        critical_days=_time_critical_days()
        tier=_TIER_SQL
        tier_params=(fresh_days,critical_days,fresh_days,live_hours,fresh_days,_QUEUE_TIMEZONE,_QUEUE_TIMEZONE)
        # How deep history actually is, read rather than assumed: the share it
        # gets follows this number, so the lift ends by itself once the backlog
        # is down and nothing has to remember to undo it.
        cur.execute(f"""SELECT count(*) FROM mailbox_messages
              WHERE processing_status IN ('AI_QUEUED','AI_RETRY_PENDING')
                AND COALESCE(ai_retry_after,now())<=now()
                AND ({tier})=3""",tier_params)
        history_waiting=int(cur.fetchone()[0] or 0)
        if _claim_prefers_backlog(history_waiting):
            # Even the turn reserved for history yields to an interview or an
            # assessment that has just arrived: the backlog will still be there
            # in an hour, and the interview will not.
            order=f"({tier} = 0) DESC,({tier} = 3) DESC,{tier} ASC"
            order_params=tier_params*3
        else:
            order=f"{tier} ASC"
            order_params=tier_params
        cur.execute(f"""SELECT id FROM mailbox_messages
          WHERE processing_status IN ('AI_QUEUED','AI_RETRY_PENDING')
            AND COALESCE(ai_retry_after,now())<=now()
          ORDER BY {order},sent_at ASC,id
          FOR UPDATE SKIP LOCKED LIMIT %s""",
          order_params+(max(1,min(limit,20)),))
        ids=[row[0] for row in cur.fetchall()]
        if not ids:return []
        cur.execute("""UPDATE mailbox_messages m SET processing_status='AI_RUNNING',
              ai_lease_expires_at=now()+(%s||' seconds')::interval,updated_at=now()
            FROM candidate_mailboxes b WHERE m.id=ANY(%s) AND b.id=m.mailbox_id
            RETURNING m.*,b.email_address,b.candidate_id AS mailbox_candidate_id""",
            (max(30,min(int(lease_seconds),900)),ids))
        rows=_rows(cur)
    for row in rows:
        row['attachments']=[{**item,'text':item.get('extracted_text') or ''} for item in attachments_for_message(row['id'],include_text=True)]
    # What the queue is actually doing, in the log, per claim: the tier taken,
    # how long that mail waited, and the share history is getting. Raising
    # history's share is only safe while the first number stays small for tier
    # 0, and this is what makes that visible without a query.
    for row in rows:
        arrival=row.get('sent_at') or row.get('created_at')
        waited=(datetime.now(timezone.utc)-arrival).total_seconds()/60 if arrival else -1
        logger.info(
            "AI claim message=%s waited=%.1fmin history_waiting=%d backlog_share=%d%%",
            row['id'], waited, history_waiting, _backlog_percent(history_waiting),
        )
    return rows


def retry_pending_messages(limit: int = 20) -> list[dict[str, Any]]:
    """Compatibility read used by diagnostics; workers should claim leases."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT m.*,b.email_address,b.candidate_id AS mailbox_candidate_id
          FROM mailbox_messages m JOIN candidate_mailboxes b ON b.id=m.mailbox_id
          WHERE m.processing_status IN ('AI_QUEUED','AI_RETRY_PENDING')
            AND COALESCE(m.ai_retry_after,now())<=now()
          ORDER BY m.sent_at ASC LIMIT %s""",(max(1,min(limit,100)),))
        rows=_rows(cur)
    for row in rows:
        row['attachments']=[{**item,'text':item.get('extracted_text') or ''} for item in attachments_for_message(row['id'],include_text=True)]
    return rows


def schedule_ai_retry(message_id: str, *, succeeded: bool) -> None:
    deterministic = sorted(DETERMINISTIC_AI_FAILURE_CODES)
    cap = _max_ai_attempts()
    determined_cap = min(_deterministic_ai_attempts(), cap)
    with get_connection() as conn, conn.cursor() as cur:
        if succeeded:
            cur.execute("UPDATE mailbox_messages SET ai_retry_after=NULL,ai_lease_expires_at=NULL,ai_last_error_code=NULL,updated_at=now() WHERE id=%s",(message_id,))
        else:
            # Past the cap the mail is parked rather than requeued: it keeps its
            # row, its analyses and its error code, and stops consuming model
            # runs. `AI_ATTEMPTS_EXHAUSTED` says which of the terminal failures
            # this is, so it can be found and re-opened deliberately.
            #
            # The budget depends on what failed. A verdict about the mail is
            # not a failure to read it, and re-running the same model over the
            # same mail asks a question already answered -- so those codes get
            # `_deterministic_ai_attempts()` and keep their own reason when
            # parked, because "the evidence did not entail the transition" is
            # the useful thing to find later; `AI_ATTEMPTS_EXHAUSTED` would
            # replace it with the fact that it gave up.
            cur.execute("""UPDATE mailbox_messages SET ai_retry_count=ai_retry_count+1,
              processing_status=CASE WHEN ai_retry_count+1>=(CASE WHEN ai_last_error_code=ANY(%s)
                    THEN %s ELSE %s END) THEN 'AI_PROCESSING_FAILED' ELSE 'AI_RETRY_PENDING' END,
              ai_last_error_code=CASE
                WHEN ai_last_error_code=ANY(%s) THEN ai_last_error_code
                WHEN ai_retry_count+1>=%s THEN 'AI_ATTEMPTS_EXHAUSTED'
                ELSE ai_last_error_code END,
              ai_retry_after=CASE WHEN ai_retry_count+1>=(CASE WHEN ai_last_error_code=ANY(%s)
                    THEN %s ELSE %s END) THEN NULL
                ELSE now()+(LEAST(360,POWER(2,LEAST(ai_retry_count+1,8)))||' minutes')::interval END,
              ai_lease_expires_at=NULL,
              updated_at=now() WHERE id=%s""",
              (deterministic, determined_cap, cap,
               deterministic, cap,
               deterministic, determined_cap, cap, message_id))


def is_duplicate_content(candidate_id:str,message_id:str,message_hash:str,body_hash:str,subject:str|None=None)->bool:
    """Has this candidate already had an event from an identical message?

    Two independent tests, and the difference matters:

    ``message_hash`` covers sender + subject + sent_at, so it identifies the
    same message arriving twice. That test is exact and is left alone.

    ``body_hash`` is the looser one, and on its own it is too loose. A recruiter
    who books two different interviews from the same template sends two mails
    whose bodies are byte-identical — the substance lives in the subject and in
    the invitation, not the covering note. That happened: two Sourcebae invites
    for the same candidate shared body hash b039d324…, so the second interview
    was dropped as a resend of the first and never reached booking at all.

    So a body match now also requires the subject to match. A genuine resend
    still has both; two different interviews do not.
    """
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute("""SELECT 1 FROM mailbox_messages m JOIN ai_recruitment_events e ON e.mailbox_message_id=m.id
          WHERE m.candidate_id=%s AND m.id<>%s AND (
                m.message_hash=%s
                OR (m.body_hash=%s AND %s<>%s
                    AND COALESCE(m.subject,'')=COALESCE(%s,''))
          ) LIMIT 1""",(candidate_id,message_id,message_hash,body_hash,body_hash,content_hash_empty(),subject))
        return cur.fetchone() is not None


def content_hash_empty()->str:
    import hashlib
    return hashlib.sha256(b'').hexdigest()


def mark_message_status(message_id:str,status:str,*,reason:str|None=None,cleanup_version:str|None=None,
                        error_code:str|None=None)->None:
    """Set the message's processing state.

    ``error_code`` also writes ``ai_last_error_code``, which is the field the
    queue is diagnosed from — ``ignore_reason`` keeps older text and has already
    misled one investigation. A retry parked without a live code looks like an
    unexplained backlog: 24 messages sat on OLLAMA_SCHEMA_VALIDATION_FAILED with
    a null code and nothing said why.
    """
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute("""UPDATE mailbox_messages SET processing_status=%s,ignore_reason=%s,
          ignored_at=CASE WHEN %s LIKE 'IGNORED%%' THEN now() ELSE ignored_at END,
          cleanup_version=COALESCE(%s,cleanup_version),semantic_classifier_version='v3',
          ai_last_error_code=COALESCE(%s,ai_last_error_code),
          ai_lease_expires_at=CASE WHEN %s='AI_RUNNING' THEN ai_lease_expires_at ELSE NULL END,updated_at=now() WHERE id=%s""",
          (status,reason,status,cleanup_version,error_code,status,message_id))
    # Mail-level terminal and retry paths frequently occur before an event is
    # created (for example marketing, an exact Gmail duplicate, or an Ollama
    # outage).  Give those messages the same durable, auditable automated
    # state as an event-backed booking.  This is deliberately after the
    # original status write so the transition layer can be added without
    # weakening ingestion's primary persistence boundary.
    normalized = str(status or "").upper()
    if normalized in {
        "IGNORED_NOT_OFFER_RELATED",
        "DUPLICATE_CONTENT", "DUPLICATE_OFFER_EVENT", "DUPLICATE_OFFER_ATTACHMENT",
    }:
        record_automation_state(
            mailbox_message_id=message_id, event_id=None, state="AUTO_IGNORE",
            reason=reason or normalized, details={"source_status": normalized},
        )
    elif normalized in {"AI_RETRY_PENDING", "VALIDATION_FAILED", "MANUAL_REVIEW_REQUIRED", "IGNORED_LOW_CONFIDENCE"}:
        record_automation_state(
            mailbox_message_id=message_id, event_id=None, state="AI_RETRY_PENDING",
            reason=reason or normalized, details={"source_status": normalized},
        )


_AUTOMATION_STATES = frozenset({
    "AUTO_BOOK", "AUTO_IGNORE", "AI_RETRY_PENDING",
    "AUTO_BOOKED", "AUTO_CANCELLED", "AUTO_RESCHEDULED",
})


def _automation_dedupe_key(
    mailbox_message_id: str, state: str, *, booking_id: str | None, reason: str | None,
) -> str:
    material = "\x1f".join((mailbox_message_id, state, str(booking_id or ""), str(reason or "")))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _record_automation_transition(
    cur: Any, *, mailbox_message_id: str, event_id: str | None, state: str,
    reason: str | None = None, booking_id: str | None = None, details: dict[str, Any] | None = None,
) -> None:
    if state not in _AUTOMATION_STATES:
        raise ValueError(f"Unsupported automation state: {state}")
    dedupe_key = _automation_dedupe_key(
        mailbox_message_id, state, booking_id=booking_id, reason=reason,
    )
    cur.execute(
        """INSERT INTO recruitment_automation_transitions(
              id,mailbox_message_id,ai_recruitment_event_id,automation_state,
              reason,booking_id,dedupe_key,details,created_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,now())
           ON CONFLICT(dedupe_key) DO NOTHING""",
        (
            _id(), mailbox_message_id, event_id, state, reason, booking_id,
            dedupe_key, json.dumps(details or {}, default=str),
        ),
    )


def record_automation_state(
    *, mailbox_message_id: str, event_id: str | None, state: str,
    reason: str | None = None, booking_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Atomically project an automation result without erasing raw evidence.

    ``AUTO_BOOKED``/``AUTO_RESCHEDULED`` are called only by the executor after
    its canonical candidate-slot re-read.  Retry states stay durable and are
    reclaimed by the mailbox worker; no state is parked for a human action.
    """
    if not use_postgres():
        return
    if state not in _AUTOMATION_STATES:
        raise ValueError(f"Unsupported automation state: {state}")
    retry = state == "AI_RETRY_PENDING"
    ignored = state == "AUTO_IGNORE"
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM mailbox_messages WHERE id=%s FOR UPDATE", (mailbox_message_id,))
        if not cur.fetchone():
            return
        _record_automation_transition(
            cur, mailbox_message_id=mailbox_message_id, event_id=event_id,
            state=state, reason=reason, booking_id=booking_id, details=details,
        )
        cur.execute(
            """UPDATE mailbox_messages SET processing_status=%s,
                 ai_retry_after=CASE WHEN %s THEN now() ELSE NULL END,
                 ai_lease_expires_at=NULL,ignore_reason=COALESCE(%s,ignore_reason),
                 ignored_at=CASE WHEN %s THEN now() ELSE ignored_at END,
                 updated_at=now() WHERE id=%s""",
            (state, retry, reason, ignored, mailbox_message_id),
        )
        if event_id:
            cur.execute(
                """UPDATE ai_recruitment_events SET automation_state=%s,
                     requires_manual_review=false,review_status='AUTOMATED',
                     structured_result=jsonb_set(
                       COALESCE(structured_result,'{}'::jsonb),
                       '{automation_state}',to_jsonb(%s::text),true),updated_at=now()
                   WHERE id=%s""",
                (state, state, event_id),
            )
        cur.execute(
            """INSERT INTO recruitment_audit_log(id,actor,role,action,source_id,new_value,created_at)
               VALUES(%s,'system','system','RECRUITMENT_AUTOMATION_STATE',%s,%s::jsonb,now())""",
            (_id(), event_id or mailbox_message_id, json.dumps({
                "state": state, "reason": reason, "booking_id": booking_id,
            }, default=str)),
        )


def promote_legacy_review_states(limit: int = 50) -> int:
    """Replace legacy human-review rows with automatic retry work.

    The original classifier status remains in ``original_primary_status`` and
    the structured result, so this is a reversible projection rather than a
    destructive rewrite.  Row locks plus transition dedupe make concurrent
    worker passes harmless.
    """
    if not use_postgres():
        return 0
    promoted = 0
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT e.id,e.mailbox_message_id
                 FROM ai_recruitment_events e
                 JOIN mailbox_messages m ON m.id=e.mailbox_message_id
                WHERE COALESCE(e.automation_state,'') NOT IN (
                        'AUTO_BOOK','AUTO_IGNORE','AI_RETRY_PENDING',
                        'AUTO_BOOKED','AUTO_CANCELLED','AUTO_RESCHEDULED')
                  AND (e.requires_manual_review=true OR e.classification='needs_review'
                       OR e.primary_status='MANUAL_REVIEW_REQUIRED'
                       OR e.validation_status IN ('NEEDS_REVIEW','REVIEW_REQUIRED'))
                ORDER BY e.updated_at ASC
                FOR UPDATE OF e,m SKIP LOCKED LIMIT %s""",
            (max(1, min(limit, 500)),),
        )
        rows = cur.fetchall()
        for event_id, message_id in rows:
            reason = "LEGACY_REVIEW_CONVERTED_TO_AUTOMATIC_RETRY"
            _record_automation_transition(
                cur, mailbox_message_id=message_id, event_id=event_id,
                state="AI_RETRY_PENDING", reason=reason,
            )
            cur.execute(
                """UPDATE mailbox_messages SET processing_status='AI_RETRY_PENDING',
                     ai_retry_count=COALESCE(ai_retry_count,0)+1,
                     ai_retry_after=now()+(LEAST(360,POWER(2,LEAST(COALESCE(ai_retry_count,0)+1,8)))||' minutes')::interval,
                     ai_lease_expires_at=NULL,ai_last_error_code=%s,updated_at=now()
                   WHERE id=%s""",
                (reason, message_id),
            )
            cur.execute(
                """UPDATE ai_recruitment_events SET
                     original_primary_status=COALESCE(original_primary_status,primary_status),
                     primary_status='AI_RETRY_PENDING',classification='ai_retry_pending',
                     candidate_status='AI Retry Pending',automation_state='AI_RETRY_PENDING',
                     requires_manual_review=false,review_status='AUTOMATED',
                     validation_status='RETRY_PENDING',ai_status='AI_RETRY_PENDING',
                     structured_result=jsonb_set(
                       jsonb_set(COALESCE(structured_result,'{}'::jsonb),
                         '{automation_decision}','"AI_RETRY_PENDING"'::jsonb,true),
                       '{automation_state}','"AI_RETRY_PENDING"'::jsonb,true),
                     updated_at=now() WHERE id=%s""",
                (event_id,),
            )
            cur.execute(
                """INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,new_value,created_at)
                     SELECT %s,'system','system','LEGACY_REVIEW_AUTO_RETRIED',candidate_id,%s,%s::jsonb,now()
                       FROM ai_recruitment_events WHERE id=%s""",
                (_id(), event_id, json.dumps({"state": "AI_RETRY_PENDING", "reason": reason}), event_id),
            )
            promoted += 1
    return promoted


def promote_ignored_messages(limit: int = 200) -> int:
    """Give non-recruitment/marketing messages an explicit automated outcome."""
    if not use_postgres():
        return 0
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id,ignore_reason FROM mailbox_messages
                WHERE processing_status IN ('IGNORED_NOT_OFFER_RELATED','IGNORED_LOW_CONFIDENCE',
                                            'DUPLICATE_CONTENT','DUPLICATE_OFFER_EVENT')
                ORDER BY updated_at ASC FOR UPDATE SKIP LOCKED LIMIT %s""",
            (max(1, min(limit, 1000)),),
        )
        rows = cur.fetchall()
        for message_id, reason in rows:
            _record_automation_transition(
                cur, mailbox_message_id=message_id, event_id=None,
                state="AUTO_IGNORE", reason=str(reason or "AUTOMATED_IGNORE"),
            )
            cur.execute(
                """UPDATE mailbox_messages SET processing_status='AUTO_IGNORE',
                     ignored_at=COALESCE(ignored_at,now()),updated_at=now() WHERE id=%s""",
                (message_id,),
            )
    return len(rows)


_CALENDAR_RECOVERY_VERSION = "calendar-evidence-v1"
_CALENDAR_FALSE_IGNORE_REASONS = (
    "CALENDAR_INVITE_NOT_A_CANDIDATE_INTERVIEW",
    "EVIDENCE_DOES_NOT_ENTAIL_TRANSITION",
    "CALENDAR_RELEVANCE_CONTRADICTION",
)


def claim_calendar_invite_recovery_messages(
    *, provider_message_ids: list[str], limit: int = 5,
) -> list[dict[str, Any]]:
    """Lease a small, versioned set of previously ignored calendar invites.

    This is intentionally not a historical mailbox replay. Only an explicit,
    bounded set of provider message ids with an `.ics` attachment and a known
    calendar false-ignore reason is eligible. A successful ignore is
    reconsidered only after the recovery rules receive a new version.
    """
    ids = sorted({str(value).strip() for value in provider_message_ids if str(value).strip()})
    if not use_postgres() or not ids:
        return []
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT m.*,b.email_address,b.candidate_id AS mailbox_candidate_id
                 FROM mailbox_messages m
                 JOIN candidate_mailboxes b ON b.id=m.mailbox_id
                 LEFT JOIN recruitment_calendar_recovery r ON r.mailbox_message_id=m.id
                WHERE m.processing_status='AUTO_IGNORE'
                  AND m.provider_message_id=ANY(%s)
                  AND m.ignore_reason=ANY(%s)
                  AND EXISTS(
                    SELECT 1 FROM mailbox_attachments a
                     WHERE a.mailbox_message_id=m.id
                       AND lower(COALESCE(a.filename,'')) LIKE '%%.ics'
                  )
                  AND (
                    r.mailbox_message_id IS NULL
                    OR r.detection_version<>%s
                    OR (r.state='AI_RETRY_PENDING' AND COALESCE(r.next_attempt_at,now())<=now())
                  )
                ORDER BY m.updated_at ASC
                FOR UPDATE OF m SKIP LOCKED LIMIT %s""",
            (ids, list(_CALENDAR_FALSE_IGNORE_REASONS), _CALENDAR_RECOVERY_VERSION, max(1, min(limit, 50))),
        )
        rows = _rows(cur)
        for row in rows:
            cur.execute(
                """INSERT INTO recruitment_calendar_recovery(
                      mailbox_message_id,detection_version,state,attempts,last_reason,next_attempt_at,updated_at)
                   VALUES(%s,%s,'RUNNING',1,NULL,NULL,now())
                   ON CONFLICT(mailbox_message_id) DO UPDATE SET
                     detection_version=EXCLUDED.detection_version,state='RUNNING',
                     attempts=recruitment_calendar_recovery.attempts+1,
                     next_attempt_at=NULL,updated_at=now()""",
                (row["id"], _CALENDAR_RECOVERY_VERSION),
            )
    for row in rows:
        row["attachments"] = [
            {**item, "text": item.get("extracted_text") or ""}
            for item in attachments_for_message(row["id"], include_text=True)
        ]
    return rows


def complete_calendar_invite_recovery(message_id: str, *, state: str, reason: str | None = None) -> None:
    """Record a recovery outcome; only retryable results are scheduled again."""
    if not use_postgres():
        return
    safe_state = state if state in {
        "AUTO_IGNORE", "AI_RETRY_PENDING", "AUTO_BOOKED", "AUTO_RESCHEDULED", "AUTO_CANCELLED",
    } else "AI_RETRY_PENDING"
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE recruitment_calendar_recovery SET state=%s,last_reason=%s,
                 next_attempt_at=CASE WHEN %s='AI_RETRY_PENDING'
                   THEN now()+interval '15 minutes' ELSE NULL END,
                 updated_at=now() WHERE mailbox_message_id=%s""",
            (safe_state, reason, safe_state, message_id),
        )


def calendar_invite_recovery_discovery(*, limit: int = 500) -> dict[str, Any]:
    """Read-only inventory of historical calendar ignores.

    This deliberately does *not* lease, reprocess, or alter a message.  It is
    the safety valve before expanding a recovery list: an operator can see
    whether an old invite is represented by a persisted slot, was
    cancelled, or is merely a candidate for the narrowly configured recovery
    worker.
    """
    empty = {
        "summary": {
            "total": 0, "recovery_candidates": 0, "already_represented": 0,
            "cancelled_or_superseded": 0, "past_never_booked": 0, "already_assessed": 0,
        },
        "records": [],
    }
    if not use_postgres():
        return empty
    from services.calendar_recovery_discovery import load_report
    return load_report(limit=limit)


# Only genuine offer documents identify a duplicate OFFER. Recurring documents
# such as a resume, or a new interview invite, must never suppress a distinct
# event just because the same file was attached to an earlier email.
_OFFER_DOCUMENT_TYPES = ("OFFER_LETTER", "APPOINTMENT_LETTER", "JOINING_LETTER", "COMPENSATION_BREAKUP")


def is_duplicate_offer_attachment(candidate_id:str,message_id:str)->bool:
    """True when an OFFER-document checksum already belongs to a visible event for
    this candidate (scoped to offer documents so a recurring resume or a new
    interview invitation never suppresses a distinct event)."""
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute("""SELECT 1 FROM mailbox_attachments current_attachment
          JOIN mailbox_attachments previous_attachment ON previous_attachment.checksum=current_attachment.checksum
            AND previous_attachment.mailbox_message_id<>current_attachment.mailbox_message_id
          JOIN ai_recruitment_events e ON e.mailbox_message_id=previous_attachment.mailbox_message_id
          WHERE current_attachment.mailbox_message_id=%s AND e.candidate_id=%s
            AND current_attachment.attachment_type = ANY(%s)
            AND e.review_status NOT IN('FALSE_POSITIVE','DUPLICATE') LIMIT 1""",(message_id,candidate_id,list(_OFFER_DOCUMENT_TYPES)))
        return cur.fetchone() is not None


def is_duplicate_thread_status(candidate_id:str,message_id:str,status:str,*,interview:dict[str,Any]|None=None)->bool:
    """Suppress repeated reminders with the same status in the same Gmail thread.

    A reminder repeats an event that still stands. A fresh invitation sent after
    its booking was cancelled does not: the organiser is rebooking, and the mail
    that says so is a new interview, not a second copy of the old one.

    Only the booking connects the two. Google gives a cancellation its own
    thread, so the cancelled invitation and its replacement sit in the thread of
    the original while the cancellation itself sits outside it -- invisible to a
    query that reads the thread alone. Reading the thread alone is what dropped a
    re-invitation sent five minutes after a cancellation: the candidate kept a
    cancelled slot, gained no new one, and the interview went ahead unbooked.

    A repeat is also only a repeat of the same slot. TCS, 30 Oct 2026: a new
    invitation (30 Oct, 12 PM) arrived in the thread of a September interview
    with the same subject and status, was dropped as DUPLICATE_THREAD_STATUS,
    and the interview was never alerted or booked. When this reading names a
    date, an earlier event in the thread only suppresses it if it names the
    same date (and the same time, when both name one).
    """
    slot_date = storable_date((interview or {}).get("date"))
    slot_time = storable_time((interview or {}).get("time"))
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute("""SELECT 1 FROM mailbox_messages current_message
          JOIN mailbox_messages previous_message ON previous_message.provider_thread_id=current_message.provider_thread_id
            AND previous_message.id<>current_message.id
          JOIN ai_recruitment_events e ON e.mailbox_message_id=previous_message.id
          WHERE current_message.id=%s AND current_message.provider_thread_id IS NOT NULL
            AND e.candidate_id=%s AND e.primary_status=%s
            AND (%s::date IS NULL OR e.interview_date IS NOT DISTINCT FROM %s::date)
            AND (%s::time IS NULL OR e.interview_time IS NULL OR e.interview_time=%s::time)
            AND e.review_status NOT IN('FALSE_POSITIVE','DUPLICATE')
            AND NOT EXISTS(SELECT 1 FROM interview_auto_booking_audit booked
              JOIN interview_auto_booking_audit cancelled ON cancelled.booking_id=booked.booking_id
                AND cancelled.booking_status='Cancelled' AND cancelled.created_at>booked.created_at
              WHERE booked.gmail_message_id=previous_message.provider_message_id
                AND booked.booking_id IS NOT NULL) LIMIT 1""",
            (message_id,candidate_id,status,slot_date,slot_date,slot_time,slot_time))
        return cur.fetchone() is not None


def attachment_cache(checksum: str) -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM mailbox_attachment_cache WHERE checksum=%s", (checksum,))
        rows = _rows(cur)
    return rows[0] if rows else None


def save_attachment(message_id: str, attachment: dict[str, Any]) -> dict[str, Any]:
    aid = _id()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO mailbox_attachment_cache(checksum,mime_type,size,extracted_text,extraction_method,attachment_type,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,now(),now()) ON CONFLICT(checksum) DO UPDATE SET
          extracted_text=CASE WHEN length(COALESCE(EXCLUDED.extracted_text,''))>0 THEN EXCLUDED.extracted_text ELSE mailbox_attachment_cache.extracted_text END,
          extraction_method=CASE WHEN length(COALESCE(EXCLUDED.extracted_text,''))>0 THEN EXCLUDED.extraction_method ELSE mailbox_attachment_cache.extraction_method END,
          attachment_type=CASE WHEN length(COALESCE(EXCLUDED.extracted_text,''))>0 THEN EXCLUDED.attachment_type ELSE mailbox_attachment_cache.attachment_type END,
          updated_at=now()""",
          (attachment['checksum'],attachment.get('mime_type'),attachment.get('size'),attachment.get('text'),attachment.get('extraction_method'),attachment.get('attachment_type')))
        cur.execute("""INSERT INTO mailbox_attachments(id,mailbox_message_id,filename,mime_type,size,checksum,attachment_type,extraction_status,extracted_text_reference,created_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT(mailbox_message_id,checksum) DO UPDATE SET
          filename=EXCLUDED.filename,mime_type=EXCLUDED.mime_type,size=EXCLUDED.size,
          attachment_type=EXCLUDED.attachment_type,extraction_status=EXCLUDED.extraction_status RETURNING *""",
          (aid,message_id,attachment.get('filename'),attachment.get('mime_type'),attachment.get('size'),attachment['checksum'],attachment.get('attachment_type'),attachment.get('extraction_status'),attachment['checksum']))
        return _rows(cur)[0]


def attachments_for_message(message_id: str, *, include_text: bool=False) -> list[dict[str,Any]]:
    fields="a.*,c.extraction_method"+(",c.extracted_text" if include_text else "")
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute(f"SELECT {fields} FROM mailbox_attachments a LEFT JOIN mailbox_attachment_cache c ON c.checksum=a.checksum WHERE a.mailbox_message_id=%s ORDER BY a.created_at",(message_id,));return _rows(cur)


_INTERVIEW_CLASSIFICATIONS = {"interview_confirmed", "interview_cancelled", "interview_rescheduled"}

# One interview is described by several mails, so the lookup has to reach back
# far enough to find the first of them without trawling a candidate's history.
_CALENDAR_LOOKBACK_DAYS = 30


def _interview_identity(result: dict[str,Any]) -> dict[str,Any]:
    interview=result.get('interview') or {}; recruiter=result.get('recruiter') or {}; company=result.get('company') or {}
    return {
        'interview_date': interview.get('date'), 'interview_time': interview.get('time'),
        'recruiter_email': recruiter.get('email'), 'company_domain': company.get('domain'),
        'calendar_uid': result.get('calendar_uid'), 'calendar_sequence': result.get('calendar_sequence'),
    }


def existing_interview_event(candidate_id: str, result: dict[str,Any]) -> dict[str,Any] | None:
    """The event this interview mail repeats, if one is already recorded.

    Only interviews are considered. An offer letter and its covering note are a
    different problem with different rules, and collapsing them here would be a
    silent behaviour change to a path nobody asked about.
    """
    from features import interview_event_identity

    if str(result.get('classification') or '').strip().lower() not in _INTERVIEW_CLASSIFICATIONS:
        return None
    incoming=_interview_identity(result)
    # Nothing to match on: no calendar identity and no schedule.
    if not incoming['calendar_uid'] and not (incoming['interview_date'] and incoming['interview_time']):
        return None
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT * FROM ai_recruitment_events
          WHERE candidate_id=%s AND created_at > now() - (%s || ' days')::interval
          ORDER BY created_at DESC LIMIT 100""",(candidate_id,str(_CALENDAR_LOOKBACK_DAYS)))
        rows=_rows(cur)
    return interview_event_identity.duplicate_of(rows,incoming)


def attach_calendar_identity(event_id: str, uid: Any, sequence: Any) -> None:
    """Record the calendar's identity on an event that was created without it.

    The covering note is classified by AI and has no UID; the invitation that
    follows does. Writing it onto the existing row is what lets the *next*
    delivery — a resend, or Google's second copy — be recognised by UID rather
    than by schedule.
    """
    if not uid:
        return
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE ai_recruitment_events SET calendar_uid=%s,calendar_sequence=%s,updated_at=now()
          WHERE id=%s AND calendar_uid IS NULL""",(str(uid),sequence,event_id))


_CLOCK_IN_TEXT = re.compile(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?\s*([AP]M)?", re.I)


def typed_or_null(value: Any) -> Any:
    """Blank -> NULL for a column Postgres types as date, time or number.

    The model expresses "no value" both ways: sometimes ``null``, sometimes an
    empty string. An empty string reaching a typed column raises
    InvalidDatetimeFormat and aborts the whole INSERT.
    """
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return value


def storable_time(value: Any) -> Any:
    """A value Postgres can store in a `time` column, or NULL.

    Nothing is lost by nulling this: the model's exact answer is kept verbatim
    in `structured_result`, and this column is only the projection the roster
    and audit read. What *is* lost by passing a bad value through is the entire
    event — the INSERT aborts, and because a raw psycopg2 error is not an
    AIGatewayError it never reaches the semantic retry path, so no code is
    recorded and the mail fails identically forever.

    Two Production cancellation mails died on `"15:30 - 16:00 IST"`: a range
    with a zone suffix, which Postgres reads as a timezone displacement. The
    start of a stated range is the interview time, so it is taken; anything with
    no readable clock at all becomes NULL.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    hit = _CLOCK_IN_TEXT.search(text)
    if not hit:
        return None
    hour, minute = int(hit.group(1)), hit.group(2)
    second = hit.group(3) or "00"
    meridiem = (hit.group(4) or "").upper()
    if meridiem == "AM" and hour == 12:
        hour = 0
    elif meridiem == "PM" and hour != 12:
        hour += 12
    if not 0 <= hour <= 23:
        return None
    return f"{hour:02d}:{minute}:{second}"


def storable_date(value: Any) -> Any:
    """A value Postgres can store in a `date` column, or NULL.

    Same contract as `storable_time`: the raw answer survives in
    `structured_result`, so a value this cannot represent is dropped from the
    projection rather than allowed to abort the event.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def storable_number(value: Any) -> Any:
    """A value Postgres can store in a `numeric` column, or NULL."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def create_event(candidate_id: str, message_id: str, result: dict[str,Any], *, model: str, duration_ms: int) -> dict[str,Any]:
    # One interview, one event. The recruiter's covering note and the calendar
    # invitation arrive a minute apart describing the same meeting, and neither
    # message_hash nor the subject-scoped body_hash dedupe can relate them —
    # they differ in both. Returning the event already recorded keeps a single
    # row, a single notification and a single booking attempt.
    already=existing_interview_event(candidate_id,result)
    if already:
        attach_calendar_identity(already['id'],result.get('calendar_uid'),result.get('calendar_sequence'))
        return already
    event_id=_id(); interview=result.get('interview') or {}; offer=result.get('offer') or {}; company=result.get('company') or {}; job=result.get('job') or {}; recruiter=result.get('recruiter') or {}
    validation_status=str(result.get('validation_status') or 'RETRY_PENDING').upper()
    review_state='AUTOMATED'
    candidate_event={"primary_status":result.get("primary_status"),"confidence":result.get("confidence"),"structured_result":result,"review_status":review_state,"validation_status":validation_status,"visible_in_offer_review":True}
    visible=should_show_in_selection_offer_review(candidate_event)
    original_status=result.get('primary_status')
    status=original_status if visible else ('IGNORED_LOW_CONFIDENCE' if float(result.get('confidence') or 0)<.8 else 'IGNORED_NOT_OFFER_RELATED')
    review_status=review_state if visible else 'IGNORED'
    ignore_reason=None if visible else (result.get('ignore_reason') or 'LOW_CONFIDENCE_OR_NO_STRONG_OFFER_EVIDENCE')
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO ai_recruitment_events(id,candidate_id,mailbox_message_id,primary_status,confidence,company_name,company_domain,job_title,
          recruiter_name,recruiter_email,interview_date,interview_time,interview_mode,offered_ctc,currency,joining_date,offer_date,offer_expiry_date,
          structured_result,summary,requires_manual_review,review_status,visible_in_offer_review,original_primary_status,ignore_reason,ignored_at,
          ai_model,prompt_name,prompt_version,schema_version,processing_duration_ms,calendar_uid,calendar_sequence,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,
            CASE WHEN %s THEN NULL ELSE now() END,%s,%s,%s,'selection_offer_event_v1',%s,%s,%s,now(),now()) RETURNING *""",
          (event_id,candidate_id,message_id,status,result['confidence'],company.get('name'),company.get('domain'),job.get('title'),recruiter.get('name'),recruiter.get('email'),storable_date(interview.get('date')),storable_time(interview.get('time')),interview.get('mode'),storable_number(offer.get('offered_ctc')),offer.get('currency'),storable_date(offer.get('joining_date')),storable_date(offer.get('offer_date')),storable_date(offer.get('offer_expiry_date')),json.dumps(result),result.get('summary'),bool(result.get('requires_manual_review')) if visible else False,review_status,visible,original_status if not visible else None,ignore_reason,visible,model,*_prompt_provenance(result),duration_ms,(str(result.get('calendar_uid')) if result.get('calendar_uid') else None),result.get('calendar_sequence')))
        event=_rows(cur)[0]
        canonical_id=canonical_candidate_id(candidate_id)
        cur.execute("""UPDATE ai_recruitment_events SET canonical_candidate_id=%s,validation_status=%s,
          ai_status=%s,email_intent=%s,document_type=%s,evidence_summary=%s,event_fingerprint=%s
          WHERE id=%s RETURNING *""",(
          canonical_id,validation_status,str(result.get('ai_status') or 'ANALYZED'),
          result.get('email_intent'),result.get('document_type'),result.get('evidence_summary') or result.get('summary'),
          message_id,event_id))
        event=_rows(cur)[0]
        cur.execute("""INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,new_value,created_at)
          VALUES(%s,'system','system','AI_RECRUITMENT_EVENT_CREATED',%s,%s,%s::jsonb,now())""",(_id(),candidate_id,event_id,json.dumps({'primary_status':result['primary_status'],'confidence':result['confidence'],'model':model})))
        # Canonical candidate status and history are applied after the event is
        # committed by finalize_detection(), which enforces confidence and
        # monotonic transition rules in one place.
        from services.recruitment_mail_agent import OFFER_CASE_STATUSES
        if visible and result['primary_status'] in OFFER_CASE_STATUSES:
            cur.execute("""SELECT m.provider_thread_id,a.checksum FROM mailbox_messages m
              LEFT JOIN mailbox_attachments a ON a.mailbox_message_id=m.id WHERE m.id=%s
              ORDER BY CASE WHEN lower(COALESCE(a.filename,'')) ~ '(offer|appointment|joining)' THEN 0 ELSE 1 END LIMIT 1""",(message_id,))
            source=cur.fetchone() or (None,None)
            identity=source[1] or source[0] or '|'.join(str(value or '').strip().lower() for value in (company.get('name'),job.get('title')))
            raw_key='|'.join(str(value or '').strip().lower() for value in (candidate_id,identity))
            # An unknown offer must not collapse every offer for the candidate
            # into one case. PostgreSQL permits multiple NULL values in this
            # unique index, so only deduplicate when a stable identity exists.
            offer_case_key=__import__('hashlib').sha256(raw_key.encode()).hexdigest() if identity else None
            cur.execute("""INSERT INTO offer_verification_cases(id,candidate_id,ai_recruitment_event_id,offer_case_key,company_name,job_title,offered_ctc,currency,offer_date,joining_date,offer_expiry_date,verification_status,confidence,created_at,updated_at)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING_REVIEW',%s,now(),now())
              ON CONFLICT(offer_case_key) DO UPDATE SET ai_recruitment_event_id=EXCLUDED.ai_recruitment_event_id,
                company_name=COALESCE(EXCLUDED.company_name,offer_verification_cases.company_name),
                job_title=COALESCE(EXCLUDED.job_title,offer_verification_cases.job_title),
                offered_ctc=COALESCE(EXCLUDED.offered_ctc,offer_verification_cases.offered_ctc),
                currency=COALESCE(EXCLUDED.currency,offer_verification_cases.currency),
                offer_date=COALESCE(EXCLUDED.offer_date,offer_verification_cases.offer_date),
                joining_date=COALESCE(EXCLUDED.joining_date,offer_verification_cases.joining_date),
                offer_expiry_date=COALESCE(EXCLUDED.offer_expiry_date,offer_verification_cases.offer_expiry_date),
                confidence=GREATEST(offer_verification_cases.confidence,EXCLUDED.confidence),updated_at=now()""",
              (_id(),candidate_id,event_id,offer_case_key,company.get('name'),job.get('title'),storable_number(offer.get('offered_ctc')),offer.get('currency'),storable_date(offer.get('offer_date')),storable_date(offer.get('joining_date')),storable_date(offer.get('offer_expiry_date')),result['confidence']))
            cur.execute("""INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,new_value,created_at)
              VALUES(%s,'system','system','OFFER_CASE_CREATED',%s,%s,%s::jsonb,now())""",(_id(),candidate_id,event_id,json.dumps({'status':result['primary_status'],'confidence':result['confidence']})))
        cur.execute("SELECT confirmed_status FROM candidate_status_history WHERE candidate_id=%s AND confirmed_status IS NOT NULL ORDER BY reviewed_at DESC LIMIT 1",(candidate_id,));confirmed=cur.fetchone()
        conflict_pairs={('INTERVIEW_CANCELLED','INTERVIEW_RESCHEDULED'),('REJECTED','SELECTED'),('APPLICATION_WITHDRAWN','OFFER_LETTER_RECEIVED')}
        if confirmed and (confirmed[0],result['primary_status']) in conflict_pairs:
            cur.execute("""INSERT INTO recruitment_review_flags(id,candidate_id,event_id,flag_type,severity,details,created_at)
              VALUES(%s,%s,%s,'POTENTIAL_STATUS_CONFLICT','HIGH',%s::jsonb,now()) ON CONFLICT(candidate_id,event_id,flag_type) DO NOTHING""",(_id(),candidate_id,event_id,json.dumps({'confirmed_status':confirmed[0],'detected_status':result['primary_status']})))
        if offer.get('offered_ctc'):
            cur.execute("SELECT offered_ctc FROM offer_verification_cases WHERE candidate_id=%s AND ai_recruitment_event_id<>%s AND offered_ctc IS NOT NULL ORDER BY created_at DESC LIMIT 1",(candidate_id,event_id));previous_offer=cur.fetchone()
            if previous_offer and float(previous_offer[0])!=float(offer['offered_ctc']):
                cur.execute("""INSERT INTO recruitment_review_flags(id,candidate_id,event_id,flag_type,severity,details,created_at)
                  VALUES(%s,%s,%s,'POTENTIAL_OFFER_CONFLICT','HIGH',%s::jsonb,now()) ON CONFLICT(candidate_id,event_id,flag_type) DO NOTHING""",(_id(),candidate_id,event_id,json.dumps({'previous_ctc':float(previous_offer[0]),'detected_ctc':offer['offered_ctc']})))
        cur.execute("""UPDATE mailbox_messages SET processing_status=%s,ignore_reason=%s,
          ignored_at=CASE WHEN %s THEN ignored_at ELSE now() END,semantic_classifier_version='v3',updated_at=now() WHERE id=%s""",
          ('EVENT_CREATED' if visible else status,ignore_reason,visible,message_id))
    return finalize_detection(event, result=result, model=model, duration_ms=duration_ms)


def create_or_reprocess_event(candidate_id: str, message_id: str, result: dict[str,Any], *, model: str, duration_ms: int, reason: str) -> dict[str,Any]:
    """Update the existing event in place, preserving its prior classification in audit."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM ai_recruitment_events WHERE mailbox_message_id=%s", (message_id,))
        existing_rows=_rows(cur)
    if not existing_rows:
        event=create_event(candidate_id,message_id,result,model=model,duration_ms=duration_ms)
        audit(actor='system',role='system',action='HISTORICAL_EMAIL_REPROCESSED',candidate_id=candidate_id,source_id=event['id'],previous=None,new={'new_classification':result['primary_status'],'prompt_version':'v3','reason':reason})
        return event
    previous=existing_rows[0];company=result.get('company') or {};job=result.get('job') or {};offer=result.get('offer') or {};recruiter=result.get('recruiter') or {}
    with get_connection() as conn,conn.cursor() as cur:
        validation_status=str(result.get('validation_status') or 'RETRY_PENDING').upper()
        review_state='AUTOMATED'
        cur.execute("""UPDATE ai_recruitment_events SET original_primary_status=COALESCE(original_primary_status,primary_status),
          primary_status=%s,confidence=%s,company_name=%s,company_domain=%s,job_title=%s,recruiter_name=%s,recruiter_email=%s,
          joining_date=%s,structured_result=%s::jsonb,summary=%s,requires_manual_review=%s,review_status=%s,
          visible_in_offer_review=true,ignore_reason=NULL,ignored_at=NULL,cleanup_version=NULL,ai_model=%s,
          prompt_name='recruitment_email_status_extraction_v3',prompt_version='v4',processing_duration_ms=%s,
          canonical_candidate_id=%s,validation_status=%s,ai_status=%s,email_intent=%s,document_type=%s,
          evidence_summary=%s,event_fingerprint=%s,updated_at=now()
          WHERE id=%s RETURNING *""",
          (result['primary_status'],result['confidence'],company.get('name'),company.get('domain'),job.get('title'),recruiter.get('name'),recruiter.get('email'),storable_date(offer.get('joining_date')),json.dumps(result),result.get('summary'),bool(result.get('requires_manual_review')),review_state,model,duration_ms,canonical_candidate_id(candidate_id),validation_status,str(result.get('ai_status') or 'ANALYZED'),result.get('email_intent'),result.get('document_type'),result.get('evidence_summary') or result.get('summary'),message_id,previous['id']))
        event=_rows(cur)[0]
        if result['primary_status'] in __import__('services.recruitment_mail_agent',fromlist=['OFFER_CASE_STATUSES']).OFFER_CASE_STATUSES:
            cur.execute("""INSERT INTO offer_verification_cases(id,candidate_id,ai_recruitment_event_id,company_name,job_title,joining_date,verification_status,confidence,created_at,updated_at)
              VALUES(%s,%s,%s,%s,%s,%s,'PENDING_REVIEW',%s,now(),now())
              ON CONFLICT(ai_recruitment_event_id) DO UPDATE SET company_name=EXCLUDED.company_name,job_title=EXCLUDED.job_title,
                joining_date=EXCLUDED.joining_date,verification_status='PENDING_REVIEW',confidence=EXCLUDED.confidence,updated_at=now()""",
              (_id(),candidate_id,event['id'],company.get('name'),job.get('title'),storable_date(offer.get('joining_date')),result['confidence']))
        cur.execute("""INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,previous_value,new_value,created_at)
          VALUES(%s,'system','system','HISTORICAL_EMAIL_RECLASSIFIED',%s,%s,%s::jsonb,%s::jsonb,now())""",
          (_id(),candidate_id,event['id'],json.dumps({'classification':previous.get('primary_status'),'prompt_version':previous.get('prompt_version')},default=str),json.dumps({'classification':result['primary_status'],'prompt_version':'v3','reason':reason},default=str)))
    return finalize_detection(event, result=result, model=model, duration_ms=duration_ms)


def archive_event_for_message(message_id: str, *, status: str, reason: str, result: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Audit-safely remove a historical false positive from every consumer."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM ai_recruitment_events WHERE mailbox_message_id=%s FOR UPDATE", (message_id,))
        rows = _rows(cur)
        if not rows:
            return None
        previous = rows[0]
        structured = json.dumps(result) if result is not None else json.dumps(previous.get("structured_result") or {})
        cur.execute("""UPDATE ai_recruitment_events SET
          original_primary_status=COALESCE(original_primary_status,primary_status),primary_status=%s,
          structured_result=%s::jsonb,visible_in_offer_review=false,review_status='IGNORED',
          requires_manual_review=false,ignore_reason=%s,ignored_at=now(),cleanup_version='semantic_v4',
          validation_status='REJECTED',ai_status=COALESCE(ai_status,'ANALYZED'),
          prompt_name='recruitment_email_status_extraction_v3',prompt_version='v3',updated_at=now()
          WHERE id=%s RETURNING *""", (status, structured, reason, previous["id"]))
        archived = _rows(cur)[0]
        cur.execute("UPDATE offer_verification_cases SET verification_status='IGNORED',updated_at=now() WHERE ai_recruitment_event_id=%s", (previous["id"],))
        cur.execute("""UPDATE mail_monitoring_notifications SET dismissed_at=COALESCE(dismissed_at,now()),
          is_reviewed=true,reviewed_at=COALESCE(reviewed_at,now()),reviewed_by=COALESCE(reviewed_by,'system'),
          review_notes=COALESCE(review_notes,%s),is_false_detection=true,updated_at=now()
          WHERE ai_recruitment_event_id=%s""", (f"Automatically archived: {reason}", previous["id"]))
        # Preserve administrator-confirmed history; remove only unconfirmed AI
        # history that was generated by the now-archived false positive.
        cur.execute("DELETE FROM candidate_status_history WHERE source_id=%s AND confirmed_status IS NULL", (previous["id"],))
        cur.execute("""INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,previous_value,new_value,created_at)
          VALUES(%s,'system','system','HISTORICAL_EVENT_ARCHIVED',%s,%s,%s::jsonb,%s::jsonb,now())""",
          (_id(), previous["candidate_id"], previous["id"],
           json.dumps({"classification": previous.get("primary_status"), "visible": previous.get("visible_in_offer_review")}, default=str),
           json.dumps({"classification": status, "visible": False, "reason": reason}, default=str)))
        return archived


def audit(*,actor:str,role:str,action:str,candidate_id:str|None=None,source_id:str|None=None,previous:Any=None,new:Any=None,source_ip:str|None=None)->None:
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute("INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,previous_value,new_value,source_ip,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,now())",(_id(),actor,role,action,candidate_id,source_id,json.dumps(previous) if previous is not None else None,json.dumps(new) if new is not None else None,source_ip))


def list_flags(*,status:str|None=None,limit:int=100)->list[dict[str,Any]]:
    where=' WHERE review_status=%s' if status else ''
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute(f"SELECT * FROM recruitment_review_flags{where} ORDER BY created_at DESC LIMIT %s",(([status] if status else [])+[limit]));return _rows(cur)


def candidate_filter_ids(value:str)->set[str]:
    key=(value or '').strip().upper()
    with get_connection() as conn,conn.cursor() as cur:
        if key=='MAILBOX_CONNECTED':cur.execute("SELECT candidate_id FROM candidate_mailboxes WHERE connection_status='CONNECTED'")
        elif key=='MAILBOX_MONITORING_ENABLED':cur.execute("SELECT candidate_id FROM candidate_mailboxes WHERE monitoring_enabled=true")
        elif key=='MAILBOX_SYNC_FAILED':cur.execute("SELECT candidate_id FROM candidate_mailboxes WHERE connection_status='ERROR'")
        elif key=='PENDING_AI_REVIEW':
            predicate,params=qualified_event_sql('e');cur.execute(f"SELECT DISTINCT candidate_id FROM ai_recruitment_events e WHERE e.review_status='PENDING' AND {predicate}",params)
        elif key=='POTENTIAL_STATUS_CONFLICT':cur.execute("SELECT DISTINCT candidate_id FROM recruitment_review_flags WHERE flag_type LIKE 'POTENTIAL%%' AND review_status='PENDING'")
        elif key=='OFFER_VERIFIED':cur.execute("SELECT DISTINCT candidate_id FROM offer_verification_cases WHERE verification_status='VERIFIED'")
        else:cur.execute("SELECT DISTINCT candidate_id FROM ai_recruitment_events WHERE primary_status=%s",(key,))
        return {str(row[0]) for row in cur.fetchall()}


def list_events(*, candidate_id: str|None=None, review_status: str|None=None, limit:int=50, offset:int=0, active_only:bool=True) -> list[dict[str,Any]]:
    where=[]; params=[]
    if active_only:
        predicate,predicate_params=qualified_event_sql('e');where.append(predicate);params.extend(predicate_params)
    if candidate_id:where.append('e.candidate_id=%s');params.append(candidate_id)
    if review_status:where.append('e.review_status=%s');params.append(review_status)
    sql='''SELECT e.*,m.subject,m.sender_name,m.sender_email,m.sent_at AS email_sent_at,
      booking.booking_id,booking.booking_status,booking.failure_code AS booking_failure_code
      FROM ai_recruitment_events e
      LEFT JOIN mailbox_messages m ON m.id=e.mailbox_message_id
      LEFT JOIN LATERAL (
        SELECT a.booking_id,a.booking_status,a.failure_code
        FROM interview_auto_booking_audit a
        WHERE a.gmail_message_id=m.provider_message_id
        ORDER BY a.auto_booked DESC,a.created_at DESC,a.id DESC LIMIT 1
      ) booking ON true'''+((' WHERE '+' AND '.join(where)) if where else '')+' ORDER BY e.created_at DESC LIMIT %s OFFSET %s';params.extend([limit,offset])
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(sql,params);rows=_rows(cur)
    visible_rows=[row for row in rows if not active_only or should_show_in_selection_offer_review(row)]
    from features import candidate_store
    for row in visible_rows:
        for candidate_key in (row.get('canonical_candidate_id'),row.get('candidate_id')):
            candidate=candidate_store.get_candidate(str(candidate_key)) if candidate_key else None
            if candidate and candidate.get('name'):
                row['candidate_name']=candidate['name']
                break
    return visible_rows


def event_detail(event_id:str,*,include_evidence:bool=False)->dict[str,Any]|None:
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute("""SELECT e.*,m.subject,m.sender_name,m.sender_email,m.recipient_email,
          m.sent_at AS email_sent_at,m.provider_message_id,m.provider_thread_id,
          m.body_text,m.html_body_text,m.mailbox_id,b.email_address AS mailbox_email
          FROM ai_recruitment_events e
          LEFT JOIN mailbox_messages m ON m.id=e.mailbox_message_id
          LEFT JOIN candidate_mailboxes b ON b.id=m.mailbox_id
          WHERE e.id=%s""",(event_id,));rows=_rows(cur)
    if not rows:return None
    row=rows[0]
    from services.recruitment_semantics import redact_sensitive_text
    structured=dict(row.get('structured_result') or {})
    structured['evidence']=[{**item,'text':redact_sensitive_text(str(item.get('text') or ''))} for item in structured.get('evidence') or [] if isinstance(item,dict)]
    row['structured_result']=structured
    row['email_body']=row.get('body_text') or row.get('html_body_text') or ''
    received=None
    if row.get('mailbox_id') and row.get('provider_thread_id'):
        with get_connection() as conn,conn.cursor() as cur:
            cur.execute("""SELECT subject,sender_name,sender_email,recipient_email,sent_at,
              body_text,html_body_text
              FROM mailbox_messages
              WHERE mailbox_id=%s AND provider_thread_id=%s
                AND lower(COALESCE(sender_email,''))<>lower(COALESCE(%s,''))
                AND sent_at<=%s
              ORDER BY sent_at DESC LIMIT 1""",
              (row['mailbox_id'],row['provider_thread_id'],row.get('mailbox_email'),row.get('email_sent_at')))
            incoming=cur.fetchone()
            if incoming:
                received={
                    'subject':incoming[0],'sender_name':incoming[1],
                    'sender_email':incoming[2],'recipient_email':incoming[3],
                    'sent_at':incoming[4],
                    'body':incoming[5] or incoming[6] or '',
                    # The same mail as the sender wrote it. `body_text` is the
                    # flattened extraction: for the VHS interview mail that is
                    # 644 characters on one line with no newline anywhere, so
                    # the reading view could show neither the paragraphs nor
                    # the bold, and the Teams URL arrived split across four
                    # fragments by the sending client's 76-column wrap.
                    #
                    # Read-only and additive. `body` keeps exactly the value it
                    # had, so every existing consumer is untouched; the reading
                    # view prefers this when it is present.
                    'body_html':incoming[6] or '',
                }
    row['received_email']=received or {
        'subject':row.get('subject'),'sender_name':row.get('sender_name'),
        'sender_email':row.get('sender_email'),'recipient_email':row.get('recipient_email'),
        'sent_at':row.get('email_sent_at'),'body':row['email_body'],
        'body_html':row.get('html_body_text') or '',
    }
    row.pop('body_text',None);row.pop('html_body_text',None)
    row.pop('mailbox_email',None)
    # Extracted attachment text may contain bank/government identifiers. The
    # UI receives document metadata plus already-redacted evidence summaries.
    row['attachments']=attachments_for_message(row['mailbox_message_id'],include_text=False) if row.get('mailbox_message_id') else []
    return row


def event_reprocess_context(event_id: str) -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT e.id AS event_id,m.*,b.email_address,
          b.candidate_id AS mailbox_candidate_id
          FROM ai_recruitment_events e JOIN mailbox_messages m ON m.id=e.mailbox_message_id
          JOIN candidate_mailboxes b ON b.id=m.mailbox_id WHERE e.id=%s""",(event_id,))
        rows=_rows(cur)
    if not rows:return None
    row=rows[0]
    row['attachments']=[{**item,'text':item.get('extracted_text') or ''} for item in attachments_for_message(row['id'],include_text=True)]
    return row


def edit_event(event_id:str,changes:dict[str,Any],*,reviewer:str,notes:str='')->dict[str,Any]:
    allowed={'primary_status','classification','candidate_status','confidence','company_name','company_domain','job_title','recruiter_name','recruiter_email','interview_date','interview_time','interview_mode','offered_ctc','currency','joining_date','offer_date','offer_expiry_date','summary','requires_manual_review'}
    clean={k:v for k,v in changes.items() if k in allowed}
    if 'primary_status' in clean:
        from services.recruitment_mail_agent import STATUSES
        if clean['primary_status'] not in STATUSES:raise ValueError('Invalid recruitment status')
    if 'confidence' in clean and not 0<=float(clean['confidence'])<=1:raise ValueError('Confidence must be between 0 and 1')
    if 'classification' in clean and clean['classification'] not in CANONICAL_CLASSIFICATIONS:raise ValueError('Unsupported classification')
    if not clean:return event_detail(event_id) or {}
    before=event_detail(event_id) or {};assignments=', '.join(f'{k}=%s' for k in clean)
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute(f"UPDATE ai_recruitment_events SET {assignments},corrected_result=%s::jsonb,review_notes=%s,updated_at=now() WHERE id=%s RETURNING *",(*clean.values(),json.dumps(clean,default=str),notes,event_id));rows=_rows(cur)
        if rows:cur.execute("INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,previous_value,new_value,created_at) VALUES(%s,%s,'admin','EVENT_EDITED',%s,%s,%s::jsonb,%s::jsonb,now())",(_id(),reviewer,rows[0]['candidate_id'],event_id,json.dumps({k:before.get(k) for k in clean},default=str),json.dumps(clean,default=str)))
    return rows[0] if rows else {}


def mailbox_stats(mailbox_id:str)->dict[str,Any]:
    with get_connection() as conn,conn.cursor() as cur:
        predicate,params=qualified_event_sql('e')
        cur.execute(f"""SELECT count(*) FILTER(WHERE {predicate}) important_emails,
          count(*) FILTER(WHERE e.primary_status IN('SELECTED','FINAL_SELECTION_CONFIRMED') AND {predicate}) selection_events,
          count(*) FILTER(WHERE e.primary_status IN('OFFER_INDICATION','OFFER_IN_PROGRESS','OFFER_APPROVED','OFFER_LETTER_RECEIVED','APPOINTMENT_LETTER_RECEIVED','OFFER_ACCEPTED') AND {predicate}) offer_events,
          count(*) FILTER(WHERE e.primary_status='OFFER_LETTER_RECEIVED' AND {predicate}) offer_letters,
          0::bigint pending_reviews
          FROM mailbox_messages m LEFT JOIN ai_recruitment_events e ON e.mailbox_message_id=m.id WHERE m.mailbox_id=%s""",params*4+[mailbox_id]);names=[d.name for d in cur.description];stats=dict(zip(names,cur.fetchone()))
        # The mailbox card and Mail Alerts must use the same review queue.
        # Counting legacy PENDING events here made fully validated and
        # historical emails appear as work even though no alert existed.
        cur.execute("""SELECT count(*) FROM mail_monitoring_notifications
          WHERE gmail_account_id=%s
            AND priority='review_required'
            AND NOT is_reviewed
            AND dismissed_at IS NULL
            AND COALESCE(booking_status,'') <> 'Historical Skipped'""",(mailbox_id,))
        stats['pending_reviews']=int(cur.fetchone()[0])
        cur.execute("""SELECT id,status,job_type,created_at,started_at,completed_at,
          messages_fetched,messages_processed,events_detected,error_message
          FROM mailbox_sync_jobs WHERE mailbox_id=%s ORDER BY created_at DESC LIMIT 1""",(mailbox_id,))
        job_rows=_rows(cur)
        if job_rows:
            job=job_rows[0]
            stats.update({
                'latest_sync_job_id':job.get('id'),
                'latest_sync_status':job.get('status'),
                'latest_sync_job_type':job.get('job_type') or 'INCREMENTAL_SYNC',
                'latest_sync_created_at':job.get('created_at'),
                'latest_sync_started_at':job.get('started_at'),
                'latest_sync_completed_at':job.get('completed_at'),
                'latest_sync_messages_fetched':job.get('messages_fetched') or 0,
                'latest_sync_messages_processed':job.get('messages_processed') or 0,
                'latest_sync_events_detected':job.get('events_detected') or 0,
                'latest_sync_error':job.get('error_message'),
            })
        return stats


def summarize_selection_tracking_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure summary used by the API and regression tests."""
    lifecycle_groups = {
        'selected': ('SELECTED','FINAL_SELECTION_CONFIRMED'),
        'offers_received': ('OFFER_INDICATION','OFFER_IN_PROGRESS','OFFER_APPROVED','OFFER_LETTER_RECEIVED','APPOINTMENT_LETTER_RECEIVED'),
        'offers_accepted': ('OFFER_ACCEPTED',),
        'joining_confirmed': ('JOINING_CONFIRMED',),
        'joined': ('JOINED',),
    }
    truth=[event for event in events if str(event.get('validation_status') or '').upper() in {'AUTO_VALIDATED','APPROVED'} and str(event.get('review_status') or '').upper() not in {'FALSE_POSITIVE','DUPLICATE','REJECTED','IGNORED'}]
    filters: dict[str,list[str]]={}
    for key,statuses in lifecycle_groups.items():
        filters[key]=sorted({str(event.get('canonical_candidate_id') or event.get('candidate_id')) for event in truth if event.get('primary_status') in statuses})
    filters['automation_pending']=sorted({
        str(event.get('id')) for event in events
        if event.get('id')
        and (
            str(event.get('automation_state') or '').upper() == 'AI_RETRY_PENDING'
            or str(event.get('primary_status') or '').upper() == 'AI_RETRY_PENDING'
            or (
                str(event.get('review_status') or '').upper() == 'PENDING'
                and str(event.get('validation_status') or '').upper() in {'NEEDS_REVIEW','RETRY_PENDING'}
            )
            or str(event.get('cleanup_version') or '') == 'manual_content_audit_keep_v1'
        )
    })
    metrics={key:len(value) for key,value in filters.items()}
    # Backward-compatible aliases for older clients; all originate here.
    metrics.update({
        'needs_review':metrics['automation_pending'],
        'pending_reviews':metrics['automation_pending'],
        'selections_detected':metrics['selected'],
        'offers_accepted':metrics['offers_accepted'],
        'joining_confirmations':metrics['joining_confirmed'],
        'candidates_joined':metrics['joined'],
    })
    return {'metrics':metrics,'filters':filters}


def selection_tracking_stats() -> dict[str, Any]:
    """Central source of truth for all Selection & Offer dashboard cards."""
    predicate, params = qualified_event_sql('e')
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(f"""SELECT e.id,e.candidate_id,e.canonical_candidate_id,e.primary_status,
          e.review_status,e.validation_status,e.cleanup_version,e.automation_state
          FROM ai_recruitment_events e WHERE {predicate}""",params)
        events=_rows(cur)
    return summarize_selection_tracking_events(events)


def review_event(event_id:str, action:str, reviewer:str, notes:str='', changes:dict[str,Any]|None=None)->dict[str,Any]:
    status={'approve':'APPROVED','reject':'REJECTED','false-positive':'FALSE_POSITIVE','duplicate':'DUPLICATE'}.get(action,action.upper())
    validation={'APPROVED':'APPROVED','FALSE_POSITIVE':'FALSE_POSITIVE','DUPLICATE':'REJECTED','REJECTED':'REJECTED'}.get(status,'NEEDS_REVIEW')
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE ai_recruitment_events SET review_status=%s,validation_status=%s,reviewed_by=%s,reviewed_at=now(),review_notes=%s,updated_at=now() WHERE id=%s RETURNING *",(status,validation,reviewer,notes,event_id)); rows=_rows(cur)
        if rows:
            cur.execute("INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,new_value,created_at) VALUES(%s,%s,'admin',%s,%s,%s,%s::jsonb,now())",(_id(),reviewer,'EVENT_'+status,rows[0]['candidate_id'],event_id,json.dumps({'notes':notes,'changes':changes or {}})))
    row=rows[0] if rows else {}
    if row and status=='APPROVED':
        classification=canonical_classification(row.get('structured_result') or {},row.get('primary_status'))
        candidate_status=str(row.get('candidate_status') or _CLASSIFICATION_STATUS[classification])
        apply_candidate_job_status(row,classification,candidate_status,force=True,updated_by=reviewer,review_notes=notes)
    elif row and status in {'REJECTED','FALSE_POSITIVE','DUPLICATE'}:
        rebuild_candidate_job_status(str(row.get('canonical_candidate_id') or row.get('candidate_id')))
    return row


def list_offer_cases(*, status:str|None=None, limit:int=50, offset:int=0)->list[dict[str,Any]]:
    predicate,predicate_params=qualified_event_sql('e')
    where=('c.verification_status=%s AND ' if status else "c.verification_status<>'IGNORED' AND ")+predicate
    params=([status] if status else [])+predicate_params+[limit,offset]
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute(f"SELECT c.* FROM offer_verification_cases c JOIN ai_recruitment_events e ON e.id=c.ai_recruitment_event_id WHERE {where} ORDER BY c.created_at DESC LIMIT %s OFFSET %s",params);return _rows(cur)


def review_offer(case_id:str, action:str, reviewer:str, notes:str='')->dict[str,Any]:
    status={'verify':'VERIFIED','reject':'REJECTED','duplicate':'DUPLICATE','dispute':'CANDIDATE_DISPUTED'}.get(action)
    if not status:raise ValueError('Invalid offer review action')
    with get_connection() as conn,conn.cursor() as cur:
        cur.execute("UPDATE offer_verification_cases SET verification_status=%s,reviewed_by=%s,reviewed_at=now(),notes=%s,updated_at=now() WHERE id=%s RETURNING *",(status,reviewer,notes,case_id));rows=_rows(cur)
        if rows:cur.execute("INSERT INTO recruitment_audit_log(id,actor,role,action,candidate_id,source_id,new_value,created_at) VALUES(%s,%s,'admin',%s,%s,%s,%s::jsonb,now())",(_id(),reviewer,'OFFER_'+status,rows[0]['candidate_id'],case_id,json.dumps({'notes':notes})))
    return rows[0] if rows else {}


def _prompt_provenance(result: dict[str, Any]) -> tuple[str, str]:
    """(prompt_name, prompt_version) of what actually decided this result.

    Until 13 Nov 2026 every event was stamped recruitment_email_status_
    extraction_v3 / v3 whatever ran, so no stored row could say which prompt
    produced its label. A result carrying a Prompt 12 verdict names Prompt 12
    (pinned by the hash of its text) beside the details reader.
    """
    prompt12 = result.get("prompt12") or {}
    if prompt12.get("prompt_version"):
        return ("prompt12+recruitment_email_status_extraction_v4", str(prompt12["prompt_version"]))
    return ("recruitment_email_status_extraction_v3", "v3")


def canonical_classification(result: dict[str, Any] | None = None, status: str | None = None) -> str:
    result = result or {}
    explicit = str(result.get("classification") or "").strip().lower()
    if explicit == 'needs_review':
        return 'ai_retry_pending'
    if explicit in CANONICAL_CLASSIFICATIONS:
        return explicit
    return _STATUS_CLASSIFICATION.get(str(status or result.get("primary_status") or result.get("status") or "").upper(), "ai_retry_pending")


def booking_source_message(provider_message_id: str) -> dict[str, Any] | None:
    """Read source proof for an existing slot, never infer from model prose.

    Ambiguous provider IDs cannot establish identity. Database errors propagate
    so an unavailable proof store cannot turn a retry into a second booking.
    """
    if not provider_message_id or not use_postgres():
        return None
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute('SET TRANSACTION READ ONLY')
        cur.execute('SELECT subject,body_text,html_body_text,sent_at FROM mailbox_messages WHERE provider_message_id=%s LIMIT 2', (provider_message_id,))
        rows = _rows(cur)
    return rows[0] if len(rows) == 1 else None


# A re-read that settles a mail clears the retry flag its first read left.
# Without this a reprocess only touched `updated_at`: the Innominds offer of
# 24 Aug 2026 was re-read on 12 Nov as offer_received at 1.0 and still sat in
# AI Retry. A re-read never raises a flag, and leaves any other priority alone.
_REREAD_PRIORITY_SQL = """CASE WHEN priority IN ('retry_pending','review_required')
                AND %s NOT IN ('retry_pending','review_required') THEN %s ELSE priority END"""


def notification_priority(classification: str, *, confidence: float, requires_review: bool = False) -> str:
    if requires_review or confidence < float(__import__('os').getenv('OLLAMA_CONFIDENCE_THRESHOLD', '0.75')):
        return "retry_pending"
    if classification in {"job_selection_confirmed", "offer_received", "joining_confirmed", "offer_accepted", "onboarding_started", "interview_confirmed", "interview_rescheduled", "interview_cancelled", "final_round_cleared", "post_interview_shortlisted"}:
        return "high"
    if classification in {"background_verification", "document_verification", "compensation_confirmation", "joining_date_updated", "hr_confirmation"}:
        return "medium"
    return "informational"


def record_analysis(
    message_id: str,
    candidate_id: str,
    result: dict[str, Any] | None,
    *,
    model: str | None,
    processing_status: str,
    error_code: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    value = dict(result or {})
    trace = dict(value.get("_decision_trace") or {})
    deterministic_context = trace.get("deterministic_context")
    relevance_result = trace.get("recruitment_relevance_result")
    primary_result = trace.get("primary_model_result")
    validator_result = trace.get("validator_model_result")
    reconciled_result = trace.get("reconciled_result")
    backend_result = trace.get("backend_validated_final_result") or value

    def json_value(item: Any) -> str | None:
        return json.dumps(item, default=str) if item is not None else None

    classification = canonical_classification(value)
    confidence = max(0.0, min(1.0, float(value.get("confidence") or 0)))
    candidate_status = str(value.get("candidate_status") or _CLASSIFICATION_STATUS[classification])
    analysis_id = _id()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO mail_ai_analyses(
          id,mailbox_message_id,candidate_id,model_name,model_version,classification,candidate_status,
          confidence,summary,reason,recommended_action,raw_ai_response,validated_response,
          deterministic_context,recruitment_relevance_result,primary_model_result,
          validator_model_result,reconciled_result,backend_validated_final_result,
          processing_status,error_code,error_message,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,
          %s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s,now(),now())
          ON CONFLICT(mailbox_message_id) DO UPDATE SET model_name=EXCLUDED.model_name,
            model_version=EXCLUDED.model_version,classification=EXCLUDED.classification,
            candidate_status=EXCLUDED.candidate_status,confidence=EXCLUDED.confidence,
            summary=EXCLUDED.summary,reason=EXCLUDED.reason,recommended_action=EXCLUDED.recommended_action,
            raw_ai_response=EXCLUDED.raw_ai_response,validated_response=EXCLUDED.validated_response,
            deterministic_context=EXCLUDED.deterministic_context,
            recruitment_relevance_result=EXCLUDED.recruitment_relevance_result,
            primary_model_result=EXCLUDED.primary_model_result,
            validator_model_result=EXCLUDED.validator_model_result,
            reconciled_result=EXCLUDED.reconciled_result,
            backend_validated_final_result=EXCLUDED.backend_validated_final_result,
            processing_status=EXCLUDED.processing_status,error_code=EXCLUDED.error_code,
            error_message=EXCLUDED.error_message,updated_at=now() RETURNING *""",
          (analysis_id,message_id,candidate_id,model,(value.get('schema_version') or 'selection_offer_event_v1'),classification,
           candidate_status,confidence,str(value.get('summary') or '')[:1000],str(value.get('reason') or value.get('ignore_reason') or '')[:1000],
            str(value.get('recommended_action') or '')[:1000],json_value(primary_result or value),json_value(backend_result),
            json_value(deterministic_context),json_value(relevance_result),json_value(primary_result),
            json_value(validator_result),json_value(reconciled_result),json_value(backend_result),
            processing_status,error_code,str(error_message or '')[:400] or None))
        row=_rows(cur)[0]
        cur.execute("""UPDATE mail_ai_analyses SET ai_status=%s,validation_status=%s,
          email_intent=%s,document_type=%s,evidence_summary=%s WHERE id=%s RETURNING *""",(
          value.get('ai_status') or ('RETRY_PENDING' if processing_status=='RETRY_PENDING' else 'ANALYZED'),
          value.get('validation_status') or 'RETRY_PENDING',value.get('email_intent'),value.get('document_type'),
          value.get('evidence_summary') or value.get('summary'),row['id']))
        return _rows(cur)[0]


def _candidate_snapshot(candidate_id: str, structured: dict[str, Any]) -> tuple[str | None, str | None]:
    try:
        from features import candidate_store
        row = candidate_store.get_candidate(candidate_id) or {}
    except Exception:
        row = {}
    candidate = structured.get("candidate") or {}
    return (row.get("name") or candidate.get("name"), candidate.get("email"))


_CLASSIFICATIONS_BY_STATUS_LABEL: dict[str, set[str]] = {}
for _cls, _label in _CLASSIFICATION_STATUS.items():
    _CLASSIFICATIONS_BY_STATUS_LABEL.setdefault(_label, set()).add(_cls)


def _agreeing_candidate_status(result: dict[str, Any], classification: str) -> str:
    """The label shown on the alert, forced to agree with the classification.

    `status` and `candidate_status` are separate fields in the model's answer
    and they can contradict each other. An Innominds "Welcome aboard, please
    complete the pre-onboarding formalities" came back as JOINING_CONFIRMED
    with a candidate_status of "Profile Active" - the label belonging to
    not_relevant - so a Selection Related alert was headed with the words for
    nothing having happened.

    Grouping, filtering and the alert sound all key on the classification, so
    the label has to key on it too. A label that belongs to other
    classifications is replaced; one this map has never heard of is left alone,
    since the model may be more specific than the map.
    """
    proposed = str(result.get("candidate_status") or "").strip()
    canonical = _CLASSIFICATION_STATUS[classification]
    if not proposed or proposed == 'Needs Review':
        return canonical
    owners = _CLASSIFICATIONS_BY_STATUS_LABEL.get(proposed)
    if owners is not None and classification not in owners:
        return canonical
    return proposed


def apply_candidate_job_status(event: dict[str, Any], classification: str, candidate_status: str, *, force: bool = False, updated_by: str = "system", review_notes: str = "") -> bool:
    """Apply only high-confidence, monotonic candidate status transitions."""
    confidence = float(event.get("confidence") or 0)
    threshold = max(0.0, min(1.0, float(__import__('os').getenv('OLLAMA_CONFIDENCE_THRESHOLD', __import__('os').getenv('AI_RECRUITMENT_AUTO_ACCEPT_THRESHOLD', '0.90')))))
    validation=str(event.get('validation_status') or (event.get('structured_result') or {}).get('validation_status') or '').upper()
    if not force and (validation != 'AUTO_VALIDATED' or confidence < threshold or classification in {"needs_review", "not_relevant", "interview_update"}):
        return False
    candidate_id = str(event.get("canonical_candidate_id") or canonical_candidate_id(str(event["candidate_id"])))
    new_rank = _STATUS_RANK.get(candidate_status, 0)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM candidate_job_status WHERE candidate_id=%s FOR UPDATE", (candidate_id,))
        previous_rows = _rows(cur) if cur.description else []
        previous = previous_rows[0] if previous_rows else None
        previous_status = previous.get("status") if previous else None
        previous_rank = int(previous.get("status_rank") or 0) if previous else -1
        valid_terminal = (
            classification in {"offer_declined","offer_revoked"} and previous_status in {"Offer Received","Offer Accepted"}
        ) or (classification == "candidate_rejected" and previous_rank < _STATUS_RANK["Selected"])
        if previous and new_rank < previous_rank and not valid_terminal and not force:
            return False
        cur.execute("SELECT provider_message_id FROM mailbox_messages WHERE id=%s", (event.get("mailbox_message_id"),))
        provider_row = cur.fetchone()
        gmail_message_id = provider_row[0] if provider_row else None
        cur.execute("""INSERT INTO candidate_job_status(candidate_id,status,status_rank,source,source_id,gmail_message_id,classification,confidence,validation_status,updated_at)
          VALUES(%s,%s,%s,'AI Mail Monitoring',%s,%s,%s,%s,%s,now())
          ON CONFLICT(candidate_id) DO UPDATE SET status=EXCLUDED.status,status_rank=EXCLUDED.status_rank,
            source=EXCLUDED.source,source_id=EXCLUDED.source_id,gmail_message_id=EXCLUDED.gmail_message_id,
          classification=EXCLUDED.classification,confidence=EXCLUDED.confidence,
          validation_status=EXCLUDED.validation_status,updated_at=now()""",
          (candidate_id,candidate_status,new_rank,event.get('id'),gmail_message_id,classification,confidence,'APPROVED' if force else validation))
        cur.execute("""INSERT INTO candidate_status_history(id,candidate_id,previous_detected_status,new_detected_status,
          confirmed_status,source_type,source_id,gmail_message_id,ai_classification,confidence,updated_by,
          reviewed_by,reviewed_at,review_notes,created_at)
          VALUES(%s,%s,%s,%s,%s,'AI Mail Monitoring',%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN now() ELSE NULL END,%s,now())""",
          (_id(),candidate_id,previous_status,candidate_status,candidate_status if force else None,event.get('id'),gmail_message_id,
           classification,confidence,updated_by,updated_by if force else None,force,review_notes if force else None))
        cur.execute("UPDATE candidate_status_history SET validation_status=%s WHERE source_id=%s AND validation_status IS NULL",('APPROVED' if force else validation,event.get('id')))
    return previous_status != candidate_status


def rebuild_candidate_job_status(candidate_id: str) -> None:
    """Rebuild one derived current-state row from validated event truth."""
    canonical = canonical_candidate_id(candidate_id)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT e.*,m.provider_message_id FROM ai_recruitment_events e
          LEFT JOIN mailbox_messages m ON m.id=e.mailbox_message_id
          WHERE COALESCE(e.canonical_candidate_id,e.candidate_id)=%s
            AND e.validation_status IN('AUTO_VALIDATED','APPROVED')
            AND e.review_status NOT IN('FALSE_POSITIVE','DUPLICATE','REJECTED','IGNORED')
          ORDER BY CASE e.primary_status
            WHEN 'JOINED' THEN 90 WHEN 'POST_SELECTION_ONBOARDING' THEN 80
            WHEN 'JOINING_CONFIRMED' THEN 70 WHEN 'OFFER_ACCEPTED' THEN 60
            WHEN 'APPOINTMENT_LETTER_RECEIVED' THEN 50 WHEN 'OFFER_LETTER_RECEIVED' THEN 50
            WHEN 'OFFER_APPROVED' THEN 50 WHEN 'OFFER_IN_PROGRESS' THEN 50
            WHEN 'OFFER_INDICATION' THEN 50 WHEN 'FINAL_SELECTION_CONFIRMED' THEN 40
            WHEN 'SELECTED' THEN 40 ELSE 0 END DESC,e.created_at DESC LIMIT 1""",(canonical,))
        rows=_rows(cur)
        if not rows:
            cur.execute("DELETE FROM candidate_job_status WHERE candidate_id=%s AND source='AI Mail Monitoring'",(canonical,))
            return
        event=rows[0]
        classification=canonical_classification(event.get('structured_result') or {},event.get('primary_status'))
        status=str(event.get('candidate_status') or _CLASSIFICATION_STATUS[classification])
        rank=_STATUS_RANK.get(status,0)
        cur.execute("""INSERT INTO candidate_job_status(candidate_id,status,status_rank,source,source_id,gmail_message_id,
          classification,confidence,validation_status,updated_at)
          VALUES(%s,%s,%s,'AI Mail Monitoring',%s,%s,%s,%s,%s,now())
          ON CONFLICT(candidate_id) DO UPDATE SET status=EXCLUDED.status,status_rank=EXCLUDED.status_rank,
          source=EXCLUDED.source,source_id=EXCLUDED.source_id,gmail_message_id=EXCLUDED.gmail_message_id,
          classification=EXCLUDED.classification,confidence=EXCLUDED.confidence,
          validation_status=EXCLUDED.validation_status,updated_at=now()""",
          (canonical,status,rank,event.get('id'),event.get('provider_message_id'),classification,event.get('confidence'),event.get('validation_status')))


def notification_is_tracked(classification: str) -> bool:
    """Return True if the classification belongs to a tracked notification category.

    Mail Monitoring Notifications track only:
    - Auto interview slot booking (interview_confirmed, interview_rescheduled, interview_cancelled)
    - Job confirmed monitoring mails (job_selection_confirmed, offer_received, offer_accepted, joining_confirmed)
    """
    return classification in TRACKED_NOTIFICATION_CLASSIFICATIONS


def should_route_to_mail_alert(
    event: dict[str, Any],
    analysis: dict[str, Any],
    *,
    source: dict[str, Any] | None = None,
    today: date | None = None,
) -> bool:
    """Return whether a persisted event belongs on the Mail Alerts screen.

    A valid tracked classification is now enough. This used to demand that the
    model's evidence `meaning` fields matched a fixed vocabulary whenever the
    event needed review, and that second opinion silently withheld 171 real
    events: flocareer interview reminders, an owlsure L1 discussion, an
    Innominds "complete the pre-onboarding formalities", a digiverifier
    employment-BGV invitation. Each was classified correctly, persisted
    correctly, and never shown to anyone. The failure left no trace, because a
    withheld notification logs nothing.

    Precision belongs upstream, where it can be reasoned about: banking,
    job-board, promotional and service-ad mail is excluded deterministically by
    `routing_decision` and `job_board_notification` before Ollama is called at
    all. Judging the model's own vocabulary after the fact could only ever
    reject work that had already passed those checks.

    Interview alerts still need a current or future schedule - a rescan must not
    reopen last month's interviews - and an invalid or errored classification
    still goes to Needs Review rather than being dropped.
    """
    structured = event.get("structured_result") or {}
    if isinstance(structured, str):
        structured = json.loads(structured)
    if structured.get("_suppress_monitoring_notification"):
        return False

    classification = canonical_classification(
        analysis,
        str(event.get("primary_status") or ""),
    )
    if not notification_is_tracked(classification):
        return False

    # A model-produced alert needs the separate relevance gate to have
    # established an actual recipient hiring process. Whether a quoted sentence
    # proves the transition (`backend_transition_validated`) no longer decides
    # whether the alert exists (owner decision, 6 Nov 2026: it withheld real
    # offers on wording); it still decides booking and stage changes.
    # Trusted RFC calendar sources keep their existing independent path.
    source_name = str(structured.get("classification_source") or "").upper()
    # An interview is Prompt 12's call (owner, 13 Nov 2026): its verdict, not
    # the relevance gate, decides whether an interview alert may exist.
    from services.prompt12_classifier import INTERVIEW_CLASSIFICATIONS, verdict_allows
    prompt12 = structured.get("prompt12") or {}
    if classification in INTERVIEW_CLASSIFICATIONS and prompt12:
        if not verdict_allows(classification, structured):
            return False
    elif source_name == "OLLAMA":
        relevance = structured.get("recruitment_relevance_result") or {}
        if str(relevance.get("decision") or "").upper() != "ESTABLISHED":
            return False

    if classification in {"interview_confirmed", "interview_rescheduled"}:
        # Only scheduled interview transitions have a date proof obligation.
        # A shortlist is the outcome before a schedule exists, so applying this
        # gate to every `interview_*` classification made the tracked
        # interview_shortlisted category impossible to notify.
        interview = structured.get("interview") or {}
        raw_date = str(interview.get("date") or event.get("interview_date") or "").strip()
        try:
            scheduled_date = date.fromisoformat(raw_date)
        except ValueError:
            # Prompt 12 found a booked interview but no reader could pin its
            # date: the alert is the only way a person learns of it (it is
            # not bookable, so nothing is booked on a guess).
            return prompt12.get("verdict") == "SCHEDULED"
        if scheduled_date < (today or date.today()):
            return False

    if classification.startswith("interview_"):
        # "Trust the classification" means trust Ollama's. These two sources are
        # what the pipeline writes when Ollama produced nothing: during an
        # outage the fallback derives a status from routing context alone, so a
        # newsletter carrying a date could otherwise become an interview alert
        # with no model having read it. A real Ollama classification never
        # reaches this check.
        if source_name in {"FALLBACK", "FAILURE_REVIEW"}:
            subject = str((source or {}).get("subject") or event.get("subject") or "")
            if not any(
                cue in subject.casefold()
                for cue in ("interview", "technical screening", "screening round")
            ):
                return False

    return True


# Classifications whose alert, with this company, shows the candidate is past selection.
_SELECTION_CONTEXT_CLASSIFICATIONS = (
    "offer_received", "offer_accepted", "joining_confirmed", "joining_date_updated",
    "onboarding_started", "background_verification", "document_verification",
    "compensation_confirmation",
)


# What a Selection mail may be filed under instead (`selection_alert_filing`).
_SELECTION_REFILINGS = ("interview_shortlisted", "post_interview_shortlisted")


def _selection_alert_filing(cur, event, structured, classification, message_id, subject) -> str:
    """Selection only on the mail's own evidence (`selection_alert_filing`)."""
    from services.recruitment_semantics import SELECTION_ALERT_CLASSIFICATIONS, selection_alert_filing
    if classification not in SELECTION_ALERT_CLASSIFICATIONS:
        return classification
    from services.recruitment_mail_agent import clean_email
    cur.execute("SELECT coalesce(nullif(body_text,''),html_body_text,'') FROM mailbox_messages WHERE id=%s", (message_id,))
    row = cur.fetchone()
    company = str((structured.get("company") or {}).get("name") or event.get("company_name") or "").strip().lower()
    context = False
    if company:
        cur.execute(f"""SELECT 1 FROM mail_monitoring_notifications WHERE candidate_id=%s
          AND split_part({NOTIFICATION_COMPANY_KEY_SQL},' ',1)=split_part(%s,' ',1)
          AND classification = ANY(%s) LIMIT 1""",
          (event.get("candidate_id"), company, list(_SELECTION_CONTEXT_CLASSIFICATIONS)))
        context = cur.fetchone() is not None
    return selection_alert_filing(
        classification, [str(subject or ""), clean_email(str((row or [""])[0] or ""))], selection_context=context,
    )


def create_monitoring_notification(
    event: dict[str, Any],
    analysis: dict[str, Any],
    *,
    silent: bool = False,
) -> dict[str, Any]:
    """Create a user-facing notification only for tracked classifications.

    Only auto interview slot booking and job confirmed monitoring mails produce
    notifications. Other classifications are still processed for candidate status
    updates and offer tracking but do not generate notifications.

    `silent=True` writes the alert without the `notification_created` realtime
    event. The browser turns that event into a sound, and a sound is a claim
    that something just happened. Recovering an alert for mail that arrived
    weeks ago is worth doing -- the alert was genuinely missed and belongs on
    the screen -- but announcing it is not: it would interrupt an operator for
    a month-old email and, done in bulk, would fire once per recovered row.
    Live classification never passes this; only a backfill does.
    """
    message_id = event.get("mailbox_message_id")
    structured = event.get("structured_result") or {}
    if isinstance(structured, str):
        structured = json.loads(structured)
    classification = str(analysis["classification"])
    candidate_status = str(analysis.get("candidate_status") or _CLASSIFICATION_STATUS[classification])

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT m.provider_message_id,m.provider_thread_id,m.subject,m.sender_name,m.sender_email,m.sent_at,m.mailbox_id,m.recipient_email
          FROM mailbox_messages m WHERE m.id=%s""", (message_id,))
        source = cur.fetchone()
        if not source:
            raise ValueError("Mailbox message not found for notification")
        provider_id,thread_id,subject,sender_name,sender_email,sent_at,mailbox_id,recipient_email = source
        filed = _selection_alert_filing(cur, event, structured, classification, message_id, subject)
        if filed != classification:
            classification = filed
            candidate_status = _CLASSIFICATION_STATUS[filed]
            if not notification_is_tracked(classification):
                # An unproven selection claim: no alert anywhere.
                return {}
        source_row = {
            "provider_message_id": provider_id,
            "provider_thread_id": thread_id,
            "subject": subject,
            "sender_name": sender_name,
            "sender_email": sender_email,
            "sent_at": sent_at,
            "mailbox_id": mailbox_id,
            "recipient_email": recipient_email,
        }
        if not should_route_to_mail_alert(event, analysis, source=source_row):
            return {}
        if classification in INTERVIEW_RELATED_CLASSIFICATIONS and _alert_trashed(cur, provider_id):
            # An operator removed this email's alert (migration 038). The
            # database refuses the row anyway; saying so here keeps the
            # caller's "not routed" path instead of a missing-row surprise.
            return {}
        from services.prompt12_classifier import verdict_allows
        if (classification in INTERVIEW_RELATED_CLASSIFICATIONS - {"interview_needs_reading"}
                and not verdict_allows(classification, structured)):
            # Only Prompt 12 creates interview alerts (owner, 13 Nov 2026): a new
            # one needs this mail's own SCHEDULED/CANCELED verdict. An alert
            # that already exists is still updated; none is created from an old
            # event, a recovery pass or another reader's interview label.
            cur.execute("SELECT 1 FROM mail_monitoring_notifications WHERE gmail_message_id=%s"
                        " AND classification=%s LIMIT 1", (provider_id, classification))
            if cur.fetchone() is None:
                return {}

        name, email = _candidate_snapshot(str(event["candidate_id"]), structured)
        # Keep source provenance on the event, but use the same stable person
        # as booking/lifecycle for new interview alert projections.
        notification_candidate_id = (
            canonical_candidate_id(str(event['candidate_id']))
            if classification in _INTERVIEW_CLASSIFICATIONS else event['candidate_id']
        )
        # A Selection mail filed before under another of its possible
        # classifications is the same alert: a later offer from that company
        # can change how a re-read mail is filed.
        confidence = float(event.get("confidence") or analysis.get("confidence") or 0)
        priority = notification_priority(classification, confidence=confidence, requires_review=bool(event.get("requires_manual_review")))
        if str(analysis["classification"]) in SELECTION_RELATED_CLASSIFICATIONS or classification in SELECTION_RELATED_CLASSIFICATIONS:
            # One mail is one Selection alert (16 Nov 2026). A re-read that
            # files it differently -- HR Confirmation then Joining Confirmed, or
            # a "Needs reading" mail the reader later managed to read -- moves
            # the existing alert to the newer reading; read state, dismissal and
            # id are kept, and no second alert is made.
            cur.execute("""SELECT id, classification FROM mail_monitoring_notifications
              WHERE gmail_message_id=%s AND classification = ANY(%s)
              ORDER BY classification = %s DESC, dismissed_at IS NULL DESC, created_at DESC, id LIMIT 1""",
              (provider_id, sorted({str(analysis["classification"]), classification, *_SELECTION_REFILINGS,
                                    *SELECTION_RELATED_CLASSIFICATIONS}), classification))
            found = cur.fetchone()
            if found:
                if (found[1] != classification and classification in SELECTION_RELATED_CLASSIFICATIONS
                        and found[1] in SELECTION_RELATED_CLASSIFICATIONS):
                    cur.execute("""UPDATE mail_monitoring_notifications SET updated_at=now(),
                      classification=%s, candidate_status=%s, ai_recruitment_event_id=%s, email_analysis_id=%s,
                      priority=""" + _REREAD_PRIORITY_SQL + """
                      WHERE id=%s RETURNING *""",
                      (classification, candidate_status, event['id'], analysis['id'], priority, priority, found[0]))
                else:
                    cur.execute("""UPDATE mail_monitoring_notifications SET updated_at=now(),
                      priority=""" + _REREAD_PRIORITY_SQL + """
                      WHERE id=%s RETURNING *""", (priority, priority, found[0]))
                existing = _rows(cur)
                if existing:
                    return existing[0]
        # An identical copy of a mail that already has its Selection alert: the
        # sender delivered it twice. One mail, one alert. Selection only:
        # interview alerts drive booking, which has its own one-booking rule.
        copy = (_same_mail_alert(cur, candidate_id=str(notification_candidate_id), provider_id=provider_id,
                                 sender_email=sender_email, subject=subject, sent_at=sent_at,
                                 classifications=SELECTION_RELATED_CLASSIFICATIONS, other_message_only=True)
                if classification in SELECTION_RELATED_CLASSIFICATIONS else None)
        if copy:
            return copy
        notification_id = _id()
        company = structured.get("company") or {}
        job = structured.get("job") or {}
        reason = str(structured.get("reason") or structured.get("ignore_reason") or '')[:1000]
        action = str(structured.get("recommended_action") or '')[:1000]
        cur.execute("""INSERT INTO mail_monitoring_notifications(id,candidate_id,candidate_name,candidate_email,
          gmail_account_id,gmail_message_id,gmail_thread_id,email_analysis_id,ai_recruitment_event_id,
          classification,candidate_status,company_name,job_role,email_subject,sender_name,sender_email,
          email_received_at,ai_confidence,ai_summary,ai_reason,recommended_action,priority,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),now())
          ON CONFLICT(gmail_message_id,classification) DO NOTHING RETURNING *""",
          (notification_id,notification_candidate_id,name,email or recipient_email,mailbox_id,provider_id,thread_id,analysis['id'],event['id'],
           classification,candidate_status,company.get('name') or event.get('company_name'),job.get('title') or event.get('job_title'),
           subject,sender_name,sender_email,sent_at,confidence,str(event.get('summary') or structured.get('summary') or '')[:1000],
           reason,action,priority))
        inserted = _rows(cur)
        if not inserted:
            # A reprocess updates the existing row but is not a second alert.
            # Returning the same distinction to the caller prevents it from
            # publishing another `notification_created` event and sound.
            cur.execute("""UPDATE mail_monitoring_notifications SET updated_at=now(),
              priority=""" + _REREAD_PRIORITY_SQL + """
              WHERE gmail_message_id=%s AND classification=%s RETURNING *""",
              (priority, priority, provider_id, classification))
            existing = _rows(cur)
            # Nothing inserted and nothing to update: the trash trigger skipped
            # the row. That is "no alert", not an error.
            return existing[0] if existing else {}

        notification = inserted[0]
        # The notification row and its creation event are one transaction. A
        # process exit between persistence and WebSocket fan-out can therefore
        # delay delivery, but can no longer leave a genuine alert with no
        # durable realtime event for replay/tailing.
        realtime_payload = {
            "notification_id": notification["id"],
            "candidate_id": notification_candidate_id,
            "candidate_name": notification.get("candidate_name"),
            "company_name": notification.get("company_name"),
            "classification": classification,
            "status": candidate_status,
            "confidence": round(confidence * 100),
            "priority": priority,
            "provider_message_id": provider_id,
        }
        if silent:
            notification["_created_realtime_event"] = None
            notification["_recovered_silently"] = True
            return notification
        notification["_created_realtime_event"] = _record_realtime_event(
            cur, "notification_created", realtime_payload,
        )
        return notification


def recover_missing_notifications(
    start: str,
    end: str,
    *,
    silent: bool = True,
    limit: int | None = None,
) -> dict[str, Any]:
    """Write the alerts that tracked, already-classified events never produced.

    An event can be classified correctly and still never reach the Mail Alerts
    screen, because routing is decided separately and a routing bug leaves the
    event untouched. 92 August `interview_shortlisted` events are exactly that:
    each one correct, each one invisible, because the gate applied an
    interview-date requirement to a classification that by definition has no
    date yet. Nothing about them needs reclassifying -- re-running the model
    would spend hours to reproduce the answers already on record.

    So this replays only the routing decision, through the same
    `create_monitoring_notification` the live path uses, which re-checks
    `should_route_to_mail_alert` itself and is idempotent on
    (gmail_message_id, classification). Rows that should not be alerts stay out
    on their own merits; rows already alerted are left alone.

    Silent by default: see `create_monitoring_notification`.
    """
    recovered: list[dict[str, Any]] = []
    skipped_existing = 0
    not_routable = 0

    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT e.id
                 FROM ai_recruitment_events e
                 JOIN mailbox_messages m ON m.id = e.mailbox_message_id
            LEFT JOIN mail_monitoring_notifications n
                   ON n.ai_recruitment_event_id = e.id
                WHERE m.sent_at >= %s AND m.sent_at < %s
                  AND e.classification = ANY(%s)
                  AND n.id IS NULL
             ORDER BY m.sent_at""",
            (start, end, sorted(TRACKED_NOTIFICATION_CLASSIFICATIONS)),
        )
        event_ids = [row["id"] for row in _rows(cur)]

    if limit is not None:
        event_ids = event_ids[:limit]

    for event_id in event_ids:
        with get_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM ai_recruitment_events WHERE id=%s", (event_id,))
            rows = _rows(cur)
            if not rows:
                continue
            event = rows[0]
            cur.execute(
                """SELECT * FROM mail_ai_analyses WHERE mailbox_message_id=%s
                   ORDER BY created_at DESC LIMIT 1""",
                (event["mailbox_message_id"],),
            )
            analyses = _rows(cur)
        if not analyses:
            # No recorded analysis means nothing to attribute the alert to, and
            # inventing one would fabricate the evidence the alert rests on.
            not_routable += 1
            continue
        analysis = analyses[0]
        analysis["classification"] = event["classification"]
        analysis["candidate_status"] = event.get("candidate_status")

        notification = create_monitoring_notification(event, analysis, silent=silent)
        if not notification:
            not_routable += 1
            continue
        if notification.get("_recovered_silently") or notification.get("_created_realtime_event"):
            recovered.append({
                "event_id": event_id,
                "notification_id": notification["id"],
                "classification": event["classification"],
                "recovered_now": True,
                "sound_fired": not silent,
            })
        else:
            skipped_existing += 1

    return {
        "candidates_considered": len(event_ids),
        "recovered": recovered,
        "recovered_count": len(recovered),
        "already_alerted": skipped_existing,
        "not_routable": not_routable,
        "sound_fired": not silent,
    }


def finalize_detection(event: dict[str, Any], *, result: dict[str, Any], model: str, duration_ms: int) -> dict[str, Any]:
    """Persist analysis, safe candidate state and notification after the event."""
    classification = canonical_classification(result)
    candidate_status = _agreeing_candidate_status(result, classification)
    result["classification"] = classification
    result["candidate_status"] = candidate_status
    try:
        from features import candidate_store
        mapping_confirmed = candidate_store.get_candidate(str(event["candidate_id"])) is not None
    except Exception:
        mapping_confirmed = False
    if not mapping_confirmed:
        classification="ai_retry_pending";candidate_status="AI Retry Pending"
        result.update(classification=classification,candidate_status=candidate_status,requires_manual_review=False,
                      validation_status='RETRY_PENDING',automation_decision='AI_RETRY_PENDING',
                      reason="Candidate mapping could not be confirmed",risk_flags=list(dict.fromkeys((result.get('risk_flags') or [])+['CANDIDATE_MAPPING_ISSUE'])))
        record_automation_state(mailbox_message_id=event['mailbox_message_id'], event_id=event['id'],
                                state='AI_RETRY_PENDING', reason='CANDIDATE_MAPPING_ISSUE')
    validation_status=str(result.get('validation_status') or event.get('validation_status') or 'RETRY_PENDING').upper()
    processing_status='RETRY_PENDING' if validation_status=='RETRY_PENDING' else 'CLASSIFIED'
    analysis = record_analysis(event["mailbox_message_id"], event["candidate_id"], result, model=model, processing_status=processing_status)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE ai_recruitment_events SET classification=%s,candidate_status=%s,ai_reason=%s,
          recommended_action=%s,original_ai_result=COALESCE(original_ai_result,%s::jsonb),updated_at=now()
          WHERE id=%s RETURNING *""", (classification,candidate_status,str(result.get('reason') or result.get('ignore_reason') or '')[:1000],
          str(result.get('recommended_action') or '')[:1000],json.dumps(result,default=str),event['id']))
        event = _rows(cur)[0]
    event['validation_status']=validation_status
    status_updated = apply_candidate_job_status(event, classification, candidate_status)
    if status_updated:
        # Off unless AI_OFFER_AUTO_SELECT_ENABLED=true; never fails detection.
        from features import placement_fee
        placement_fee.select_on_offer(str(event.get("candidate_id") or ""), candidate_status)
    if not status_updated and classification not in {"needs_review","ai_retry_pending","not_relevant","interview_update"}:
        with get_connection() as conn,conn.cursor() as cur:
            cur.execute("SELECT status,status_rank FROM candidate_job_status WHERE candidate_id=%s",(event['candidate_id'],));current=cur.fetchone()
        if current and current[0] != candidate_status and int(current[1] or 0) > _STATUS_RANK.get(candidate_status,0):
            event['requires_manual_review']=False
            event['status_conflict']=True
    notification = create_monitoring_notification(event, analysis)
    event["classification"] = classification
    event["candidate_status"] = candidate_status
    event["notification"] = notification
    event["candidate_status_updated"] = status_updated
    return event


def _record_realtime_event(
    cur: Any, event_type: str, payload: dict[str, Any],
) -> dict[str, Any]:
    event_id = _id()
    safe = dict(payload)
    cur.execute("""INSERT INTO mail_realtime_events(id,event_type,notification_id,candidate_id,payload,created_at)
      VALUES(%s,%s,%s,%s,%s::jsonb,now()) RETURNING *""",
      (event_id,event_type,safe.get('notification_id'),safe.get('candidate_id'),json.dumps(safe,default=str)))
    return _rows(cur)[0]


def record_realtime_event(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    with get_connection() as conn, conn.cursor() as cur:
        return _record_realtime_event(cur, event_type, payload)


def list_realtime_events(*, after_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    params: list[Any] = []
    where = ""
    if after_id:
        where = (
            "WHERE (created_at,id)>(SELECT created_at,id "
            "FROM mail_realtime_events WHERE id=%s)"
        )
        params.append(after_id)
    params.append(max(1, min(limit, 500)))
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT * FROM mail_realtime_events {where} ORDER BY created_at ASC, id ASC LIMIT %s", params)
        return _rows(cur)


def latest_realtime_event_id() -> str | None:
    """Return the present end of the durable realtime log.

    ``list_realtime_events(limit=1)`` intentionally returns the *oldest* row so
    replay can run forwards.  It must therefore never be used to bootstrap the
    live tailer: doing so re-emits the whole historical log as live events.
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM mail_realtime_events "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        )
        row = cur.fetchone()
    return str(row[0]) if row else None


#: Priority written on an alert whose interview was read correctly but whose
#: automatic booking was refused or could not be saved. Before 13 Nov 2026 these
#: were written as "retry_pending" and counted as AI retries.
BOOKING_FAILED_PRIORITY = "booking_failed"
#: Booking statuses that mean the booking step failed, not the AI reading.
BOOKING_FAILURE_STATUSES = ("Blocked", "Processing Failed")


def booking_failure_sql(prefix: str = "") -> str:
    """Alerts whose failure is the booking's, for old rows and new alike."""
    p = f"{prefix}." if prefix else ""
    statuses = ", ".join(f"'{status}'" for status in BOOKING_FAILURE_STATUSES)
    return f"(COALESCE({p}booking_status,'') IN ({statuses}) OR {p}priority = '{BOOKING_FAILED_PRIORITY}')"


def failure_kind_of(row: dict[str, Any]) -> str:
    """'booking', 'ai' or '' -- what failed for this alert, read from stored facts.

    A booking failure is one the roster refused or storage dropped after the
    mail was read; an AI failure is a mail the model has not yet read with
    confidence. Derived on read, so alerts written before the split are labelled
    the same way without rewriting them.
    """
    if (str(row.get("booking_status") or "") in BOOKING_FAILURE_STATUSES
            or row.get("priority") == BOOKING_FAILED_PRIORITY):
        return "booking"
    if (row.get("priority") in {"retry_pending", "review_required"}
            or (row.get("booking_status") == "AI_RETRY_PENDING" and not str(row.get("booking_id") or "").strip())):
        return "ai"
    return ""


def notification_filter_sql(
    filters: dict[str, Any] | None = None, prefix: str = "",
) -> tuple[str, list[Any], str]:
    filters = filters or {}
    p = f"{prefix}." if prefix else ""
    rows_clause, rows_params = visible_rows_sql(prefix=prefix)
    where: list[str] = [rows_clause]
    params: list[Any] = list(rows_params)
    exact = {"candidate_id", "candidate_status", "priority"}

    category = CLASSIFICATION_GROUPS.get(str(filters.get("classification_group") or "").strip().lower())
    if filters.get("classification"):
        where.append(f"{p}classification=%s")
        params.append(filters["classification"])
        if category:
            # A status of the other category matches nothing on this one: a
            # page's category bounds every filter under it (6 Dec 2026).
            placeholders = ", ".join("%s" for _ in sorted(category))
            where.append(f"{p}classification IN ({placeholders})")
            params.extend(sorted(category))
    elif filters.get("classification_group"):
        group = CLASSIFICATION_GROUPS.get(
            str(filters["classification_group"]).strip().lower()
        )
        if group:
            placeholders = ", ".join("%s" for _ in sorted(group))
            where.append(f"{p}classification IN ({placeholders})")
            params.extend(sorted(group))
        else:
            tracked_clause, tracked_params = tracked_classification_sql(prefix=prefix)
            where.append(tracked_clause)
            params.extend(tracked_params)
    else:
        tracked_clause, tracked_params = tracked_classification_sql(prefix=prefix)
        where.append(tracked_clause)
        params.extend(tracked_params)

    for field in sorted(exact):
        value = filters.get(field)
        if value not in (None, ""):
            if field == 'candidate_id':
                from services.recruitment_identity import aliases, load_links
                where.append(f'({p}candidate_id=%s OR {p}candidate_id=ANY(%s))')
                params.extend([value, sorted(aliases(str(value), load_links()))])
            elif field == 'priority' and value == 'retry_pending':
                # AI Retry is mail the model has still to read. A booking the
                # model read correctly but the roster refused is filed under
                # Booking failed instead, whatever priority it was stored with.
                where.append(f"{p}priority IN ('retry_pending','review_required')"
                             f" AND NOT {booking_failure_sql(prefix)}")
            elif field == 'priority' and value == BOOKING_FAILED_PRIORITY:
                where.append(booking_failure_sql(prefix))
            else:
                where.append(f"{p}{field}=%s")
                params.append(value)
    booking_result = str(filters.get("booking_result") or "").strip().lower()
    booking_clause, booking_params = booking_result_sql(booking_result, prefix=prefix)
    if booking_clause:
        where.append(booking_clause)
        params.extend(booking_params)
    for field in ("is_read", "is_reviewed"):
        if filters.get(field) is not None:
            where.append(f"{p}{field}=%s")
            params.append(bool(filters[field]))
            if field == "is_read" and bool(filters[field]) is False and not filters.get("classification"):
                where.append(f"{p}classification <> 'recruitment_walkin'")
    if filters.get("company"):
        where.append(f"{p}company_name ILIKE %s"); params.append(f"%{filters['company']}%")
    if filters.get("search"):
        where.append(f"concat_ws(' ',{p}candidate_name,{p}candidate_email,{p}company_name,{p}job_role,{p}email_subject,{p}sender_email,{p}ai_summary) ILIKE %s")
        params.append(f"%{filters['search']}%")
    if filters.get("confidence_min") is not None:
        where.append(f"{p}ai_confidence>=%s"); params.append(float(filters['confidence_min']))
    if filters.get("confidence_max") is not None:
        where.append(f"{p}ai_confidence<=%s"); params.append(float(filters['confidence_max']))
    if filters.get("date_from"):
        where.append(f"{p}created_at::date>=%s"); params.append(filters['date_from'])
    if filters.get("date_to"):
        where.append(f"{p}created_at::date<=%s"); params.append(filters['date_to'])
    clause = " AND ".join(where)
    order = "ASC" if str(filters.get("sort") or "").lower() == "oldest" else "DESC"
    return clause, params, order


def notification_order_sql(order: str = "DESC", prefix: str = "") -> str:
    """Mail Alerts order: when the mail was received, newest first.

    The list used to follow `created_at`, the moment the tool detected the
    mail, so a mail recovered or re-read today sat above one received an hour
    ago. The order is now the Mail received column itself; a row with no
    received time (none in production) falls back to its detection time, and
    the id breaks ties so paging never repeats or skips a row.
    """
    direction = "ASC" if str(order).upper() == "ASC" else "DESC"
    p = f"{prefix}." if prefix else ""
    return (f"COALESCE({p}email_received_at, {p}created_at) {direction}, "
            f"{p}id {direction}")


# One company section per candidate: the same name however it was spaced or
# capitalised. The screen keys its sections with the same rule
# (`companyKey` in MailMonitoringNotifications.jsx).
NOTIFICATION_COMPANY_KEY_SQL = "lower(btrim(COALESCE(company_name, '')))"


def grouped_notification_order_sql(order: str = "DESC") -> str:
    """Candidate -> Company -> Mail, each by its latest Mail received.

    Candidates follow their newest mail (ties by id, exactly as the candidate
    page is chosen), each candidate's companies follow that company's newest
    mail, and the mails of one company are newest first.
    """
    direction = "ASC" if str(order).upper() == "ASC" else "DESC"
    received = "COALESCE(email_received_at, created_at)"
    company = NOTIFICATION_COMPANY_KEY_SQL
    return (f"max({received}) OVER (PARTITION BY candidate_id) {direction}, candidate_id, "
            f"max({received}) OVER (PARTITION BY candidate_id, {company}) {direction}, {company}, "
            f"{received} {direction}, id {direction}")


def count_notifications(filters: dict[str, Any] | None = None) -> int:
    """Exact count of notifications matching the filters without grouping."""
    booking_result = str((filters or {}).get("booking_result") or "").strip().lower()
    if booking_result == "booked":
        # reconcile_booking_claims drops rows whose booking is no longer on the roster
        return len(export_notifications(filters))
    clause, params, _ = notification_filter_sql(filters)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM mail_monitoring_notifications WHERE {clause}", params)
        row = cur.fetchone()
        return int(row[0]) if row else 0



def notification_tab_counts(filters: dict[str, Any] | None = None) -> dict[str, int]:
    """Count the Mail Alerts tabs under one filter snapshot."""
    base = {key: value for key, value in (filters or {}).items() if key not in ("is_read", "priority")}
    tabs = {
        "unread": {"is_read": False},
        "retry": {"priority": "retry_pending"},
        "booking": {"priority": BOOKING_FAILED_PRIORITY},
        "all": {},
    }
    if str(base.get("booking_result") or "").strip().lower() == "booked":
        # Successful bookings already use roster reconciliation before counting.
        return {name: list_notifications(filters={**base, **extra}, limit=1)[1] for name, extra in tabs.items()}

    columns, params = [], []
    for extra in tabs.values():
        clause, clause_params, _ = notification_filter_sql({**base, **extra})
        columns.append(f"count(*) FILTER (WHERE {clause})")
        params.extend(clause_params)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(columns)} FROM mail_monitoring_notifications", params)
        row = cur.fetchone()
    return {name: int(row[index] or 0) for index, name in enumerate(tabs)}


def export_notifications(
    filters: dict[str, Any] | None = None, batch_size: int = 500, *, category_view: bool = False,
) -> list[dict[str, Any]]:
    """Export genuine email notifications with full body, recipient and attachment metadata.

    `category_view`: the rows Selection / Interview Related list under the
    same filters (`category_filter_sql`: the company by its employer key,
    each alert's company resolved from its evidence), with the company named
    as the page names it. Otherwise the filters of the all-alerts page.
    """
    if category_view:
        clause, params, order = category_filter_sql(filters)
    else:
        clause, params, order = notification_filter_sql(filters, prefix="n")
    select_fields = """
        n.id AS notification_id,
        n.candidate_id,
        n.candidate_name,
        n.candidate_email,
        n.company_name,
        n.job_role,
        n.classification,
        n.candidate_status,
        n.ai_confidence,
        n.email_subject,
        n.sender_name,
        n.sender_email,
        n.email_received_at,
        n.created_at AS detected_at,
        n.priority,
        n.is_read,
        n.booking_id,
        n.booking_status,
        n.booking_block_reason,
        n.booking_block_reason_code,
        n.meeting_link,
        n.interview_date,
        n.interview_time,
        n.interview_timezone,
        n.interview_round,
        n.interview_mode,
        n.gmail_message_id,
        n.gmail_thread_id
    """
    records: list[dict[str, Any]] = []
    offset = 0
    with get_connection() as conn, conn.cursor() as cur:
        head, head_params, names = ("", [], {})
        if category_view:
            ctes, head_params, names = _category_head(cur)
            # `n` is the resolved table the page reads; the filter runs on it
            # unaliased, as `category_filter_sql` is written.
            head = (f"WITH {ctes}, scoped AS (SELECT id, {_employer_key_sql()} AS company_key,"
                    f" {_member_key_sql()} AS member_key FROM mail_monitoring_notifications WHERE {clause})")
        while True:
            if category_view:
                query = f"""{head}
                    SELECT {select_fields}, s.company_key, s.member_key
                    FROM mail_monitoring_notifications n JOIN scoped s ON s.id = n.id
                    ORDER BY {notification_order_sql(order, "n")}
                    LIMIT %s OFFSET %s
                """
                cur.execute(query, head_params + params + [batch_size, offset])
            else:
                query = f"""
                    SELECT {select_fields}
                    FROM mail_monitoring_notifications n
                    WHERE {clause}
                    ORDER BY {notification_order_sql(order, "n")}
                    LIMIT %s OFFSET %s
                """
                cur.execute(query, params + [batch_size, offset])
            batch = _rows(cur)
            if not batch:
                break
            for r in batch:
                r.pop("company_key", None)
                # The mail's own company, as the page names it; its process is
                # in the employment process columns.
                key = r.pop("member_key", None)
                if key and key in names:
                    r["company_name"] = names[key]

            # Look up corresponding mailbox_messages without multiplying notification rows
            gmail_ids = [r["gmail_message_id"] for r in batch if r.get("gmail_message_id")]
            messages_map: dict[str, dict[str, Any]] = {}
            if gmail_ids:
                unique_gmail_ids = list(set(gmail_ids))
                placeholders = ", ".join("%s" for _ in unique_gmail_ids)
                cur.execute(
                    f"""
                    SELECT provider_message_id, id, recipient_email, sent_at, rfc_message_id,
                           COALESCE(NULLIF(body_text, ''), html_body_text, '') AS email_body
                    FROM mailbox_messages
                    WHERE provider_message_id IN ({placeholders})
                    ORDER BY created_at DESC
                    """,
                    unique_gmail_ids,
                )
                for m_row in _rows(cur):
                    pid = m_row.get("provider_message_id")
                    if pid and pid not in messages_map:
                        messages_map[pid] = m_row

            for r in batch:
                m = messages_map.get(r.get("gmail_message_id")) or {}
                r["mailbox_message_id"] = m.get("id")
                r["recipient_email"] = m.get("recipient_email") or ""
                r["message_sent_at"] = m.get("sent_at")
                r["rfc_message_id"] = m.get("rfc_message_id") or ""
                r["email_body"] = m.get("email_body") or ""

            msg_ids = [r["mailbox_message_id"] for r in batch if r.get("mailbox_message_id")]
            attachments_map: dict[str, list[dict[str, Any]]] = {}
            if msg_ids:
                unique_ids = list(set(msg_ids))
                placeholders = ", ".join("%s" for _ in unique_ids)
                cur.execute(
                    f"""
                    SELECT mailbox_message_id, filename, mime_type, size
                    FROM mailbox_attachments
                    WHERE mailbox_message_id IN ({placeholders})
                    ORDER BY created_at
                    """,
                    unique_ids,
                )
                for att in _rows(cur):
                    mid = att["mailbox_message_id"]
                    if mid not in attachments_map:
                        attachments_map[mid] = []
                    attachments_map[mid].append({
                        "filename": att.get("filename") or "unnamed",
                        "mime_type": att.get("mime_type") or "",
                        "size_bytes": att.get("size") or 0,
                    })

            reconciled_batch = reconcile_booking_claims(batch)
            booking_result = str((filters or {}).get("booking_result") or "").strip().lower()
            if booking_result:
                reconciled_batch = _without_released_bookings(reconciled_batch, booking_result)

            for r in reconciled_batch:
                mid = r.get("mailbox_message_id")
                r["attachments"] = attachments_map.get(mid, [])
                records.append(r)

            if len(batch) < batch_size:
                break
            offset += batch_size

    # Each mail's employment process, as the page groups it: the download
    # carries the process, the mail's role in it and the evidence.
    return annotate_employment_processes(records, id_field="notification_id")

def list_notifications(
    *, filters: dict[str, Any] | None = None, limit: int = 50, offset: int = 0,
    group_by_candidate: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    filters = filters or {}
    clause, params, order = notification_filter_sql(filters)
    booking_result = str(filters.get("booking_result") or "").strip().lower()
    page = max(1, min(limit, 100))
    skip = max(0, offset)
    with get_connection() as conn, conn.cursor() as cur:
        if group_by_candidate:
            # The page unit becomes the candidate rather than the row.
            #
            # Grouping the twenty rows of an ordinary page in the browser would
            # have been less code, but a candidate whose alerts straddle a page
            # boundary would then be drawn as two separate groups on two pages,
            # which is the exact thing the grouped view exists to stop. So the
            # page of candidates is chosen first and every matching row those
            # candidates hold is returned - no mail is dropped or collapsed,
            # and `total` counts candidates because that is what is paged.
            cur.execute(
                f"SELECT count(DISTINCT candidate_id) FROM mail_monitoring_notifications WHERE {clause}",
                params,
            )
            total = int(cur.fetchone()[0])
            cur.execute(
                f"""SELECT candidate_id FROM mail_monitoring_notifications WHERE {clause}
                     GROUP BY candidate_id ORDER BY max(COALESCE(email_received_at, created_at)) {order}, candidate_id
                     LIMIT %s OFFSET %s""",
                params + [page, skip],
            )
            candidate_ids = [row[0] for row in cur.fetchall()]
            if not candidate_ids:
                return [], total
            placeholders = ", ".join("%s" for _ in candidate_ids)
            cur.execute(
                f"""SELECT * FROM mail_monitoring_notifications
                     WHERE {clause} AND candidate_id IN ({placeholders})
                     ORDER BY {grouped_notification_order_sql(order)}""",
                params + candidate_ids,
            )
            # `total` counts candidates here, so only rows are dropped from it.
            return _booking_result_page(
                reconcile_booking_claims(_rows(cur)), total, booking_result, total_counts_rows=False,
            )
        cur.execute(f"SELECT count(*) FROM mail_monitoring_notifications WHERE {clause}", params)
        total = int(cur.fetchone()[0])
        cur.execute(f"SELECT * FROM mail_monitoring_notifications WHERE {clause} ORDER BY {notification_order_sql(order)} LIMIT %s OFFSET %s", params + [page, skip])
        rows = _rows(cur)
    return _booking_result_page(reconcile_booking_claims(rows), total, booking_result)


# The company a group is keyed by: case, punctuation and trailing legal
# suffixes ignored, so "VHS Professional Services Pvt. Ltd" and "... Pvt Ltd",
# or "Fractal Analytics Limited" and "Fractal Analytics", are one company.
# Grouping only: the stored name is untouched and still shown.
_LEGAL_SUFFIX = r"(\s+(pvt|private|ltd|limited|llp|inc|incorporated|co|corp|corporation|india))+$"


def _company_key_sql(prefix: str = "") -> str:
    p = f"{prefix}." if prefix else ""
    words = f"btrim(regexp_replace(lower(COALESCE({p}company_name, '')), '[^a-z0-9]+', ' ', 'g'))"
    return f"regexp_replace({words}, '{_LEGAL_SUFFIX}', '')"


# Sender domains that carry mail for many employers: a shared one says nothing
# about two company names being one employer.
_SHARED_SENDER_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com", "yahoo.co.in",
    "myworkday.com", "successfactors.com", "adobesign.com", "docusign.net", "hirepro.in",
    "candidates.workablemail.com", "ashbyhq.com", "kekamail.com", "naukri.com", "messages.naukri.com",
    "linkedin.com", "indeed.com", "greenhouse.io", "lever.co", "icims.com", "smartrecruiters.com",
})


def _same_employer(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two company names one candidate's mail carries, judged one employer.

    Either the shorter name's words begin the longer one's ("Fractal" /
    "Fractal Analytics", "VHS Professional Services" / "... Private Limited
    TCS"), or one first word begins the other ("HCL" / "HCLTech") and both
    names arrived from the employer's own domain (hcltech.com). A shared
    applicant-tracking or mail domain is never evidence on its own.
    """
    wa, wb = a["key"].split(), b["key"].split()
    if not wa or not wb:
        return False
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    if long_[:len(short)] == short and len(short[0]) >= 3:
        return True
    fa, fb = wa[0], wb[0]
    stem = fa if len(fa) <= len(fb) else fb
    if len(stem) < 3 or not (fa.startswith(fb) or fb.startswith(fa)):
        return False
    own = {d for d in (a["domains"] & b["domains"]) if d not in _SHARED_SENDER_DOMAINS and stem in d.replace(".", "")}
    return bool(own)


def employer_aliases(cur) -> tuple[dict[tuple[str, str], tuple[str, str]], dict[str, str]]:
    """Who and which employer each alert belongs to, for grouping.

    Returns (aliases, persons). `persons` maps a candidate id to the person
    it is linked to (`canonical_candidate_id`: one person's selection and
    interview alerts can carry two ids). `aliases` maps (person, company key)
    to (employer key, employer name) for merged variants only: per person,
    company keys judged one employer by `_same_employer` are joined, and the
    employer is the variant that arrived from the employer's own domain, then
    the one with most mail. A name `core.company_directory` knows ("TCS",
    "HCL Technologies") takes the employer's one key and spelling for every
    person, so the company menu, the cards and the filter hold it once: judged
    per person alone, each spelling stood as a company of its own. Stored ids
    and names are never rewritten.
    """
    from core.company_directory import employer_named, key as directory_key
    vis, vis_params = notification_visibility_sql()
    key = _company_key_sql()
    cur.execute(f"SELECT DISTINCT candidate_id FROM mail_monitoring_notifications WHERE {vis}", vis_params)
    persons = {}
    for (candidate_id,) in cur.fetchall():
        try:
            person = canonical_candidate_id(str(candidate_id))
        except Exception:  # identity links unavailable: group by the id itself
            person = candidate_id
        if person and person != candidate_id:
            persons[candidate_id] = person
    cur.execute(
        f"""SELECT candidate_id, {key} AS key, count(*) AS n,
                   array_agg(DISTINCT lower(split_part(COALESCE(sender_email, ''), '@', 2))) AS domains,
                   (array_agg(btrim(company_name) ORDER BY COALESCE(email_received_at, created_at) DESC))[1] AS name
              FROM mail_monitoring_notifications
             WHERE {vis} AND btrim(COALESCE(company_name, '')) <> ''
             GROUP BY 1, 2""",
        vis_params,
    )
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for candidate_id, k, n, domains, name in cur.fetchall():
        slot = merged.setdefault((persons.get(candidate_id, candidate_id), k), {"key": k, "n": 0, "domains": set(), "name": name})
        slot["n"] += int(n)
        slot["domains"] |= set(domains or []) - {""}
    per: dict[str, list[dict[str, Any]]] = {}
    for (person, _k), variant in merged.items():
        per.setdefault(person, []).append(variant)
    aliases: dict[tuple[str, str], tuple[str, str]] = {}
    for candidate_id, variants in per.items():
        known = [employer_named(v["key"]) for v in variants]
        parent = list(range(len(variants)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for i in range(len(variants)):
            for j in range(i + 1, len(variants)):
                if (known[i] and known[i] == known[j]) or _same_employer(variants[i], variants[j]):
                    parent[find(i)] = find(j)
        groups: dict[int, list[dict[str, Any]]] = {}
        employers: dict[int, set[str]] = {}
        for i, variant in enumerate(variants):
            groups.setdefault(find(i), []).append(variant)
            if known[i]:
                employers.setdefault(find(i), set()).add(known[i])
        for root, members in groups.items():
            named = employers.get(root) or set()
            if len(named) == 1:
                (employer,) = named
                for member in members:
                    aliases[(candidate_id, member["key"])] = (directory_key(employer), employer)
                continue
            if len(members) < 2:
                continue
            def own_domain(v):
                stem = v["key"].split()[0]
                return any(stem[:4] in d.replace(".", "") for d in v["domains"] - _SHARED_SENDER_DOMAINS)
            chosen = sorted(members, key=lambda v: (not own_domain(v), -v["n"], len(v["key"])))[0]
            for member in members:
                aliases[(candidate_id, member["key"])] = (chosen["key"], chosen["name"])
    return aliases, persons


def _alias_cte(resolved: tuple[dict[tuple[str, str], tuple[str, str]], dict[str, str]],
               index: "ProcessIndex | None" = None) -> tuple[str, list[Any]]:
    """The person and alias CTEs: who each candidate id is, and each company key's employer and process.

    `alias` maps (person, raw key) -- a company key as stored, or the
    conversation key of a mail with no company -- to its employer key (name
    variants merged, `employer_aliases`) and, when that employer belongs to an
    employment process with other companies (`employment_process_index`), the
    process's key. Keys that are neither have no row.
    """
    aliases, persons = resolved
    rows: dict[tuple[str, str], list[Any]] = {k: [v[0], None] for k, v in aliases.items()}
    if index is not None:
        for person, raw, member in index.alerts.values():
            process = index.process_key(person, member)
            if process != member:
                rows.setdefault((person, raw), [member, None])[1] = process
    items = sorted(rows.items())
    people = sorted(persons.items())
    return (
        "person AS (SELECT * FROM unnest(%s::text[], %s::text[]) AS pm(candidate_id, person_id)),"
        " alias AS (SELECT * FROM unnest(%s::text[], %s::text[], %s::text[], %s::text[])"
        " AS a(person_id, raw_key, employer_key, process_key))",
        [[c for c, _ in people], [pid for _, pid in people],
         [k[0] for k, _ in items], [k[1] for k, _ in items], [v[0] for _, v in items], [v[1] for _, v in items]],
    )


def _person_sql(prefix: str = "") -> str:
    p = f"{prefix}." if prefix else "mail_monitoring_notifications."
    return f"COALESCE((SELECT pm.person_id FROM person pm WHERE pm.candidate_id = {p}candidate_id), {p}candidate_id)"


def _conversation_key_sql(table: str) -> str:
    """The group key of a mail no company is known for: its conversation.

    The subject without its Re: / Fwd: / Reminder: prefixes, else the Gmail
    thread, else the alert itself -- so a reply, a forward or a reminder sits
    with the mail it answers, and nothing else does. Until 6 Dec 2026 every
    such mail of a candidate shared the key '', and one "Company not
    identified" card held fourteen interviews with eleven employers beside a
    joining-date request. A named company's key is words and spaces only, so
    a '~' key never meets one. Grouping only: the stored rows are untouched.
    """
    p = f"{table}."
    subject = (f"btrim(regexp_replace(regexp_replace(lower(COALESCE({p}email_subject, '')),"
               f" '^(\\s*(re|fw|fwd|reminder)\\s*:\\s*)+', ''), '[^a-z0-9]+', ' ', 'g'))")
    return (f"('~' || left(md5(COALESCE(NULLIF({subject}, ''), 'thread ' || NULLIF({p}gmail_thread_id, ''),"
            f" 'alert ' || {p}id::text)), 16))")


def _member_key_sql(prefix: str = "") -> str:
    """An alert's company: its employer key (name variants merged), or its conversation when no company is known."""
    table = prefix or "mail_monitoring_notifications"
    raw = _company_key_sql(table)
    return (f"(CASE WHEN {raw} = '' THEN {_conversation_key_sql(table)}"
            f" ELSE COALESCE((SELECT a.employer_key FROM alias a WHERE a.person_id = {_person_sql(prefix)}"
            f" AND a.raw_key = {raw}), {raw}) END)")


def _employer_key_sql(prefix: str = "") -> str:
    """The key an alert is grouped, filtered and counted by: its employment process.

    The company's own key (`_member_key_sql`) unless the company belongs to an
    employment process with others (7 Dec 2026: a payroll employer, its client
    and the mail around them are one hiring process), then the process's key,
    which is its payroll employer's or employer's company key. Read through
    `_category_head`; the stored rows are untouched.
    """
    table = prefix or "mail_monitoring_notifications"
    raw = _company_key_sql(table)
    person = _person_sql(prefix)
    conversation = _conversation_key_sql(table)
    return (f"(CASE WHEN {raw} = '' THEN COALESCE((SELECT a.process_key FROM alias a WHERE a.person_id = {person}"
            f" AND a.raw_key = {conversation}), {conversation})"
            f" ELSE COALESCE((SELECT COALESCE(a.process_key, a.employer_key) FROM alias a WHERE a.person_id = {person}"
            f" AND a.raw_key = {raw}), {raw}) END)")


# The status a Selection alert shows is the one its own mail states, checked
# against the same proof phrases the pipeline validates transitions with
# (live, 12 Nov 2026: 12 of 13 "Joining Confirmed" were background checks,
# onboarding tasks and welcome mails; an "Offer Declined" was the candidate
# withdrawing). Display only: the stored classification is untouched.
_PROOF = {
    "job_selection_confirmed": ("SELECTED", "FINAL_SELECTION_CONFIRMED"),
    "offer_received": ("OFFER_INDICATION", "OFFER_IN_PROGRESS", "OFFER_APPROVED", "OFFER_LETTER_RECEIVED",
                       "OFFER_RECEIVED", "APPOINTMENT_LETTER_RECEIVED"),
    "offer_accepted": ("OFFER_ACCEPTED",),
    "offer_declined": ("OFFER_DECLINED",),
    "offer_revoked": ("OFFER_REVOKED",),
    "joining_confirmed": ("JOINING_CONFIRMED", "JOINED", "JOINING_DATE_UPDATED"),
    "joining_date_updated": ("JOINING_DATE_UPDATED", "JOINING_CONFIRMED"),
    "onboarding_started": ("POST_SELECTION_ONBOARDING",),
    "background_verification": ("BACKGROUND_VERIFICATION",),
    "document_verification": ("DOCUMENT_VERIFICATION",),
    "compensation_confirmation": ("COMPENSATION_CONFIRMATION",),
    "hr_confirmation": ("HR_CONFIRMATION",),
}
# Wording the pipeline's proof phrases miss, seen in production. Display only.
_EXTRA_PROOF = {
    "offer_received": (
        r"\b(?:extend|extending|extended)\b[^.!?\n]{0,20}\boffer of employment\b",
        r"\boffer (?:letter )?has been released\b",
    ),
    "onboarding_started": (
        r"\b(?:as part of|complete|start)\b[^.!?\n]{0,30}\b(?:the |your )?(?:onboarding|pre-?joining)\b",
        r"\bjoining form\b",
    ),
}
_WITHDRAWN = (
    r"\bno longer interested in pursuing your application\b",
    r"\byou (?:have )?withdrawn? your (?:application|candidature)\b",
)
# When the mail states a different step than its label: the first one stated.
_STEP_ORDER = (
    ("joining_confirmed", "Joining Confirmed"), ("offer_accepted", "Offer Accepted"),
    ("offer_received", "Offer Received"), ("job_selection_confirmed", "Selected"),
    ("background_verification", "Background Verification"), ("document_verification", "Document Verification"),
    ("onboarding_started", "Onboarding"), ("compensation_confirmation", "Compensation Confirmation"),
)


def _states(classification: str, texts: list[str]) -> bool:
    from services.recruitment_semantics import evidence_entails_transition as entails
    if any(entails(status, text) for status in _PROOF.get(classification, ()) for text in texts):
        return True
    return any(re.search(pattern, text, re.I) for pattern in _EXTRA_PROOF.get(classification, ()) for text in texts)


def verified_status(classification: str, stored_status: str, texts: list[str]) -> tuple[str, str]:
    """(status to show, evidence) for an alert, from its own mail text.

    evidence: "stated" (the mail states the label), "different step" (it
    states another step, shown instead), "not a selection" (a rejection or a
    withdrawal), "not stated" (shown as Needs Review), or "classified" for
    alerts outside Selection, whose label is shown as it is.
    """
    if classification not in _PROOF:
        return stored_status, "classified"
    from services.recruitment_semantics import evidence_entails_transition as entails
    texts = [str(t or "") for t in texts if t]
    if any(re.search(pattern, text, re.I) for pattern in _WITHDRAWN for text in texts):
        return "Application Withdrawn", "not a selection"
    if any(entails("CANDIDATE_REJECTED", text) for text in texts):
        return "Not Selected", "not a selection"
    if _states(classification, texts):
        return stored_status or displayable_status(classification), "stated"
    for step, label in _STEP_ORDER:
        if step != classification and _states(step, texts):
            return label, "different step"
    return "Needs Review", "not stated"


def displayable_status(classification: str) -> str:
    return _CLASSIFICATION_STATUS.get(classification) or classification.replace("_", " ").title()


def _mail_texts(cur, ids: list[str]) -> dict[str, list[str]]:
    if not ids:
        return {}
    from services.recruitment_mail_agent import clean_email
    cur.execute(
        """SELECT n.id, n.email_subject, coalesce(nullif(m.body_text, ''), m.html_body_text, '')
             FROM mail_monitoring_notifications n
             LEFT JOIN mailbox_messages m ON m.provider_message_id = n.gmail_message_id AND m.candidate_id = n.candidate_id
            WHERE n.id = ANY(%s)""",
        (ids,),
    )
    return {row[0]: [row[1] or "", clean_email(row[2] or "")] for row in cur.fetchall()}


# ------------------------------------------------------------------ employment processes
#
# One job reaches a candidate as mail from several companies -- a payroll
# employer, its client, a recruitment agency, a background-check vendor -- and
# Mail Alerts counted each as an opportunity of its own (owner, 7 Dec 2026).
# `core.employment_process` groups a person's companies into employment
# processes from mail evidence; this section feeds it every visible alert and
# hands the result to the SQL (the `alias` CTE's process_key) so the cards,
# counters, company filter, history and downloads all group by process.
# Read-only, except the review answers and the ledger below.

_PROCESS_TTL_SECONDS = 60.0
#: How long an index whose alerts and reviews have not changed may still be
#: served while a fresh one is computed in the background. Past the TTL the
#: only inputs that can have moved are the ones the fingerprint does not
#: cover (mail bodies, the resolved-company shadow); a change to the
#: resolution itself clears the cache (`clear_resolved_companies`).
_PROCESS_STALE_SECONDS = 15 * 60.0
_process_cache: dict[str, Any] = {"at": None, "key": None, "value": None}
#: Bumped by `clear_resolved_companies`, so an index computed before a clear
#: is never stored after it.
_process_generation = [0]
_process_refresh_lock = threading.Lock()


def _table_exists(cur, name: str) -> bool:
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (name,))
    return bool(cur.fetchone()[0])


class ProcessIndex:
    """Every visible alert's person and company, and the employment processes of each person.

    `persons` holds people with two or more companies; anyone else's only
    company is its own process. `alerts` maps an alert id to (person, raw key,
    company key): the raw key is the stored company's key, or the
    conversation key of a mail with no company.
    """

    def __init__(self, persons=None, alerts=None, people=None, failed=None):
        self.persons = persons or {}
        self.alerts = alerts or {}
        self.people = people or {}
        self.failed = failed or set()

    def process_key(self, person: str, member: str) -> str:
        grouping = self.persons.get(person)
        return grouping.process_of(member) if grouping else member

    def member(self, person: str, member: str):
        grouping = self.persons.get(person)
        return grouping.members.get(member) if grouping else None

    def describe(self, person: str, key: str, counts: dict[str, int] | None = None) -> dict[str, Any] | None:
        """A process as the screens and downloads show it, or None for a person with one company."""
        grouping = self.persons.get(person)
        process = grouping.processes.get(key) if grouping else None
        if process is None:
            return None
        counts = counts or {}
        target = process.association_of
        return {
            "key": key,
            "merged": process.merged,
            "name": grouping.members[key].name,
            "label": grouping.label(key),
            "joining_date": process.joining_date or None,
            "evidence": list(process.evidence),
            "members": [
                {"key": k, "name": grouping.members[k].name, "role": grouping.members[k].role,
                 "total": int(counts.get(k, 0))}
                for k in process.members
            ],
            "association": {
                "process_key": target,
                "name": grouping.members[target].name if target in grouping.members else "",
                "label": grouping.label(target),
                "evidence": list(process.association_evidence),
            } if target else None,
        }


def _process_fingerprint(cur) -> tuple:
    """What the cached processes were computed from: a new, changed or dismissed alert, or a review, recomputes."""
    cur.execute("SELECT current_schema()")
    schema = cur.fetchone()[0]
    cur.execute("SELECT count(*), max(updated_at), max(created_at), count(dismissed_at) FROM mail_monitoring_notifications")
    alerts = tuple(cur.fetchone())
    reviews: tuple = ()
    if _table_exists(cur, "employment_relationship_decisions"):
        cur.execute("SELECT count(*), max(decided_at) FROM employment_relationship_decisions")
        reviews = tuple(cur.fetchone())
    return (schema, alerts, reviews)


def employment_process_index(cur, resolved=None, *, refresh: bool = False) -> ProcessIndex:
    """Every visible alert's employment process (see `core.employment_process`). Read-only.

    Computed from the alerts as the category pages read them -- companies
    resolved from evidence, name variants merged -- and each alert's own mail
    text, with the answers given in AI Mail Review. Cached for a minute, and
    recomputed as soon as an alert or a review changes.
    """
    import time

    from core.employment_process import Decision, Mail, group_person
    from services.recruitment_mail_agent import clean_email

    generation = _process_generation[0]
    fingerprint = _process_fingerprint(cur)
    now = time.monotonic()
    cached = _process_cache
    if not refresh and cached["value"] is not None and cached["key"] == fingerprint:
        age = now - cached["at"]
        if age < _PROCESS_TTL_SECONDS:
            return cached["value"]
        if age < _PROCESS_STALE_SECONDS:
            # Nothing the fingerprint watches has changed: answer now, and
            # refresh once in the background. Computing it here cost the
            # first page after a quiet minute about a second (AI Mail
            # Review, Mail Alerts; Phase 4, 12 Dec 2026).
            _refresh_process_index_in_background(fingerprint)
            return cached["value"]
    resolved = resolved or employer_aliases(cur)
    shadow, shadow_params = _resolved_company_shadow(cur)
    alias_sql, alias_params = _alias_cte(resolved)
    visible, visible_params = notification_visibility_sql()
    table = "mail_monitoring_notifications"
    raw = _company_key_sql(table)
    cur.execute(
        f"""WITH {shadow}, {alias_sql}
            SELECT id::text, {_person_sql()} AS person_id,
                   CASE WHEN {raw} = '' THEN {_conversation_key_sql(table)} ELSE {raw} END AS raw_key,
                   {_member_key_sql()} AS member_key, btrim(COALESCE(company_name, '')),
                   sender_email, sender_name, email_subject, gmail_thread_id,
                   COALESCE(email_received_at, created_at), classification, candidate_name, candidate_email,
                   COALESCE(interview_date::text, ''), btrim(COALESCE(interview_time, ''))
              FROM mail_monitoring_notifications WHERE {visible}
             ORDER BY COALESCE(email_received_at, created_at), id""",
        shadow_params + alias_params + visible_params,
    )
    rows = cur.fetchall()
    names = {v[0]: v[1] for v in resolved[0].values()}
    alerts: dict[str, tuple[str, str, str]] = {}
    by_person: dict[str, list[tuple]] = {}
    people: dict[str, tuple[str, str]] = {}
    for row in rows:
        alert_id, person, raw_key, member = str(row[0]), str(row[1]), str(row[2]), str(row[3])
        alerts[alert_id] = (person, raw_key, member)
        by_person.setdefault(person, []).append(row)
        name, email = people.get(person, ("", ""))
        people[person] = (row[11] or name, row[12] or email)
    several = {person for person, items in by_person.items() if len({str(r[3]) for r in items}) > 1}
    ids = [str(r[0]) for person in several for r in by_person[person]]
    bodies: dict[str, str] = {}
    if ids and _table_exists(cur, "mailbox_messages"):
        cur.execute(
            """SELECT n.id::text, left(COALESCE(NULLIF(m.body_text, ''), m.html_body_text, ''), 20000)
                 FROM mail_monitoring_notifications n
                 JOIN mailbox_messages m ON m.provider_message_id = n.gmail_message_id AND m.candidate_id = n.candidate_id
                WHERE n.id::text = ANY(%s)""",
            (ids,),
        )
        for alert_id, body in cur.fetchall():
            if body:
                bodies[str(alert_id)] = clean_email(body)
    reviews: dict[str, list] = {}
    if several and _table_exists(cur, "employment_relationship_decisions"):
        cur.execute("""SELECT person_id, member_key, other_key, decision, decided_by, decided_at
                         FROM employment_relationship_decisions ORDER BY decided_at, id""")
        for person, member, other, decision, by, at in cur.fetchall():
            # An answer given under a spelling that is now another key still stands.
            member, other = (resolved[0].get((str(person), str(k)), (k,))[0] for k in (member, other))
            reviews.setdefault(str(person), []).append(
                Decision(member, other, decision, by or "", at.isoformat() if hasattr(at, "isoformat") else str(at or "")))
    persons, failed = {}, set()
    for person in several:
        mails = [
            Mail(id=str(r[0]), key=str(r[3]), name=names.get(str(r[3])) or r[4] or "", sender=r[5] or "",
                 sender_name=r[6] or "", subject=r[7] or "", body=bodies.get(str(r[0]), ""), thread=r[8] or "",
                 at=r[9], classification=r[10] or "", interview_on=r[13] or "", interview_time=r[14] or "")
            for r in by_person[person]
        ]
        # The person's own names: a company stored under one is no company (`group_person`).
        own_names = sorted({" ".join(str(r[11]).split()) for r in by_person[person] if r[11] and str(r[11]).strip()})
        try:
            persons[person] = group_person(mails, reviews.get(person, ()), people=own_names)
        except Exception:  # one person's mail must never blank every screen
            logging.getLogger(__name__).exception("employment process: grouping failed for one person")
            failed.add(person)
    index = ProcessIndex(persons, alerts, people, failed)
    if _process_generation[0] == generation:
        _process_cache.update(at=now, key=fingerprint, value=index)
    return index


def _refresh_process_index_in_background(fingerprint: tuple) -> None:
    """Recompute the employment processes on a thread of its own, at most one at a time.

    It opens its own connection and stores nothing unless that connection
    sees the same fingerprint the stale index was served for: a new alert in
    the meantime means the next read recomputes in the foreground anyway.
    """
    if not _process_refresh_lock.acquire(blocking=False):
        return

    def run() -> None:
        try:
            with get_connection() as conn, conn.cursor() as cur:
                if _process_fingerprint(cur) == fingerprint:
                    employment_process_index(cur, refresh=True)
        except Exception:
            logging.getLogger(__name__).exception("employment process: background refresh failed")
        finally:
            _process_refresh_lock.release()

    threading.Thread(target=run, name="employment-process-refresh", daemon=True).start()


def _apply_member_role(row: dict[str, Any], role: str) -> None:
    """A background-check vendor's mail is a background check, whatever it was labelled (display only)."""
    from core.employment_process import ROLE_BGV
    if role != ROLE_BGV or row.get("classification") in ("background_verification", "document_verification"):
        return
    if row.get("classification") in _PROOF and row.get("status_evidence") != "stated":
        row["verified_status"], row["status_evidence"] = "Background Verification", "different step"


def annotate_employment_processes(rows: list[dict[str, Any]], *, id_field: str = "id") -> list[dict[str, Any]]:
    """Each alert's employment process (`employment_process`), for the all-alerts page and downloads. Read-only."""
    if not any(isinstance(r, dict) and r.get(id_field) for r in rows or []):
        return rows
    try:
        with get_connection() as conn, conn.cursor() as cur:
            index = employment_process_index(cur)
    except Exception:  # noqa: BLE001 - the grouping adds to a list or download; it never withholds one
        logger.exception("employment process: grouping unavailable, rows left ungrouped")
        return rows
    for row in rows:
        if not isinstance(row, dict):
            continue
        found = index.alerts.get(str(row.get(id_field) or ""))
        if not found:
            continue
        person, _raw, member = found
        process = index.process_key(person, member)
        described = index.describe(person, process)
        if described is None:
            continue
        own = index.member(person, member)
        row["employment_process"] = {
            "key": process, "name": described["name"], "label": described["label"], "merged": described["merged"],
            "role": own.role if own else "", "joining_date": described["joining_date"],
            "evidence": described["evidence"], "association": described["association"],
        }
    return rows


def employment_relationships(limit: int = 200) -> dict[str, Any]:
    """AI Mail Review: the unverified associations waiting for a person, and the answers given. Read-only."""
    with get_connection() as conn, conn.cursor() as cur:
        index = employment_process_index(cur)
        decided = []
        if _table_exists(cur, "employment_relationship_decisions"):
            cur.execute("""SELECT id, person_id, member_key, other_key, decision, note, decided_by, decided_at
                             FROM employment_relationship_decisions ORDER BY decided_at DESC, id LIMIT %s""",
                        (max(1, min(int(limit), 500)),))
            decided = _rows(cur)
    pending = []
    for person, grouping in index.persons.items():
        for key, process in grouping.processes.items():
            if not process.association_of:
                continue
            target = grouping.processes.get(process.association_of)
            name, email = index.people.get(person, ("", ""))
            pending.append({
                "person_id": person, "candidate_name": name, "candidate_email": email,
                "company_key": key, "company_name": grouping.members[key].name, "company_label": grouping.label(key),
                "mails": sum(grouping.members[k].count for k in process.members),
                "process_key": process.association_of,
                "process_name": grouping.members[process.association_of].name,
                "process_label": grouping.label(process.association_of),
                "process_mails": sum(grouping.members[k].count for k in target.members) if target else 0,
                "joining_date": target.joining_date or None if target else None,
                "evidence": list(process.association_evidence),
            })
    pending.sort(key=lambda r: (str(r["candidate_name"] or "").lower(), r["person_id"], r["company_key"]))
    for row in decided:
        grouping = index.persons.get(str(row["person_id"]))
        name, _email = index.people.get(str(row["person_id"]), ("", ""))
        row["candidate_name"] = name
        for field in ("member", "other"):
            member = grouping.members.get(row[f"{field}_key"]) if grouping else None
            row[f"{field}_name"] = member.name if member else row[f"{field}_key"]
    return {"pending": pending, "decided": decided}


def decide_employment_relationship(person_id: str, member_key: str, other_key: str, decision: str, *,
                                   actor: str, note: str = "") -> dict[str, Any]:
    """Record a person's answer: `member_key`'s company is part of `other_key`'s process ("merge") or not ("separate").

    Writes the answer and an audit entry; never an alert. The latest answer
    for a pair decides (`core.employment_process`), so a mistaken answer is
    put right by answering again.
    """
    decision = str(decision or "").strip().lower()
    if decision not in ("merge", "separate"):
        raise ValueError("decision must be merge or separate")
    with get_connection() as conn, conn.cursor() as cur:
        if not _table_exists(cur, "employment_relationship_decisions"):
            raise RuntimeError("employment relationship decisions are not available yet")
        index = employment_process_index(cur, refresh=True)
        grouping = index.persons.get(str(person_id))
        if not grouping or member_key not in grouping.members or other_key not in grouping.members or member_key == other_key:
            raise LookupError("these companies are not this candidate's")
        member_process = grouping.processes.get(grouping.process_of(member_key))
        before = {
            "member": {"key": member_key, "name": grouping.members[member_key].name,
                       "process": grouping.process_of(member_key)},
            "other": {"key": other_key, "name": grouping.members[other_key].name,
                      "process": grouping.process_of(other_key)},
            "association_evidence": list(member_process.association_evidence) if member_process else [],
        }
        decision_id = _id()
        note = str(note or "").strip()[:1000]
        cur.execute(
            """INSERT INTO employment_relationship_decisions
                   (id, person_id, member_key, other_key, decision, note, evidence, decided_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)""",
            (decision_id, person_id, member_key, other_key, decision, note or None,
             json.dumps(before["association_evidence"]), actor),
        )
        cur.execute(
            """INSERT INTO recruitment_audit_log(id, actor, role, action, candidate_id, source_id,
                   previous_value, new_value, created_at)
               VALUES (%s, %s, 'admin', 'EMPLOYMENT_RELATIONSHIP_DECIDED', %s, %s, %s::jsonb, %s::jsonb, now())""",
            (_id(), actor, person_id, decision_id, json.dumps(before),
             json.dumps({"decision": decision, "member_key": member_key, "other_key": other_key, "note": note})),
        )
    clear_resolved_companies()
    return {"id": decision_id, "decision": decision, "person_id": person_id,
            "member_key": member_key, "other_key": other_key}


def sync_employment_processes(*, dry_run: bool = False) -> dict[str, Any]:
    """Record every merged process and unverified association in the ledger, auditing each change.

    The grouping itself is read from the alerts on every request, so history
    and new mail are grouped by the same rules; the ledger keeps what each
    company was grouped with and why, and `recruitment_audit_log` keeps every
    change to that (`EMPLOYMENT_PROCESS_MEMBER_RECORDED` / `_CHANGED` /
    `_RELEASED`). The first run records the whole history. `dry_run` reports
    the changes and writes nothing. Never touches an alert.
    """
    with get_connection() as conn, conn.cursor() as cur:
        if not _table_exists(cur, "employment_process_members"):
            return {"skipped": "the ledger table is not there yet"}
        index = employment_process_index(cur, refresh=True)
        want: dict[tuple[str, str], dict[str, Any]] = {}
        for person, grouping in index.persons.items():
            for key, process in grouping.processes.items():
                relation = "member" if process.merged else "unverified" if process.association_of else ""
                if not relation:
                    continue
                for member_key in process.members:
                    member = grouping.members[member_key]
                    want[(person, member_key)] = {
                        "process_key": key if relation == "member" else process.association_of,
                        "member_name": member.name, "role": member.role, "relation": relation,
                        "evidence": list(process.evidence if relation == "member" else process.association_evidence),
                        "alert_count": member.count,
                    }
        cur.execute("""SELECT person_id, member_key, process_key, member_name, role, relation, evidence, alert_count
                         FROM employment_process_members""")
        have = {(r[0], r[1]): {"process_key": r[2], "member_name": r[3], "role": r[4], "relation": r[5],
                               "evidence": r[6] if isinstance(r[6], list) else json.loads(r[6] or "[]"),
                               "alert_count": int(r[7] or 0)} for r in cur.fetchall()}
        report = {"recorded": 0, "changed": 0, "released": 0, "refreshed": 0, "unchanged": 0, "dry_run": dry_run}
        audits = []
        for key, value in want.items():
            old = have.get(key)
            if old is None:
                report["recorded"] += 1
                audits.append(("EMPLOYMENT_PROCESS_MEMBER_RECORDED", key, None, value))
            elif (old["process_key"], old["role"], old["relation"]) != (value["process_key"], value["role"], value["relation"]):
                report["changed"] += 1
                audits.append(("EMPLOYMENT_PROCESS_MEMBER_CHANGED", key, old, value))
            elif old["evidence"] != value["evidence"] or old["alert_count"] != value["alert_count"] \
                    or old["member_name"] != value["member_name"]:
                report["refreshed"] += 1
            else:
                report["unchanged"] += 1
        for key, old in have.items():
            # A person whose grouping failed this time keeps what was recorded.
            if key not in want and key[0] not in index.failed:
                report["released"] += 1
                audits.append(("EMPLOYMENT_PROCESS_MEMBER_RELEASED", key, old, None))
        if dry_run:
            return report
        for key, value in want.items():
            if have.get(key) != value:
                cur.execute(
                    """INSERT INTO employment_process_members
                           (person_id, member_key, process_key, member_name, role, relation, evidence, alert_count)
                       VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                       ON CONFLICT (person_id, member_key) DO UPDATE SET
                           process_key = EXCLUDED.process_key, member_name = EXCLUDED.member_name,
                           role = EXCLUDED.role, relation = EXCLUDED.relation, evidence = EXCLUDED.evidence,
                           alert_count = EXCLUDED.alert_count, updated_at = now()""",
                    (key[0], key[1], value["process_key"], value["member_name"], value["role"], value["relation"],
                     json.dumps(value["evidence"]), value["alert_count"]),
                )
        for action, key, old, value in audits:
            if action.endswith("_RELEASED"):
                cur.execute("DELETE FROM employment_process_members WHERE person_id = %s AND member_key = %s", key)
            cur.execute(
                """INSERT INTO recruitment_audit_log(id, actor, role, action, candidate_id, source_id,
                       previous_value, new_value, created_at)
                   VALUES (%s, 'system', 'system', %s, %s, %s, %s::jsonb, %s::jsonb, now())""",
                (_id(), action, key[0], key[1], json.dumps(old) if old else None, json.dumps(value) if value else None),
            )
    return report


def _category_head(cur) -> tuple[str, list[Any], dict[str, str]]:
    """The CTEs every Selection / Interview Related query reads through.

    The alerts with each one's company resolved from its evidence
    (`_resolved_company_shadow`), and who and which employer each belongs to
    (`employer_aliases`), for `category_filter_sql` and the employer key.
    Returns (ctes without WITH, their params, employer key -> display name).
    """
    shadow, shadow_params = _resolved_company_shadow(cur)
    resolved = employer_aliases(cur)
    index = employment_process_index(cur, resolved)
    alias_sql, alias_params = _alias_cte(resolved, index)
    return f"{shadow}, {alias_sql}", shadow_params + alias_params, {v[0]: v[1] for v in resolved[0].values()}


def category_filter_sql(filters: dict[str, Any] | None = None) -> tuple[str, list[Any], str]:
    """The Selection / Interview Related filters as one WHERE clause.

    `notification_filter_sql` (category, tab, status, search) plus the company
    by its employer key (`company_key`, aliases included). It reads through
    `_category_head`, so search and the company see the company an alert's
    evidence proves. The list, the group cards and their history, the tile
    counts and the download all use this one clause, so the number on screen,
    the rows listed and the rows downloaded are one set: until 6 Dec 2026 the
    counts and the download ignored the company and searched the stored name
    only, so "Hitachi" listed 15 alerts and downloaded 71.
    """
    filters = dict(filters or {})
    company_key = str(filters.pop("company_key", "") or "").strip().lower()
    clause, params, order = notification_filter_sql(filters)
    if company_key:
        # The company's employment process: picking a client lists its payroll
        # employer's mail too, the whole process the company takes part in.
        process = _employer_key_sql()
        clause += (f" AND ({process} = %s OR EXISTS (SELECT 1 FROM alias pa WHERE pa.person_id = {_person_sql()}"
                   f" AND pa.employer_key = %s AND pa.process_key = {process}))")
        params = params + [company_key, company_key]
    return clause, params, order


# The Selection / Interview Related tiles: each one's filter, on top of the
# page's other filters. The screen's tiles (`CATEGORY_TILES`) carry the same.
CATEGORY_TILE_FILTERS: dict[str, dict[str, Any]] = {
    "unread": {"is_read": False},
    "opened": {"is_read": True},
    "retry": {"priority": "retry_pending"},
    "booking": {"priority": BOOKING_FAILED_PRIORITY},
    "all": {},
}


def category_counts(filters: dict[str, Any] | None = None) -> dict[str, int]:
    """How many alerts each Selection / Interview Related tile holds.

    The page's category, search, status and company apply to every tile; a
    tile adds its own read state or priority instead of the one the page has
    picked. Counted with `category_filter_sql`, exactly as the list and the
    download select. Read-only.
    """
    base = {k: v for k, v in dict(filters or {}).items() if k not in ("is_read", "priority")}
    with get_connection() as conn, conn.cursor() as cur:
        head, head_params, _names = _category_head(cur)
        columns, params = [], []
        for tile, extra in CATEGORY_TILE_FILTERS.items():
            clause, clause_params, _ = category_filter_sql({**base, **extra})
            columns.append(f"count(*) FILTER (WHERE {clause}) AS {tile}")
            params.extend(clause_params)
        cur.execute(f"WITH {head} SELECT {', '.join(columns)} FROM mail_monitoring_notifications",
                    head_params + params)
        row = cur.fetchone()
    return {tile: int(row[index] or 0) for index, tile in enumerate(CATEGORY_TILE_FILTERS)}


def list_notification_groups(
    *, filters: dict[str, Any] | None = None, limit: int = 20, offset: int = 0, by_candidate: bool = False,
) -> dict[str, Any]:
    """Mail Alerts by Candidate + Company, for the Selection / Interview pages.

    A group is a candidate's alerts with one employer that match the filters
    (`category_filter_sql`: the page's category, tab, search, status and
    company), and its counts are those alerts, exactly the ones
    `list_group_emails` lists when the card expands with the same filters.
    So the cards' totals add up to the tile's count and to the download
    (6 Dec 2026; before, a filter chose the cards but each still counted its
    whole history). Unfiltered, a card is the candidate's whole history with
    that employer in the page's category: a Selection card never counts or
    holds an Interview mail, nor the other way round. `category_*` repeat the
    counts for older screens. A mail with no company is grouped by its
    conversation (`_conversation_key_sql`). `latest_*` is the newest alert of
    the group: the latest status the pipeline verified for it;
    `latest_subject` names a no-company conversation. Read-only.

    `by_candidate` (Selection Related, 24 Nov): the page unit is the candidate,
    not the group. `limit` / `offset` count candidates -- each by their latest
    group -- and every group of a candidate on the page is returned, newest
    first under them, so one candidate is never split across pages. `total` is
    then the number of candidates. The groups themselves are unchanged.
    """
    filters = dict(filters or {})
    group = str(filters.get("classification_group") or "").strip().lower()
    clause, params, order = category_filter_sql(filters)
    key = _employer_key_sql()
    page = max(1, min(int(limit), 100))
    skip = max(0, int(offset))
    with get_connection() as conn, conn.cursor() as cur:
        alias_sql, alias_params, names = _category_head(cur)
        ctes = (
            f"""WITH {alias_sql}, hist AS (
                  SELECT mail_monitoring_notifications.*, {_person_sql()} AS person_id, {key} AS company_key,
                         {_member_key_sql()} AS member_key
                    FROM mail_monitoring_notifications
                   WHERE {clause}
                ), latest AS (
                  SELECT DISTINCT ON (person_id, company_key) person_id, company_key,
                         classification, candidate_status, id AS latest_id
                    FROM hist
                   ORDER BY person_id, company_key, COALESCE(email_received_at, created_at) DESC, id
                )"""
        )
        grouped = (
            f"""SELECT h.person_id AS candidate_id, h.company_key,
                       (array_agg(h.candidate_name ORDER BY COALESCE(h.email_received_at, h.created_at) DESC)
                          FILTER (WHERE COALESCE(h.candidate_name, '') <> ''))[1] AS candidate_name,
                       (array_agg(h.candidate_email ORDER BY COALESCE(h.email_received_at, h.created_at) DESC)
                          FILTER (WHERE COALESCE(h.candidate_email, '') <> ''))[1] AS candidate_email,
                       (array_agg(btrim(h.company_name) ORDER BY COALESCE(h.email_received_at, h.created_at) DESC)
                          FILTER (WHERE btrim(COALESCE(h.company_name, '')) <> ''))[1] AS company_name,
                       (array_agg(h.email_subject ORDER BY COALESCE(h.email_received_at, h.created_at) DESC, h.id))[1] AS latest_subject,
                       count(*) AS total, count(*) FILTER (WHERE NOT h.is_read) AS unread,
                       max(COALESCE(h.email_received_at, h.created_at)) AS latest_at,
                       l.classification AS latest_classification, l.candidate_status AS latest_status,
                       l.latest_id, array_agg(h.member_key) AS member_keys, count(*) OVER () AS group_total
                  FROM hist h LEFT JOIN latest l USING (person_id, company_key)
                 GROUP BY h.person_id, h.company_key, l.classification, l.candidate_status, l.latest_id"""
        )
        if by_candidate:
            sql = f"""{ctes}, grp AS ({grouped}),
                cand AS (SELECT candidate_id, max(latest_at) AS cand_latest FROM grp GROUP BY candidate_id),
                pg AS (SELECT candidate_id, cand_latest, count(*) OVER () AS cand_total FROM cand
                        ORDER BY cand_latest {order} NULLS LAST, candidate_id LIMIT %s OFFSET %s)
                SELECT g.*, pg.cand_total FROM grp g JOIN pg USING (candidate_id)
                 ORDER BY pg.cand_latest {order} NULLS LAST, g.candidate_id, g.latest_at DESC NULLS LAST, g.company_key"""
        else:
            sql = f"""{ctes}
                {grouped}
                 ORDER BY latest_at {order} NULLS LAST, h.person_id, h.company_key
                 LIMIT %s OFFSET %s"""
        cur.execute(sql, alias_params + params + [page, skip])
        rows = _rows(cur)
        texts = _mail_texts(cur, [r["latest_id"] for r in rows if r.get("latest_id")])
        total = int(rows[0]["cand_total" if by_candidate else "group_total"]) if rows else 0
        if not rows and skip:
            unit = f"{_person_sql()}" if by_candidate else f"{_person_sql()}, {key}"
            cur.execute(
                f"WITH {alias_sql} SELECT count(*) FROM (SELECT 1 FROM mail_monitoring_notifications WHERE {clause} GROUP BY {unit}) g",
                alias_params + params,
            )
            total = int(cur.fetchone()[0])
        # The company options: every company in this category, before the
        # company, status, tab and search filters narrow it. Companies, not
        # processes: picking one lists the process it takes part in.
        base, base_params, _ = notification_filter_sql({"classification_group": group} if group else {})
        cur.execute(
            f"""WITH {alias_sql} SELECT {_member_key_sql()} AS key, (array_agg(btrim(company_name) ORDER BY created_at DESC))[1] AS name, count(*) AS count
                  FROM mail_monitoring_notifications WHERE {base} AND btrim(COALESCE(company_name, '')) <> ''
                 GROUP BY 1 ORDER BY 2""",
            alias_params + base_params,
        )
        companies = _rows(cur)
        index = employment_process_index(cur)
    for company in companies:
        company["name"] = names.get(company["key"], company["name"])
    for row in rows:
        row.pop("group_total", None)
        row.pop("cand_total", None)
        row["read"] = int(row["total"]) - int(row["unread"])
        # One category, so the card's counts and the history it expands to
        # are the same mails; `category_*` keep the names screens read.
        row["category_total"], row["category_unread"], row["category_read"] = row["total"], row["unread"], row["read"]
        row["company_name"] = names.get(row["company_key"], row["company_name"])
        members = row.pop("member_keys", None) or []
        # The group is an employment process: its companies, their roles and
        # counts under the page's filters, its joining date, and why its
        # companies are one process -- or which process it may belong to.
        row["process"] = index.describe(str(row["candidate_id"]), str(row["company_key"]), Counter(members))
        if row["process"] and row["process"]["merged"]:
            row["company_name"] = row["process"]["name"] or row["company_name"]
        latest_id = row.pop("latest_id", None)
        if latest_id:
            row["latest_status"], row["latest_status_evidence"] = verified_status(
                row.get("latest_classification") or "", row.get("latest_status") or "", texts.get(latest_id, []))
            found = index.alerts.get(str(latest_id))
            own = index.member(found[0], found[2]) if found else None
            if own is not None:
                latest = {"classification": row.get("latest_classification"),
                          "verified_status": row["latest_status"], "status_evidence": row["latest_status_evidence"]}
                _apply_member_role(latest, own.role)
                row["latest_status"], row["latest_status_evidence"] = latest["verified_status"], latest["status_evidence"]
    return {"groups": rows, "total": total, "companies": companies}


def _visibility_for(prefix: str) -> str:
    rows_clause, _ = visible_rows_sql(prefix=prefix)
    tracked_clause, _ = tracked_classification_sql(prefix=prefix)
    return f"{rows_clause} AND {tracked_clause}"


def _visibility_params() -> list[Any]:
    _, rows_params = visible_rows_sql(prefix="n")
    _, tracked_params = tracked_classification_sql(prefix="n")
    return list(rows_params) + list(tracked_params)


def notification_email(notification_id: str) -> dict[str, Any] | None:
    """One visible alert's mail, for reading it in Mail Alerts. Read-only.

    The mail is found through the alert's own analysis event when it has one,
    otherwise by its Gmail message id (an unread-interview alert has no
    event). `gmail` carries what an optional "Open in Gmail" link needs.
    """
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"""SELECT n.id, n.gmail_message_id, n.gmail_thread_id, n.candidate_email,
                       m.subject, m.sender_name, m.sender_email, m.recipient_email, m.sent_at,
                       m.body_text, m.html_body_text
                  FROM mail_monitoring_notifications n
                  LEFT JOIN ai_recruitment_events e ON e.id = n.ai_recruitment_event_id
                  LEFT JOIN LATERAL (
                        SELECT * FROM mailbox_messages mm
                         WHERE mm.id = e.mailbox_message_id
                            OR (e.mailbox_message_id IS NULL AND mm.provider_message_id = n.gmail_message_id)
                         ORDER BY (mm.id = e.mailbox_message_id) DESC NULLS LAST, mm.candidate_id = n.candidate_id DESC
                         LIMIT 1) m ON true
                 WHERE n.id = %s AND {_visibility_for("n")}""",
            [notification_id, *_visibility_params()],
        )
        rows = _rows(cur)
    if not rows:
        return None
    row = rows[0]
    has_mail = any(row.get(k) for k in ("subject", "body_text", "html_body_text", "sender_email"))
    return {
        "email": {
            "subject": row.get("subject"), "sender_name": row.get("sender_name"),
            "sender_email": row.get("sender_email"), "recipient_email": row.get("recipient_email"),
            "sent_at": row.get("sent_at"), "body": row.get("body_text") or row.get("html_body_text") or "",
            "body_html": row.get("html_body_text") or "",
        } if has_mail else None,
        "gmail": {
            "message_id": row.get("gmail_message_id"), "thread_id": row.get("gmail_thread_id"),
            "account": row.get("recipient_email") or row.get("candidate_email"),
        },
    }


_RESOLVED_TTL_SECONDS = 60.0
# "at" is None until the first resolution. A number as the "never" marker is
# not safe: time.monotonic() counts from boot, so on a host (or CI runner) up
# for less than the TTL, `now - 0.0 < TTL` held and an empty cache was served.
_resolved_cache: dict[str, Any] = {"at": None, "value": {}}


def clear_resolved_companies() -> None:
    """Forget the cached resolution and processes, so the next read resolves afresh."""
    _resolved_cache.update(at=None, value={})
    _process_generation[0] += 1
    _process_cache.update(at=None, key=None, value=None)


def _booking_companies() -> dict[str, str]:
    """Booking id -> the company the booking records (`interview_company`). Read-only."""
    try:
        from features.candidate_store import _load as load_candidates
        rows = load_candidates().get("candidates") or []
    except Exception:  # candidate store unavailable: no booking evidence
        logging.getLogger(__name__).warning("mail alert company: booking companies unavailable", exc_info=True)
        return {}
    return {str(r.get("id")): " ".join(str(r.get("interview_company") or "").split())
            for r in rows if r.get("id") and str(r.get("interview_company") or "").strip()}


def resolved_alert_companies(cur, *, refresh: bool = False) -> dict[str, tuple[str, str]]:
    """Alert id -> (company, source) for visible alerts stored without a company.

    Decided from evidence the alert already has (see core.mail_alert_company):
    its booking, its Gmail thread, the employer's own sender domain, or a
    company its subject or body states and the data corroborates. Alerts with
    no such evidence are absent. Nothing is written; cached for a minute.

    An alert whose stored company is only the candidate's own name
    (`names_the_person`: an AI reading stored "Asha Sample" as the
    company of his own interview mail, 7 Dec 2026) is read as stored without
    one: resolved from its evidence, or ("", "candidate name") -- no company --
    so it never stands as a company card named after the candidate. Nor is
    such a name evidence for any other alert. The stored row keeps its name.

    An alert whose stored company is only the opening of its own job title
    (`names_the_role`: "Microsoft" read off "Microsoft Power Apps Tester", two
    reminders of a Cloudangles interview, 7 Dec 2026) is asked of its evidence
    too, and takes the company that evidence proves -- its booking records
    Cloudangles -- only when that is another company. Evidence proving nothing
    else leaves the stored name standing. A booking's company that is itself
    only the opening of the job title proves nothing.
    """
    import time

    from core.mail_alert_company import Evidence, company_key, names_the_person, names_the_role, resolve
    from services.recruitment_mail_agent import clean_email

    now = time.monotonic()
    cached_at = _resolved_cache["at"]
    if not refresh and cached_at is not None and now - cached_at < _RESOLVED_TTL_SECONDS:
        return _resolved_cache["value"]
    bookings = _booking_companies()
    # Only companies the alerts themselves named are evidence: one this
    # resolver stored (company_source set) never proves another.
    stored_only = " AND company_source IS NULL" if "company_source" in _notification_columns(cur) else ""
    cur.execute("SELECT sender_email, company_name, candidate_name FROM mail_monitoring_notifications"
                f" WHERE btrim(COALESCE(company_name, '')) <> ''{stored_only}")
    evidence = Evidence([(sender, company) for sender, company, person in cur.fetchall()
                         if not names_the_person(company, person or "")], bookings.values())
    cur.execute(
        f"""SELECT n.id, n.candidate_name, n.sender_email, n.sender_name, n.email_subject, n.booking_id,
                   ARRAY(SELECT btrim(s.company_name) FROM mail_monitoring_notifications s
                          WHERE s.gmail_thread_id = n.gmail_thread_id AND s.id <> n.id
                            AND COALESCE(n.gmail_thread_id, '') <> '' AND btrim(COALESCE(s.company_name, '')) <> ''),
                   COALESCE(NULLIF(m.body_text, ''), m.html_body_text, ''), btrim(COALESCE(n.company_name, '')),
                   COALESCE(n.job_role, '')
              FROM mail_monitoring_notifications n
              LEFT JOIN mailbox_messages m ON m.provider_message_id = n.gmail_message_id AND m.candidate_id = n.candidate_id
             WHERE {_visibility_for("n")} AND (btrim(COALESCE(n.company_name, '')) = ''
                   OR {_may_name_the_person_sql("n")} OR {_may_name_the_role_sql("n")})""",
        list(_visibility_params()),
    )
    value: dict[str, tuple[str, str]] = {}
    for alert_id, name, sender, sender_name, subject, booking_id, thread, body, stored, role in cur.fetchall():
        # The SQL only narrows; the rules themselves are `names_the_person` and `names_the_role`.
        person = bool(stored) and names_the_person(stored, name or "")
        if stored and not person and not names_the_role(stored, role or ""):
            continue
        booking = bookings.get(str(booking_id or ""), "")
        company, source = resolve(
            {"candidate_name": name, "sender_email": sender, "sender_name": sender_name, "email_subject": subject},
            evidence,
            booking_company="" if names_the_role(booking, role or "") else booking, thread_companies=thread or [],
            body=clean_email(body or ""),
        )
        if stored and not person and (not company or company_key(company) == company_key(stored)):
            continue  # the job title's opening, but nothing proves another company: it stands
        if company:
            value[str(alert_id)] = (company, source)
        elif person:
            value[str(alert_id)] = ("", "candidate name")
    _resolved_cache.update(at=now, value=value)
    return value


def _words_sql(prefix: str, column: str) -> str:
    return f"btrim(regexp_replace(lower(COALESCE({prefix}.{column}, '')), '[^a-z0-9]+', ' ', 'g'))"


def _may_name_the_person_sql(prefix: str) -> str:
    """Stored companies that may be the candidate's own name: the first word of
    the company is a word of the name, or the name is in the company. A wider
    net than `names_the_person`, which decides; it keeps the rows read small."""
    company, person = _words_sql(prefix, "company_name"), _words_sql(prefix, "candidate_name")
    return (f"({person} <> '' AND {company} <> '' AND"
            f" (position(' ' || split_part({company}, ' ', 1) || ' ' in ' ' || {person} || ' ') > 0"
            f" OR position(' ' || {person} || ' ' in ' ' || {company} || ' ') > 0))")


def _may_name_the_role_sql(prefix: str) -> str:
    """Stored companies that may be only the opening of the alert's job title:
    the job title begins with the company's first word. `names_the_role` decides."""
    company, role = _words_sql(prefix, "company_name"), _words_sql(prefix, "job_role")
    return f"({company} <> '' AND position(split_part({company}, ' ', 1) || ' ' in {role}) = 1)"


# Per schema: one process may read schemas of different shapes (a migration
# adds a column; tests build their own), and one schema's list must never
# describe another's.
_notification_columns_cache: dict[str, list[str]] = {}


def _notification_columns(cur) -> list[str]:
    cur.execute("SELECT current_schema()")
    schema = str(cur.fetchone()[0])
    if schema not in _notification_columns_cache:
        cur.execute(
            """SELECT column_name FROM information_schema.columns
                WHERE table_name = 'mail_monitoring_notifications' AND table_schema = current_schema()
                ORDER BY ordinal_position"""
        )
        _notification_columns_cache[schema] = [row[0] for row in cur.fetchall()]
    return _notification_columns_cache[schema]


def _resolved_company_shadow(cur) -> tuple[str, list[Any]]:
    """CTEs that read `mail_monitoring_notifications` with each alert's company resolved.

    A CTE of the table's own name whose company_name is the stored one or,
    when empty -- or only the candidate's own name, or only the opening of the
    job title with another company proven -- the one its evidence proves, else
    none (`resolved_alert_companies`), so
    every filter and grouping after it sees one company per alert. Selection
    Related groups read through it too (16 Nov 2026): before, a VHS offer
    whose company sat only on its thread sibling, its RE: reply and a BGV mail
    from vhspro.net made a separate "Company not identified" card beside the
    VHS card. Read-only: the stored rows keep what they hold.
    """
    resolved_items = sorted(resolved_alert_companies(cur).items())
    columns = _notification_columns(cur)
    cur.execute("SELECT quote_ident(current_schema())")
    table = f"{cur.fetchone()[0]}.mail_monitoring_notifications"
    select = ", ".join(
        "COALESCE(r.company, NULLIF(btrim(t.company_name), '')) AS company_name" if column == "company_name"
        else f"t.{column}" for column in columns if column != "company_source"
    )
    # A company the backfill stored keeps the source it recorded.
    stored_source = "t.company_source" if "company_source" in columns else "NULL::text"
    shadow = (
        "resolved AS (SELECT * FROM unnest(%s::text[], %s::text[], %s::text[]) AS r(id, company, source)),"
        f" mail_monitoring_notifications AS (SELECT {select}, COALESCE({stored_source}, r.source) AS company_source"
        f" FROM {table} t LEFT JOIN resolved r ON r.id = t.id::text)"
    )
    return shadow, [[k for k, _ in resolved_items], [v[0] for _, v in resolved_items], [v[1] for _, v in resolved_items]]


def list_category_emails(*, filters: dict[str, Any] | None = None, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    """One row per alert, ordered by mail time, for the Interview Related page's email cards.

    The same filters as `list_notification_groups` (category, tab, search,
    status, and the company by its employer key, aliases included), so the
    company options and counters agree with the grouped page. Each row carries
    its evidence-checked status (`verified_status`, `status_evidence`) and the
    employer's display name. An alert stored without a company shows the one
    its evidence proves (`resolved_alert_companies`), with `company_source`
    saying where it came from; search, the company filter and the company
    options use that name too. Read-only: the stored rows keep what they hold.
    """
    filters = dict(filters or {})
    group = str(filters.get("classification_group") or "").strip().lower()
    page = max(1, min(int(limit), 100))
    skip = max(0, int(offset))
    with get_connection() as conn, conn.cursor() as cur:
        ctes, head_params, names = _category_head(cur)
        clause, params, order = category_filter_sql(filters)
        key = _employer_key_sql()
        head = f"WITH {ctes}"
        cur.execute(f"{head} SELECT count(*) FROM mail_monitoring_notifications WHERE {clause}", head_params + params)
        total = int(cur.fetchone()[0])
        cur.execute(
            f"""{head} SELECT mail_monitoring_notifications.*, {key} AS company_key, {_member_key_sql()} AS member_key
                  FROM mail_monitoring_notifications WHERE {clause}
                 ORDER BY COALESCE(email_received_at, created_at) {order}, id
                 LIMIT %s OFFSET %s""",
            head_params + params + [page, skip],
        )
        rows = reconcile_booking_claims(_rows(cur))
        texts = _mail_texts(cur, [r["id"] for r in rows if r.get("classification") in _PROOF])
        # The company options: every company in this category, resolved
        # names included, before the company, status, tab and search filters.
        base, base_params, _ = notification_filter_sql({"classification_group": group} if group else {})
        cur.execute(
            f"""{head} SELECT {_member_key_sql()} AS key, (array_agg(btrim(company_name) ORDER BY created_at DESC))[1] AS name, count(*) AS count
                  FROM mail_monitoring_notifications WHERE {base} AND btrim(COALESCE(company_name, '')) <> ''
                 GROUP BY 1 ORDER BY 2""",
            head_params + base_params,
        )
        companies = _rows(cur)
        index = employment_process_index(cur)
    for company in companies:
        company["name"] = names.get(company["key"], company["name"])
    for row in rows:
        row["verified_status"], row["status_evidence"] = verified_status(
            row.get("classification") or "", row.get("candidate_status") or "", texts.get(row["id"], []))
        member_key = str(row.pop("member_key", "") or "")
        if member_key:
            row["company_name"] = names.get(member_key, row.get("company_name"))
        # The mail's employment process: one email card per mail, each saying
        # which hiring process it belongs to and in what role.
        found = index.alerts.get(str(row["id"]))
        if found:
            process = index.describe(found[0], index.process_key(found[0], found[2]))
            own = index.member(found[0], found[2])
            if process and own is not None:
                row["process"] = {**process, "role": own.role}
                _apply_member_role(row, own.role)
    return {"emails": rows, "total": total, "companies": companies}


def list_group_emails(
    candidate_id: str, company_key: str, *, classification_group: str | None = None,
    filters: dict[str, Any] | None = None, limit: int = 200,
) -> list[dict[str, Any]]:
    """The visible alerts of one person with one employer, newest first.

    `candidate_id` is the group's person (see `employer_aliases`) and
    `company_key` its employer key, as `list_notification_groups` returns them.
    `classification_group` is the page's category: Selection Related lists
    Selection mail only and Interview Related Interview mail only. `filters`
    are the page's others (tab, search, status), so the history is exactly
    the mails the card counts under them. Without a category, every tracked
    alert.
    """
    filters = {k: v for k, v in dict(filters or {}).items() if k != "company_key"}
    if classification_group is not None:
        filters["classification_group"] = classification_group
    clause, params, _order = category_filter_sql(filters)
    with get_connection() as conn, conn.cursor() as cur:
        alias_sql, alias_params, _names = _category_head(cur)
        cur.execute(
            f"""WITH {alias_sql} SELECT mail_monitoring_notifications.*, {_member_key_sql()} AS member_key
                  FROM mail_monitoring_notifications
                 WHERE {clause} AND {_person_sql()} = %s AND {_employer_key_sql()} = %s
                 ORDER BY COALESCE(email_received_at, created_at) DESC, id
                 LIMIT %s""",
            alias_params + params + [candidate_id, str(company_key or "").strip().lower(),
                                     max(1, min(int(limit), 500))],
        )
        rows = reconcile_booking_claims(_rows(cur))
        texts = _mail_texts(cur, [r["id"] for r in rows if r.get("classification") in _PROOF])
        index = employment_process_index(cur)
    for row in rows:
        row["verified_status"], row["status_evidence"] = verified_status(
            row.get("classification") or "", row.get("candidate_status") or "", texts.get(row["id"], []))
        # Which company of the process the mail is from, and in what role.
        member = index.member(str(candidate_id), str(row.get("member_key") or ""))
        if member is not None:
            row["process_role"], row["member_name"] = member.role, member.name
            _apply_member_role(row, member.role)
    return rows


def booking_result_sql(booking_result: str, prefix: str = "") -> tuple[str, list[Any]]:
    """The Booking result filter on Mail Alerts, as a WHERE clause.

    "booked" is what the roster holds: a booked status together with the
    booking it names, and an invite whose interview was already booked.
    "blocked" is every alert whose latest booking attempt created no slot
    and says why -- the same test the Reason line on the screen uses --
    less those duplicates, which are booked. Alerts that are not a booking
    outcome at all, such as shortlists, selections and cancellations, are
    in neither. Anything else asked for filters nothing, the way an
    unknown alert type does, rather than emptying the screen.
    """
    p = f"{prefix}." if prefix else ""
    if booking_result == "booked":
        placeholders = ", ".join("%s" for _ in BOOKED_BOOKING_STATUSES)
        return (
            f"(({p}booking_status IN ({placeholders}) AND COALESCE({p}booking_id,'') <> '')"
            f" OR {p}booking_status = %s)",
            [*BOOKED_BOOKING_STATUSES, DUPLICATE_IGNORED_STATUS],
        )
    if booking_result == "blocked":
        return (
            f"((COALESCE({p}booking_block_reason_code,'') <> '' OR COALESCE({p}booking_block_reason,'') <> '')"
            f" AND COALESCE({p}booking_status,'') <> %s)",
            [DUPLICATE_IGNORED_STATUS],
        )
    return "", []


def _booking_result_page(rows, total, booking_result, *, total_counts_rows=True):
    """One page of the list, with the total it is shown under."""
    kept = _without_released_bookings(rows, booking_result)
    for row in kept:
        if isinstance(row, dict):
            # What failed for this alert -- the AI reading or the booking --
            # so the screen never has to guess it from a status string.
            row['failure_kind'] = failure_kind_of(row)
    if total_counts_rows:
        total = max(0, total - (len(rows) - len(kept)))
    return kept, total


def _without_released_bookings(rows, booking_result):
    """A booking the roster no longer has is not a successful booking.

    `reconcile_booking_claims` releases such a claim as the row is read,
    after the query has already chosen it; under Successfully booked the
    released row is dropped rather than listed as "Booking Removed".
    """
    if booking_result != "booked":
        return rows
    return [row for row in rows if not (isinstance(row, dict) and row.get("booking_claim_released"))]


def list_notification_candidates() -> list[dict[str, Any]]:
    """Candidates that actually have visible alerts, for the Mail Alerts filter.

    Deliberately sourced from the notifications themselves rather than the
    candidate store: the filter matches on `candidate_id`, so the options have
    to be ids this table really holds, and an operator filtering alerts has no
    use for candidates that have never raised one.

    Mirrors the visibility rules of `list_notifications` — dismissed rows and
    historical skips excluded, tracked classifications only — so every option
    offered returns at least one row when selected.
    """
    placeholders = ", ".join("%s" for _ in TRACKED_NOTIFICATION_CLASSIFICATIONS)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"""SELECT candidate_id,
                       max(candidate_name) AS candidate_name,
                       count(*) AS alert_count
                  FROM mail_monitoring_notifications
                 WHERE dismissed_at IS NULL
                   AND COALESCE(booking_status,'') <> 'Historical Skipped'
                   AND classification IN ({placeholders})
                   AND COALESCE(candidate_id,'') <> ''
              GROUP BY candidate_id
              ORDER BY lower(coalesce(max(candidate_name), candidate_id))""",
            list(TRACKED_NOTIFICATION_CLASSIFICATIONS),
        )
        return _rows(cur)


# A mail may claim a booking only for as long as that booking exists.
#
# These statuses assert a slot is on the roster. They were written once, when
# the slot really was there and had been re-read to prove it, and then never
# revisited -- so removing the slot afterwards left the alert asserting a
# booking that Confirmed Slots and Daily Ops no longer had. Cancelling from the
# candidates screen is the quietest way in: it clears the row and writes no
# audit and no notification at all.
BOOKED_BOOKING_STATUSES = ("Auto Booked", "Approved & Booked", "Rescheduled")

# Written by interview_auto_booking when an invite's interview is already on
# the roster. Nothing was blocked -- the interview is booked -- so the
# Booking result filter files it with the bookings, where its green
# "Already Booked" badge already puts it.
DUPLICATE_IGNORED_STATUS = "Duplicate Ignored"

# Not "Cancelled": nobody cancelled these. The booking they named is simply not
# there any more -- the slot was taken off the roster after the mail booked it,
# or its row was reused for another interview -- and a human has to decide
# what that means.
#
# Until 5 Oct 2026 this was stored as "AI_RETRY_PENDING". Nothing ever retried
# such a mail, so Mail Alerts showed bookings people had removed as mail stuck
# in the AI queue, counted under "AI retry pending" for weeks. Rows stored
# with the old value are presented with this one; see reconcile_booking_claims.
RELEASED_BOOKING_STATUS = "Booking Removed"
LEGACY_RELEASED_BOOKING_STATUS = "AI_RETRY_PENDING"


#: Daily Ops cancelled the interview and kept its schedule. Not the same as a
#: slot that vanished, which is what RELEASED_BOOKING_STATUS describes.
CANCELLED_BOOKING_STATUS = "Cancelled"
#: The sitting gave up its hour: replaced by another booking, or released while
#: the new invitation is awaited.
RESCHEDULED_BOOKING_STATUS = "Rescheduled"


def _reads_as_rescheduled(booked) -> bool:
    from features import candidate_store

    return bool(
        str(booked.get("superseded_by_booking_id") or "").strip()
        or candidate_store.row_interview_attendance_status(booked)
        in {"rescheduled", candidate_store.RELEASED_FOR_RESCHEDULE_STATUS}
    )


def _project_booking_title(row, title):
    """Say what happened to the booking without losing what the alert said.

    The released projection says "Booking Removed", which is right for a
    booking that is simply gone and wrong for these: the interview has an
    outcome, and the roster still holds it.
    """
    if row.get('candidate_status') in {
        'Interview Automatically Booked', 'Interview Manually Approved & Booked',
        'Interview Rescheduled',
    }:
        row.setdefault('historical_candidate_status', row['candidate_status'])
        row['candidate_status'] = title


def _project_released_booking_title(row):
    """Keep the historical title available without presenting it as live truth."""
    if row.get('candidate_status') in {
        'Interview Automatically Booked', 'Interview Manually Approved & Booked',
        'Interview Rescheduled',
    }:
        row.setdefault('historical_candidate_status', row['candidate_status'])
        row['candidate_status'] = 'Booking Removed'


#: The alert popup showed "Detection reason" verbatim from the detection
#: layer: protocol names, and for mail the reader gave up on, a bare error
#: code. What each one means to the person reading it. The stored text is
#: evidence and is never rewritten; it travels on as `ai_reason_technical`.
_PLAIN_DETECTION_REASONS = {
    "Authenticated RFC 5545 calendar invitation with matching organizer and candidate attendee.":
        "A calendar invitation from the employer that lists the candidate as an attendee; "
        "the date and time were read from its calendar file.",
    "Authenticated inbound calendar-style cancellation with an explicit cancelled subject.":
        "A cancellation from the employer; its subject says the interview was cancelled.",
    "Authenticated inbound interview invitation with explicit date, time and meeting link.":
        "An interview invitation from the employer that names the date, time and meeting link.",
    "AI_COULD_NOT_READ_THIS_MAIL":
        "The automatic reader could not classify this mail, so it is listed here for a person to read.",
    "RECRUITMENT_RELEVANCE_UNRESOLVED":
        "The automatic reader could not tell whether this mail is part of the candidate's job search.",
    "EVIDENCE_DOES_NOT_ENTAIL_TRANSITION":
        "The automatic reader could not find wording in the mail that clearly supports the change it suggested.",
    "AI_ATTEMPTS_EXHAUSTED":
        "The automatic reader tried several times and could not finish this mail.",
}
#: Any other bare identifier: a person should still never read one as a reason.
_BARE_CODE = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$")
_GENERIC_CODE_REASON = "The automatic reader stopped before it reached a decision on this mail."
_TRUSTED_INVITE_PREFIX = "Trusted calendar invite: "


def _project_plain_reason(row):
    """Say why an alert exists in words, keeping the detector's own text."""
    reason = str(row.get('ai_reason') or '').strip()
    plain = _PLAIN_DETECTION_REASONS.get(reason)
    if plain is None and _BARE_CODE.match(reason):
        plain = _GENERIC_CODE_REASON
    if plain:
        row.setdefault('ai_reason_technical', reason)
        row['ai_reason'] = plain
    summary = str(row.get('ai_summary') or '')
    if summary.startswith(_TRUSTED_INVITE_PREFIX):
        row['ai_summary'] = 'Calendar invitation: ' + summary[len(_TRUSTED_INVITE_PREFIX):]


def reconcile_booking_claims(rows):
    """Never report a booking the roster does not have.

    The stored column is corrected wherever a slot is removed, but that only
    covers the removals that go through the store. This is the guarantee: a row
    claiming a booking is checked against the roster as it stands right now, so
    Mail Alerts cannot disagree with Confirmed Slots and Daily Ops whatever put
    them out of step.
    """
    from services import booking_block_reasons

    for row in rows or []:
        if not isinstance(row, dict):
            continue
        # A claim released before the status had its own name was stored as
        # an AI retry. A real retry never names a booking -- no slot was made
        # -- so a stored retry that does is a removed booking. Judged on the
        # stored value, before the review projection below can produce one.
        if (row.get('booking_status') == LEGACY_RELEASED_BOOKING_STATUS
                and str(row.get('booking_id') or '').strip()):
            row['booking_status'] = RELEASED_BOOKING_STATUS
        # Compatibility projection only; retain historical source/audit rows.
        if row.get('priority') == 'review_required':
            row['priority'] = 'retry_pending'
        if row.get('classification') == 'needs_review':
            row['classification'] = 'ai_retry_pending'
        if row.get('candidate_status') == 'Needs Review':
            row['candidate_status'] = 'AI Retry Pending'
        if row.get('booking_status') in {'Needs Review', 'MANUAL_REVIEW_REQUIRED'}:
            row['booking_status'] = 'AI_RETRY_PENDING'
        # Some removals already persisted the released status. Those rows no
        # longer enter `claims`, but their old title still painted a green
        # "Automatically Booked" in the list, detail dialog and alert bell.
        if row.get('booking_status') == RELEASED_BOOKING_STATUS:
            _project_released_booking_title(row)
        # What a person reads about a blocked booking: a title, a reason and
        # what to do, rebuilt from the stored codes on every read so that a
        # rewording reaches alerts written before it. The codes themselves
        # stay on the row for the Technical details.
        # Only on blocked rows: a row with nothing to correct comes back as
        # it went in.
        explanation = booking_block_reasons.explain_notification(row)
        if explanation:
            row['booking_block'] = explanation
        # The same rule for the popup's Summary and Detection reason: rebuilt
        # on read, so alerts written before a rewording read the new way too.
        _project_plain_reason(row)
    claims = [
        row for row in (rows or [])
        if isinstance(row, dict)
        and str(row.get("booking_status") or "") in BOOKED_BOOKING_STATUSES
        and str(row.get("booking_id") or "").strip()
    ]
    if not claims:
        return rows
    try:
        from features import candidate_store

        for row in claims:
            booked = candidate_store.get_candidate(str(row["booking_id"]).strip())
            # Cancelled counts as gone: the row keeps its schedule, but a mail
            # may not go on reporting "Automatically Booked" for an interview
            # Daily Ops shows as cancelled.
            if booked and candidate_store.slot_still_stands(booked):
                continue
            if booked and candidate_store.candidate_has_confirmed_slot(booked):
                # The booking is still there with its schedule, so it was not
                # released: either the interview was cancelled, or this sitting
                # gave up its hour and another booking has it.
                if _reads_as_rescheduled(booked):
                    row["booking_status"] = RESCHEDULED_BOOKING_STATUS
                    row["booking_claim_rescheduled"] = True
                    row["superseded_by_booking_id"] = (
                        booked.get("superseded_by_booking_id") or ""
                    )
                    _project_booking_title(row, "Interview Rescheduled")
                    continue
                row["booking_status"] = CANCELLED_BOOKING_STATUS
                row["booking_claim_cancelled"] = True
                _project_booking_title(row, "Interview Cancelled")
                continue
            row["booking_status"] = RELEASED_BOOKING_STATUS
            row["booking_claim_released"] = True
            _project_released_booking_title(row)
    except Exception:
        # A reconciliation that cannot run must not blank the screen. The
        # stored column is still the one written under the persistence checks.
        logger.exception("Could not reconcile booking claims against the roster")
    return rows


def release_booking_claims(candidate_id: str, *, reason: str = "slot_removed") -> int:
    """Stop any mail claiming a booking on this candidate, and say how many.

    Called wherever a slot leaves the roster, which is the one choke point every
    removal goes through. Rows already recording a cancellation or a block are
    left alone -- they are not claiming a booking.
    """
    target = str(candidate_id or "").strip()
    if not target:
        return 0
    placeholders = ", ".join("%s" for _ in BOOKED_BOOKING_STATUSES)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"""UPDATE mail_monitoring_notifications
                   SET booking_status=%s, updated_at=now()
                 WHERE booking_id=%s
                   AND booking_status IN ({placeholders})
             RETURNING id""",
            (RELEASED_BOOKING_STATUS, target, *BOOKED_BOOKING_STATUSES),
        )
        released = cur.fetchall()
    if released:
        logger.warning(
            "released %d booking claim(s) for candidate=%s reason=%s",
            len(released), target, reason,
        )
    return len(released)


#: Where a message stops for good: the reader has given up on it.
#:
#: `claim_ai_messages` parks a message here once its attempts are spent, and
#: the deterministic verdicts (the evidence guard, unresolved relevance) are
#: parked after two. Nothing moves it afterwards.
TERMINAL_AI_STATUSES = ("AI_PROCESSING_FAILED",)


def unread_interview_candidates(*, since, limit: int = 200) -> list[dict[str, Any]]:
    """Mail the reader gave up on that nothing has told anybody about.

    The message, its analysis and its attachments, for the caller to judge
    (`services.unread_interview_mail`). Bounded by `since` against the park,
    not the send date: a mail that arrives today and is parked today is the
    case this exists for, and an old backlog is a separate decision.
    """
    placeholders = ", ".join("%s" for _ in TERMINAL_AI_STATUSES)
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(f"""SELECT m.id, m.provider_message_id, m.provider_thread_id, m.mailbox_id,
                  m.candidate_id, m.sender_name, m.sender_email, m.recipient_email, m.subject,
                  m.sent_at, m.body_text, m.html_body_text, m.ai_last_error_code, m.ai_retry_count,
                  m.updated_at, a.id AS analysis_id, a.reason AS analysis_reason
              FROM mailbox_messages m
              LEFT JOIN mail_ai_analyses a ON a.mailbox_message_id = m.id
              WHERE m.processing_status IN ({placeholders})
                AND m.updated_at >= %s
                AND COALESCE(m.message_direction, '') <> 'OUTBOUND'
                AND NOT EXISTS (SELECT 1 FROM mail_monitoring_notifications n
                                WHERE n.gmail_message_id = m.provider_message_id)
              ORDER BY m.sent_at DESC
              LIMIT %s""", (*TERMINAL_AI_STATUSES, since, max(1, min(int(limit), 500))))
        return _rows(cur)


def _candidate_ids(candidate_id: str) -> list[str]:
    """The candidate id and the person it is linked to: one person's alerts can carry either."""
    ids = [str(candidate_id or "")]
    try:
        person = canonical_candidate_id(ids[0])
    except Exception:  # identity links unavailable: the id alone
        person = ids[0]
    return sorted({i for i in (*ids, person) if i})


def _same_mail_alert(cur, *, candidate_id: str, provider_id: str, sender_email: Any, subject: Any,
                     sent_at: Any, classifications: Any, other_message_only: bool = False) -> dict[str, Any] | None:
    """An alert already filed for this mail, in the same category. Read-only.

    Two ways one mail is "already filed" (16 Nov 2026):

    - the same Gmail message under another classification of the category
      (`UNIQUE(gmail_message_id, classification)` let a mail filed as HR
      Confirmation in September come back as Joining Confirmed in November:
      two alerts, one mail); skipped with `other_message_only`;
    - an identical copy: the same candidate, sender, subject and sent time to
      the second under another Gmail id. Senders deliver some mails twice
      (each digiverifier BGV reminder came as two SES messages with identical
      content), Gmail gives each copy its own id, and the mail-level duplicate
      check only sees copies that already have an AI event -- so every copy of
      a mail the reader could not read became its own alert.

    Dismissed alerts count: a copy of a mail someone removed stays removed.
    """
    if not provider_id:
        return None
    clauses = []
    params: list[Any] = [sorted(classifications)]
    if not other_message_only:
        clauses.append("gmail_message_id = %s")
        params.append(provider_id)
    if sent_at is not None and str(subject or "").strip():
        clauses.append(
            "(candidate_id = ANY(%s) AND gmail_message_id <> %s AND email_received_at = %s"
            " AND lower(COALESCE(sender_email, '')) = lower(COALESCE(%s, ''))"
            " AND COALESCE(email_subject, '') = COALESCE(%s, ''))"
        )
        params += [_candidate_ids(candidate_id), provider_id, sent_at, sender_email, subject]
    if not clauses:
        return None
    cur.execute(
        f"""SELECT * FROM mail_monitoring_notifications
             WHERE classification = ANY(%s) AND ({' OR '.join(clauses)})
             ORDER BY dismissed_at IS NULL DESC, created_at, id LIMIT 1""",
        params,
    )
    rows = _rows(cur)
    return rows[0] if rows else None


def record_walkin_alert(
    message: dict[str, Any], *, reason_code: str = "GENERIC_WALK_IN_DRIVE",
) -> dict[str, Any] | None:
    """File a generic walk-in recruitment drive alert in All Alerts without surfacing under Unread Invitations."""
    provider_id = str(message.get("provider_message_id") or "").strip()
    if not provider_id:
        return None
    name, email = _candidate_snapshot(str(message.get("candidate_id") or ""), {})
    summary = "Generic walk-in recruitment campaign; open drive without a candidate-specific interview slot."
    action = "No booking required; generic recruitment walk-in drive."
    with get_connection() as conn, conn.cursor() as cur:
        if _same_mail_alert(cur, candidate_id=str(message.get("candidate_id") or ""), provider_id=provider_id,
                            sender_email=message.get("sender_email"), subject=message.get("subject"),
                            sent_at=message.get("sent_at"), classifications={"recruitment_walkin"}):
            return None
        cur.execute("""INSERT INTO mail_monitoring_notifications(id,candidate_id,candidate_name,candidate_email,
          gmail_message_id,gmail_thread_id,email_analysis_id,classification,candidate_status,
          email_subject,sender_name,sender_email,email_received_at,ai_confidence,ai_summary,ai_reason,
          recommended_action,priority,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),now())
          ON CONFLICT (gmail_message_id, classification) DO NOTHING RETURNING *""",
          (_id(), str(message.get("candidate_id") or ""), name, email,
           provider_id, message.get("provider_thread_id"), message.get("analysis_id"),
           "recruitment_walkin", _CLASSIFICATION_STATUS["recruitment_walkin"],
           message.get("subject"), message.get("sender_name"), message.get("sender_email"),
           message.get("sent_at"), 0.0, summary[:1000],
           str(reason_code or message.get("ai_last_error_code") or "GENERIC_WALK_IN_DRIVE")[:1000],
           action[:1000],
           "low"))
        created = _rows(cur)
    return created[0] if created else None


def record_unread_selection_alert(message: dict[str, Any], *, evidence: str) -> dict[str, Any] | None:
    """File a parked Selection mail where an operator will see it.

    Like `record_unread_interview_alert`: no event, no stage change, no offer
    record -- nothing was decided about this mail. `UNIQUE(gmail_message_id,
    classification)` makes a second attempt a no-op.
    """
    provider_id = str(message.get("provider_message_id") or "").strip()
    if not provider_id:
        return None
    name, email = _candidate_snapshot(str(message.get("candidate_id") or ""), {})
    summary = (f"The reader could not classify this mail, and it states {evidence}. "
               "Open it and its attachments and act on it.")
    with get_connection() as conn, conn.cursor() as cur:
        if _same_mail_alert(cur, candidate_id=str(message.get("candidate_id") or ""), provider_id=provider_id,
                            sender_email=message.get("sender_email"), subject=message.get("subject"),
                            sent_at=message.get("sent_at"), classifications=SELECTION_RELATED_CLASSIFICATIONS):
            return None
        cur.execute("""INSERT INTO mail_monitoring_notifications(id,candidate_id,candidate_name,candidate_email,
          gmail_message_id,gmail_thread_id,email_analysis_id,classification,candidate_status,
          email_subject,sender_name,sender_email,email_received_at,ai_confidence,ai_summary,ai_reason,
          recommended_action,priority,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),now())
          ON CONFLICT (gmail_message_id, classification) DO NOTHING RETURNING *""",
          (_id(), str(message.get("candidate_id") or ""), name, email,
           provider_id, message.get("provider_thread_id"), message.get("analysis_id"),
           "selection_needs_reading", _CLASSIFICATION_STATUS["selection_needs_reading"],
           message.get("subject"), message.get("sender_name"), message.get("sender_email"),
           message.get("sent_at"), 0.0, summary[:1000],
           str(message.get("ai_last_error_code") or "AI_COULD_NOT_READ_THIS_MAIL")[:1000],
           "Read the mail and its attachments and act on it.",
           # High: an offer or a joining date nobody has seen may be today's.
           "high"))
        created = _rows(cur)
    return created[0] if created else None


def record_unread_interview_alert(
    message: dict[str, Any], *, evidence: str, reason_code: str = "", cancelling: bool = False,
) -> dict[str, Any] | None:
    """File an unread interview mail where an operator will see it.

    Carries no event and no booking: nothing was decided about this mail, which
    is the point of it. `UNIQUE(gmail_message_id, classification)` makes a
    second attempt a no-op, so the surfacing pass is safe to run every cycle.
    """
    provider_id = str(message.get("provider_message_id") or "").strip()
    if not provider_id:
        return None
    name, email = _candidate_snapshot(str(message.get("candidate_id") or ""), {})
    # What the reader should do differs entirely: one mail arranges an
    # interview, the other calls one off.
    summary = (
        f"The reader could not classify this mail, and it calls an interview off: {evidence}. "
        "Open it and cancel the booking by hand if there is one."
        if cancelling else
        f"The reader could not classify this mail, and it carries interview details: {evidence}. "
        "Open it and book the interview by hand if it is real."
    )
    action = ("Read the mail and cancel the booking by hand if there is one." if cancelling
              else "Read the mail and book the interview by hand if it is real.")
    with get_connection() as conn, conn.cursor() as cur:
        if _same_mail_alert(cur, candidate_id=str(message.get("candidate_id") or ""), provider_id=provider_id,
                            sender_email=message.get("sender_email"), subject=message.get("subject"),
                            sent_at=message.get("sent_at"), classifications=INTERVIEW_RELATED_CLASSIFICATIONS):
            return None
        cur.execute("""INSERT INTO mail_monitoring_notifications(id,candidate_id,candidate_name,candidate_email,
          gmail_message_id,gmail_thread_id,email_analysis_id,classification,candidate_status,
          email_subject,sender_name,sender_email,email_received_at,ai_confidence,ai_summary,ai_reason,
          recommended_action,priority,created_at,updated_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),now())
          ON CONFLICT (gmail_message_id, classification) DO NOTHING RETURNING *""",
          (_id(), str(message.get("candidate_id") or ""), name, email,
           provider_id, message.get("provider_thread_id"), message.get("analysis_id"),
           "interview_needs_reading", _CLASSIFICATION_STATUS["interview_needs_reading"],
           message.get("subject"), message.get("sender_name"), message.get("sender_email"),
           message.get("sent_at"), 0.0, summary[:1000],
           str(reason_code or message.get("ai_last_error_code") or "AI_COULD_NOT_READ_THIS_MAIL")[:1000],
           action[:1000],
           # High: an interview nobody has seen may be tomorrow's.
           "high"))
        created = _rows(cur)
    return created[0] if created else None


def visible_rows_sql(prefix: str = "") -> tuple[str, list[Any]]:
    p = f"{prefix}." if prefix else ""
    """Not dismissed, not a historical row the tool deliberately skipped, and
    not an alert whose own event the validator rejected.

    The last: on 2 Sep 2026 fifteen alerts were filed from events whose
    validation was REJECTED -- webinar invitations, job-alert digests, Indeed
    newsletters, an application receipt and a OneDrive welcome mail, three of
    them counted as job selections with an invented "John Doe" summary.
    Routing now fails such an event closed before any alert is written; this
    keeps the ones written before it off the screen and out of the counts
    without rewriting them. An alert with no event (Needs reading) is unaffected.
    """
    return (
        f"{p}dismissed_at IS NULL AND COALESCE({p}booking_status,'') <> 'Historical Skipped'"
        f" AND NOT EXISTS (SELECT 1 FROM ai_recruitment_events rejected_event"
        f" WHERE rejected_event.id = {p}ai_recruitment_event_id"
        " AND rejected_event.validation_status = 'REJECTED')"
        # Trashed alerts (migration 038) wait for purge or restore off screen.
        f" AND NOT EXISTS (SELECT 1 FROM mail_alert_trash trashed"
        f" WHERE trashed.notification_id = {p}id)",
        [],
    )


def _alert_trashed(cur: Any, gmail_message_id: str) -> bool:
    """True when an operator moved this email's Interview Related alert to Trash."""
    cur.execute("SELECT 1 FROM mail_alert_trash WHERE gmail_message_id=%s LIMIT 1", (gmail_message_id,))
    return cur.fetchone() is not None


def tracked_classification_sql(prefix: str = "") -> tuple[str, list[Any]]:
    """Only classifications the screen is built to act on, plus walk-in audit rows."""
    p = f"{prefix}." if prefix else ""
    visible = sorted(TRACKED_NOTIFICATION_CLASSIFICATIONS | {"recruitment_walkin"})
    placeholders = ", ".join("%s" for _ in visible)
    return f"{p}classification IN ({placeholders})", visible


def notification_visibility_sql() -> tuple[str, list[Any]]:
    """The rows an operator can actually reach on the Mail Alerts screen.

    Composed from the two pieces below because it used to be written twice.
    `notification_summary` counted every non-dismissed row while
    `list_notifications` also required a tracked classification, so the cards
    advertised 129 / 116 / 122 above a table that could only ever show
    17 / 4 / 10 — and clicking a card produced a number nothing on screen
    explained.

    Both callers build from the same pieces now, so the counts and the rows
    cannot describe different sets again.
    """
    rows_clause, rows_params = visible_rows_sql()
    tracked_clause, tracked_params = tracked_classification_sql()
    return f"{rows_clause} AND {tracked_clause}", rows_params + tracked_params


def notification_summary() -> dict[str, Any]:
    visibility, params = notification_visibility_sql()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT count(*) FILTER(WHERE dismissed_at IS NULL) visible_total,
          count(*) FILTER(WHERE NOT is_read AND dismissed_at IS NULL AND classification <> 'recruitment_walkin') unread,
          count(*) FILTER(WHERE classification='offer_received' AND dismissed_at IS NULL) new_offers,
          count(*) FILTER(WHERE classification='job_selection_confirmed' AND dismissed_at IS NULL) selections,
          count(*) FILTER(WHERE classification='joining_confirmed' AND dismissed_at IS NULL) joining_confirmations,
          count(*) FILTER(WHERE classification='interview_confirmed' AND booking_status='Auto Booked' AND dismissed_at IS NULL) auto_booked_interviews,
          count(*) FILTER(WHERE booking_status IN('Blocked','Processing Failed') AND dismissed_at IS NULL) booking_blocked,
          count(*) FILTER(WHERE (priority IN ('review_required','retry_pending') OR booking_status='AI_RETRY_PENDING')
            AND NOT (booking_status IN ('AI_RETRY_PENDING','Booking Removed') AND COALESCE(booking_id,'')<>'')
            AND NOT """ + booking_failure_sql() + """
            AND dismissed_at IS NULL) ai_retry_pending,
          count(*) FILTER(WHERE """ + booking_failure_sql() + """ AND dismissed_at IS NULL) booking_failed,
          count(*) FILTER(WHERE classification IN ('offer_received','offer_accepted','job_selection_confirmed') AND dismissed_at IS NULL) job_confirmed_count,
          count(*) FILTER(WHERE classification IN ('interview_confirmed','interview_rescheduled','interview_cancelled') AND dismissed_at IS NULL) interview_booking_count,
          count(*) FILTER(WHERE classification = ANY(%s) AND dismissed_at IS NULL) selection_related,
          count(*) FILTER(WHERE classification = ANY(%s) AND dismissed_at IS NULL) interview_related,
          count(*) FILTER(WHERE classification = ANY(%s) AND NOT is_read AND dismissed_at IS NULL) selection_unread,
          count(*) FILTER(WHERE classification = ANY(%s) AND NOT is_read AND dismissed_at IS NULL) interview_unread
          FROM mail_monitoring_notifications
          WHERE """ + visibility,
          [sorted(SELECTION_RELATED_CLASSIFICATIONS), sorted(INTERVIEW_RELATED_CLASSIFICATIONS),
           sorted(SELECTION_RELATED_CLASSIFICATIONS), sorted(INTERVIEW_RELATED_CLASSIFICATIONS), *params])
        names = [d.name for d in cur.description]
        return dict(zip(names, cur.fetchone()))


def clear_notifications(*, reviewer: str) -> int:
    """Dismiss every currently visible notification without deleting evidence."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE mail_monitoring_notifications SET
          dismissed_at=now(),is_read=true,read_at=COALESCE(read_at,now()),updated_at=now()
          WHERE dismissed_at IS NULL RETURNING id""")
        cleared = len(cur.fetchall())
    return cleared


def update_notification(notification_id: str, action: str, *, reviewer: str, notes: str = "", changes: dict[str, Any] | None = None) -> dict[str, Any]:
    if action not in {'read', 'unread', 'dismiss'}:
        raise ValueError('Notification decisions are automated')
    changes = dict(changes or {})
    corrected_event: dict[str, Any] | None = None
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM mail_monitoring_notifications WHERE id=%s FOR UPDATE", (notification_id,))
        rows = _rows(cur)
        if not rows:
            return {}
        before = rows[0]
        assignments: dict[str, Any] = {}
        if action == "read": assignments.update(is_read=True, read_at=now())
        elif action == "unread": assignments.update(is_read=False, read_at=None)
        elif action == "reviewed": assignments.update(is_reviewed=True, reviewed_at=now(), reviewed_by=reviewer, review_notes=notes)
        elif action == "dismiss": assignments.update(dismissed_at=now())
        elif action == "false-detection": assignments.update(is_false_detection=True,is_reviewed=True,reviewed_at=now(),reviewed_by=reviewer,review_notes=notes)
        elif action == "correct":
            classification = str(changes.get('classification') or '').lower()
            if classification not in CANONICAL_CLASSIFICATIONS: raise ValueError('Unsupported classification')
            assignments.update(classification=classification,candidate_status=str(changes.get('candidate_status') or _CLASSIFICATION_STATUS[classification]),is_reviewed=True,reviewed_at=now(),reviewed_by=reviewer,review_notes=notes)
        else: raise ValueError('Unsupported notification action')
        sql = ",".join(f"{key}=%s" for key in assignments)
        cur.execute(f"UPDATE mail_monitoring_notifications SET {sql},updated_at=now() WHERE id=%s RETURNING *", (*assignments.values(),notification_id))
        updated = _rows(cur)[0]
        if action in {'reviewed','false-detection','correct'}:
            cur.execute("""INSERT INTO mail_review_evaluations(id,notification_id,email_analysis_id,original_classification,
              corrected_classification,original_candidate_status,corrected_candidate_status,original_confidence,
              is_false_detection,review_notes,reviewed_by,created_at)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now())""",
              (_id(),notification_id,before.get('email_analysis_id'),before.get('classification'),updated.get('classification'),
               before.get('candidate_status'),updated.get('candidate_status'),before.get('ai_confidence'),action=='false-detection',notes,reviewer))
        if action=='correct' and before.get('ai_recruitment_event_id'):
            correction={'classification':updated.get('classification'),'candidate_status':updated.get('candidate_status'),'review_notes':notes,'reviewed_by':reviewer}
            cur.execute("""UPDATE ai_recruitment_events SET classification=%s,candidate_status=%s,
              corrected_result=%s::jsonb,review_status='APPROVED',reviewed_by=%s,reviewed_at=now(),review_notes=%s,updated_at=now()
              WHERE id=%s RETURNING *""",(updated.get('classification'),updated.get('candidate_status'),json.dumps(correction),reviewer,notes,before.get('ai_recruitment_event_id')))
            event_rows=_rows(cur)
            corrected_event=event_rows[0] if event_rows else None
    if corrected_event:
        apply_candidate_job_status(corrected_event,str(updated['classification']),str(updated['candidate_status']),force=True,updated_by=reviewer,review_notes=notes)
    return updated


def notification_reprocess_context(notification_id: str) -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT n.*,m.id AS mailbox_message_id,m.provider_message_id,m.provider_thread_id,
          m.sender_name,m.sender_email,m.recipient_email,m.subject,m.sent_at,m.body_text,m.html_body_text,
          b.* FROM mail_monitoring_notifications n
          JOIN mailbox_messages m ON m.provider_message_id=n.gmail_message_id AND m.mailbox_id=n.gmail_account_id
          JOIN candidate_mailboxes b ON b.id=m.mailbox_id WHERE n.id=%s""",(notification_id,))
        rows=_rows(cur)
    if not rows:return None
    row=rows[0]
    row['attachments']=[{**item,'text':item.get('extracted_text') or ''} for item in attachments_for_message(row['mailbox_message_id'],include_text=True)]
    return row


def record_interview_analysis(
    *, mailbox_message_id: str, email_analysis_id: str | None,
    mailbox_id: str, gmail_message_id: str, gmail_thread_id: str | None,
    candidate_id: str, result: dict[str, Any], validation_status: str,
    processing_status: str,
) -> dict[str, Any]:
    interview = dict(result.get("interview") or {})
    classification = canonical_classification(result)
    analysis_id = _id()
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO interview_mail_analyses(id,mailbox_message_id,email_analysis_id,
              gmail_account_id,gmail_message_id,gmail_thread_id,candidate_id,classification,
              is_interview_email,company_name,job_role,interview_round,interview_date,
              interview_time,timezone,meeting_link,interview_mode,location,ai_confidence,
              ai_summary,ai_reason,validation_status,processing_status,structured_result,
              created_at,updated_at)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,now(),now())
              ON CONFLICT(mailbox_message_id) DO UPDATE SET
                email_analysis_id=EXCLUDED.email_analysis_id,classification=EXCLUDED.classification,
                is_interview_email=EXCLUDED.is_interview_email,company_name=EXCLUDED.company_name,
                job_role=EXCLUDED.job_role,interview_round=EXCLUDED.interview_round,
                interview_date=EXCLUDED.interview_date,interview_time=EXCLUDED.interview_time,
                timezone=EXCLUDED.timezone,meeting_link=EXCLUDED.meeting_link,
                interview_mode=EXCLUDED.interview_mode,location=EXCLUDED.location,
                ai_confidence=EXCLUDED.ai_confidence,ai_summary=EXCLUDED.ai_summary,
                ai_reason=EXCLUDED.ai_reason,validation_status=EXCLUDED.validation_status,
                processing_status=EXCLUDED.processing_status,structured_result=EXCLUDED.structured_result,
                updated_at=now() RETURNING *""",
            (
                analysis_id, mailbox_message_id, email_analysis_id, mailbox_id, gmail_message_id,
                gmail_thread_id, candidate_id, classification,
                classification.startswith("interview_"),
                (result.get("company") or {}).get("name"), (result.get("job") or {}).get("title"),
                interview.get("round"), interview.get("date") or None, interview.get("time"),
                interview.get("timezone"), interview.get("meeting_link"), interview.get("mode"),
                interview.get("location"), float(result.get("confidence") or 0),
                result.get("summary"), result.get("reason"), validation_status,
                processing_status, json.dumps(result, default=str),
            ),
        )
        return _rows(cur)[0]


def record_booking_audit(
    *, analysis_id: str | None, candidate_id: str, gmail_message_id: str,
    gmail_thread_id: str | None, classification: str, booking_id: str | None,
    auto_booked: bool, validation_status: str, payment_status: str,
    duplicate_status: str, conflict_status: str, booking_status: str,
    previous_booking: dict[str, Any] | None = None,
    new_booking: dict[str, Any] | None = None, failure_code: str | None = None,
    failure_message: str | None = None, correlation_id: str | None = None,
    source_event_id: str | None = None, lifecycle_transition_key: str | None = None,
    source_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append an immutable outcome; an equivalent retry returns the same fact.

    Candidate aliases, regenerated analyses and worker correlation IDs must not
    rekey an outcome. Source message, action, slot and outcome identify the
    fact; source references/snapshots are fixed by its first committed writer.
    A changed outcome (e.g. failure then success) appends, never erases failure.
    """
    audit_id = _id()
    fact_key = hashlib.sha256(json.dumps([
        'booking-audit-v1', gmail_message_id, classification, booking_id or None,
        bool(auto_booked), booking_status, failure_code or None,
    ], separators=(',', ':')).encode()).hexdigest()
    with get_connection() as conn, conn.cursor() as cur:
        # Serialize legacy-row adoption and concurrent retries in one DB
        # transaction. The unique key is the final race/crash safety boundary.
        cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                    ('booking-audit:' + gmail_message_id + ':' + classification,))
        cur.execute("""SELECT * FROM interview_auto_booking_audit
          WHERE audit_fact_key=%s OR (audit_fact_key IS NULL
            AND gmail_message_id=%s AND classification=%s
            AND booking_id IS NOT DISTINCT FROM %s AND auto_booked=%s
            AND booking_status=%s AND failure_code IS NOT DISTINCT FROM %s)
          ORDER BY created_at,id LIMIT 1""",
          (fact_key,gmail_message_id,classification,booking_id or None,bool(auto_booked),booking_status,failure_code or None))
        existing = _rows(cur)
        if existing:
            return existing[0]  # Never backfill/repoint a historical row.
        cur.execute(
            """INSERT INTO interview_auto_booking_audit(id,booking_id,source,gmail_message_id,
              gmail_thread_id,email_analysis_id,candidate_id,classification,auto_booked,
              validation_status,payment_validation_status,duplicate_check_status,
              conflict_check_status,booking_status,previous_booking,new_booking,failure_code,
              failure_message,correlation_id,created_at,updated_at,
              audit_fact_key,source_event_id,lifecycle_transition_key,source_snapshot)
              VALUES(%s,%s,'AI Mail Monitoring',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                     %s::jsonb,%s::jsonb,%s,%s,%s,now(),now(),%s,%s,%s,%s::jsonb)
              ON CONFLICT(audit_fact_key) DO NOTHING
              RETURNING *""",
            (audit_id, booking_id, gmail_message_id, gmail_thread_id, analysis_id,
             candidate_id, classification, auto_booked, validation_status, payment_status,
             duplicate_status, conflict_status, booking_status,
             json.dumps(previous_booking or {}, default=str), json.dumps(new_booking or {}, default=str),
             failure_code, str(failure_message or "")[:1000] or None, correlation_id,
             fact_key,source_event_id,lifecycle_transition_key,json.dumps(source_snapshot or {},default=str)),
        )
        inserted = _rows(cur)
        if inserted:
            return inserted[0]
        cur.execute('SELECT * FROM interview_auto_booking_audit WHERE audit_fact_key=%s', (fact_key,))
        return _rows(cur)[0]


def booking_audit_for_message(gmail_message_id: str, classification: str) -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM interview_auto_booking_audit WHERE gmail_message_id=%s AND classification=%s ORDER BY auto_booked DESC,created_at DESC,id DESC LIMIT 1",
            (gmail_message_id, classification),
        )
        rows = _rows(cur)
    return rows[0] if rows else None


def notification_for_event(event_id: str) -> dict[str, Any] | None:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM mail_monitoring_notifications WHERE ai_recruitment_event_id=%s ORDER BY created_at DESC LIMIT 1",
            (event_id,),
        )
        rows = _rows(cur)
    return rows[0] if rows else None


def attach_booking_to_notification(
    notification_id: str, *, audit_id: str, booking_id: str | None,
    booking_status: str, result: dict[str, Any], priority: str | None = None,
    display_status: str | None = None, detail: str | None = None,
    schedule: dict[str, str] | None = None,
    block_reason: dict[str, str] | None = None,
) -> dict[str, Any]:
    interview = result.get("interview") or {}
    # A successful booking is always stored in the operational Asia/Kolkata
    # timezone. Notifications must display that same normalized schedule,
    # rather than the calendar provider's equivalent source-timezone value.
    display_date = (schedule or {}).get("date") or interview.get("date") or None
    display_time = (schedule or {}).get("time") or interview.get("time")
    display_timezone = "Asia/Kolkata" if schedule else interview.get("timezone")
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE mail_monitoring_notifications SET notification_type='interview_booking',
              booking_id=%s,booking_audit_id=%s,booking_status=%s,interview_round=%s,
              interview_date=%s,interview_time=%s,interview_timezone=%s,interview_mode=%s,
              meeting_link=%s,priority=COALESCE(%s,priority),
              candidate_status=COALESCE(%s,candidate_status),
              recommended_action=COALESCE(%s,recommended_action),
              booking_block_reason_code=%s,booking_block_reason=%s,
              booking_failure_code=%s,updated_at=now()
              WHERE id=%s RETURNING *""",
            (booking_id, audit_id, booking_status, interview.get("round"),
             display_date, display_time, display_timezone,
             interview.get("mode"), interview.get("meeting_link"), priority,
             display_status, detail,
             # Written unconditionally, not COALESCEd: a booking that later
             # succeeds must clear the reason it was previously blocked for.
             (block_reason or {}).get("reason_code"),
             (block_reason or {}).get("reason"),
             (block_reason or {}).get("internal_code"),
             notification_id),
        )
        rows = _rows(cur)
    return rows[0] if rows else {}


def list_booking_audit(*, candidate_id: str | None = None, booking_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    where: list[str] = []
    params: list[Any] = []
    if candidate_id:
        from services.recruitment_identity import aliases, load_links
        where.append('(candidate_id=%s OR candidate_id=ANY(%s))')
        params.extend([candidate_id, sorted(aliases(candidate_id, load_links()))])
    if booking_id:
        where.append("booking_id=%s"); params.append(booking_id)
    clause = " WHERE " + " AND ".join(where) if where else ""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT * FROM interview_auto_booking_audit{clause} ORDER BY created_at DESC LIMIT %s",
            params + [max(1, min(limit, 200))],
        )
        return _rows(cur)

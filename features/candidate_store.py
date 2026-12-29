"""Persistent storage for the Candidates / Profiles tracker.

This replaces the old Google Sheet ("Profiles list update Form"). Every row
that used to live in the sheet is now a record in `data/candidates.json` and
is editable directly from the dashboard.

Schema (one row):

    {
        "id":            "auto-generated short id (string)",
        "name":          "candidate full name",
        "stage":         "in_progress | completed | fail | dropped",
        "technology":    "SAP BASIS | React JS | AWS Admin | ..." (free text),
        "task":          "not_started | in_progress | decision_need | completed",
        "phone":         "10-digit Indian phone or international",
        "email":         "candidate email address (stored lowercase)",
        "reference":     "who referred the lead (free text)",
        "payment":       <int> rupees (0 if blank),
        "date":          "YYYY-MM-DD" (interview slot day when slot_confirmed; else lead logged date),
        "logged_date":   "YYYY-MM-DD" (when the lead was first logged — never overwritten by slot assign),
        "time":          "HH:MM" 24h (blank ok),
        "time_end":      "HH:MM" 24h interview slot end (blank ok),
        "slot_confirmed": false until owner + initial payment (handler workspace rule),
        "slot_confirmed_at": ISO timestamp when slot was confirmed (blank ok),
        "slots_group_posted": true after slot screenshot posted in Interview slots WA group,
        "interview_attendee": "registry staff | Tool — who supported the live interview (set when marking attendance)",
        "interview_attendance_status": "attended | not_attended | technical_issue | cancelled | rescheduled | released_for_reschedule | re_service | blank (pending)",
        "interview_attendance_remark": "optional note when logging attendance",
        "interview_attended": legacy bool — true when status is attended,
        "interview_attended_at": ISO timestamp when attendance was logged,
        "interview_attended_by": handler name who logged attendance,
        "purpose":       "interview_support | work_support | experience_docs | other (Excel PURPOSE column)",
        "expenses":      "free text — e.g. '12000 GYM', '3000 fuel' (was 'Expenses <referrer>')",
        "notes":         "free text — any extra context",
        "created_at":    ISO timestamp (set on insert),
        "updated_at":    ISO timestamp (set on every patch),
    }

Everything is intentionally JSON-on-disk with a coarse lock so it matches
the rest of the project (`crm/leads.json`, `ai_smart_reply.json`, etc.).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import re
import time
import uuid
import shutil
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache, wraps
from pathlib import Path
from datetime import date as _date, datetime, timedelta, timezone
from threading import Lock, RLock

from core.config import DATA_DIR
from features.candidate_attachments import (
    ATTACHMENT_FIELDS,
    AttachmentType,
    classify_legacy_attachment,
    parse_attachment_type,
    partition_candidate_attachments,
)
from features import interview_round_evidence as round_evidence
from features import payment_allocation
from features import payment_receipts
from features import test_record_exclusions

_FILE = os.path.join(DATA_DIR, "candidates.json")
# Each candidate gets its own folder under here so we never accidentally
# mix screenshots between people, even if filenames collide.
PROOFS_DIR = os.path.join(DATA_DIR, "candidates_proofs")
RESUMES_DIR = os.path.join(DATA_DIR, "candidates_resumes")
_lock = Lock()
# Held by every path that creates a booking row -- the public booking form, the
# Daily Ops slot route and the Gmail automation -- across its "is this already
# booked?" check and the write that follows. Paths holding separate locks, or
# none, each read "not booked yet" and each wrote a row: on 18 Sep one
# interview was booked twice, eight seconds apart, by the form and the slot
# route. A process lock is enough because production runs one worker process;
# tests/test_one_booking_per_interview.py fails if the Dockerfile stops saying so.
class _BookingLock:
    """One booking decision at a time.

    Within the process an RLock (re-entrant: the booking paths nest). Across
    processes on this host -- a second worker, a script run beside the server
    -- an exclusive lock on a file next to the data, held by the outermost
    holder only and released by the kernel if a process dies holding it.
    Where file locks are unavailable (Windows test runs) the RLock alone
    stands, which is what production had until 12 Oct.
    """

    def __init__(self) -> None:
        import threading

        self._rlock = RLock()
        self._local = threading.local()

    def _lock_path(self) -> str:
        return os.path.join(os.path.dirname(os.path.abspath(_FILE)) or DATA_DIR, ".booking.lock")

    def __enter__(self):
        self._rlock.acquire()
        depth = getattr(self._local, "depth", 0)
        if depth == 0:
            self._local.handle = None
            try:
                import fcntl

                handle = open(self._lock_path(), "a+")
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                self._local.handle = handle
            except ImportError:
                pass
            except OSError:
                logging.getLogger(__name__).warning(
                    "Booking file lock unavailable; the process lock alone serialises bookings"
                )
        self._local.depth = depth + 1
        return self

    def __exit__(self, *_exc) -> bool:
        self._local.depth -= 1
        if self._local.depth == 0 and getattr(self._local, "handle", None) is not None:
            try:
                import fcntl

                fcntl.flock(self._local.handle.fileno(), fcntl.LOCK_UN)
            finally:
                self._local.handle.close()
                self._local.handle = None
        self._rlock.release()
        return False


BOOKING_LOCK = _BookingLock()
_load_cache: dict | None = None
_load_cache_at: float = 0.0
_LOAD_CACHE_TTL = 15.0  # seconds — avoids repeated PG reads per dashboard refresh

# Allowed image MIME types for payment-proof uploads. We deliberately
# keep this short — the dashboard is meant for screenshots / receipts,
# not arbitrary file uploads.
_ALLOWED_MIME = {
    "image/jpeg": "jpg",
    "image/jpg":  "jpg",
    "image/png":  "png",
    "image/webp": "webp",
    "image/gif":  "gif",
    "image/heic": "heic",
    "image/heif": "heif",
}
_ALLOWED_RESUME_MIME = {
    "application/pdf": "pdf",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/plain": "txt",
}
MAX_PROOF_BYTES = 8 * 1024 * 1024  # 8 MB per screenshot
MAX_RESUME_BYTES = 10 * 1024 * 1024  # 10 MB per resume file

VALID_STAGES = {"in_progress", "completed", "fail", "dropped"}
VALID_TASKS = {"not_started", "in_progress", "decision_need", "completed"}

# Auto-generated screenshot / import placeholders — never store in candidate notes.
_SCREENSHOT_NOTE_NOISE = (
    "microsoft teams — read from screenshot",
    "microsoft teams - read from screenshot",
    "zoom — read from screenshot",
    "zoom - read from screenshot",
    "google calendar — read from screenshot",
    "google calendar - read from screenshot",
    "read from screenshot",
    "manual entry on submit-slot form",
    "candidate screenshot upload",
    "candidate manual slot entry",
    "public-upload",
)


def sanitize_candidate_notes(text: str) -> str:
    """Drop platform/import boilerplate from notes; keep real operator text."""
    raw = (text or "").strip()
    if not raw:
        return ""
    kept: list[str] = []
    for line in raw.splitlines():
        chunk = line.strip()
        if not chunk:
            continue
        lower = chunk.lower()
        if lower in _SCREENSHOT_NOTE_NOISE:
            continue
        for noise in _SCREENSHOT_NOTE_NOISE:
            if noise in lower:
                chunk = re.sub(re.escape(noise), "", chunk, flags=re.IGNORECASE).strip()
                chunk = re.sub(r"^[·\-–—\s]+|[·\-–—\s]+$", "", chunk).strip()
                lower = chunk.lower()
        if chunk and lower not in _SCREENSHOT_NOTE_NOISE:
            kept.append(chunk)
    return "\n".join(kept).strip()


def purge_screenshot_placeholder_notes() -> dict[str, int]:
    """One-shot cleanup: remove stored Teams/screenshot boilerplate from every candidate."""
    data = _load(force=True)
    rows = data.get("candidates") or []
    changed = 0
    for row in rows:
        old = row.get("notes") or ""
        new = sanitize_candidate_notes(old)
        if new != old:
            row["notes"] = new
            row["updated_at"] = _now_iso()
            changed += 1
    if changed:
        data["candidates"] = rows
        _save(data)
    return {"changed": changed, "total": len(rows)}

# Every candidate is expected to pay this much as the baseline onboarding
# amount. Anything less is tracked as a pending balance with a required
# follow-up remark.
#
# Two baselines because we have two acquisition channels:
#   - direct  (default): ₹20,000 per profile
#   - consultancy        : ₹15,000 per profile (consultancy partner already
#                          takes their cut, so we charge the client less)
# A per-candidate boolean `consultancy` flips the default. The operator
# can still override `expected_payment` manually for either path.
DEFAULT_EXPECTED_PAYMENT       = 20_000
CONSULTANCY_EXPECTED_PAYMENT   = 15_000
ROUND_WISE_EXTERNAL_PAYMENT = 5_000
ROUND_WISE_INTERNAL_PAYMENT = 9_000
BGV_CERTIFICATES_PAYMENT = 30_000
# Legacy aliases (domestic/non_domestic → external/internal)
ROUND_WISE_DOMESTIC_PAYMENT = ROUND_WISE_EXTERNAL_PAYMENT
ROUND_WISE_NON_DOMESTIC_PAYMENT = ROUND_WISE_INTERNAL_PAYMENT
# Minimum initial payment before a handler may mark the interview slot confirmed.
PROFILE_SERVICE_SLOT_MIN_PAYMENT = 10_000

VALID_SERVICE_TYPES = {"profile_service", "round_wise"}
VALID_INTERVIEW_SCOPES = {"external", "internal"}
VALID_PURPOSES = {"interview_support", "work_support", "experience_docs", "other"}
#: The rounds Daily Ops lists by name. L3 was removed (owner, 24 Nov): it is
#: no longer offered, filtered by name or accepted for a booking.
STANDARD_INTERVIEW_ROUNDS = frozenset({
    "L1", "L2", "HR", "Final", "Screening",
})
#: Rounds no longer offered (owner, 24 Nov). A row that already says L3 keeps
#: it -- shown, exported and saved unchanged, and filed under "Others" in Daily
#: Ops -- but nothing new is set to it: see bookable_interview_round.
RETIRED_INTERVIEW_ROUNDS = frozenset({"L3"})
#: Every round label a booking may store. Assessment (15 Nov) is kept rather
#: than saved as blank; Daily Ops files it, with any other label off the
#: standard six, under "Others". Free text is still not a round: an unknown
#: label normalises to "" (see normalise_interview_round).
VALID_INTERVIEW_ROUNDS = STANDARD_INTERVIEW_ROUNDS | frozenset({"Assessment"})
#: What a stored round may read as: the valid ones and the retired ones, so a
#: historical L3 is never read back as blank.
_KNOWN_INTERVIEW_ROUNDS = VALID_INTERVIEW_ROUNDS | RETIRED_INTERVIEW_ROUNDS
#: Daily Ops round-filter token beside the six round names (owner, 15 Nov):
#: "Others" is every booking whose round is not one of the standard six -- no
#: round recorded, Assessment, or any other label.
ROUND_FILTER_OTHER = "other"
#: Bookings that hold a slot but have no interview round by nature: an
#: assessment, and the non-interview meetings the mail agent books (career
#: consultation, BGV verification -- 23 Nov). They are never "Needs Review".
ROUNDLESS_BOOKING_TYPES = frozenset({"Assessment", *round_evidence.NON_INTERVIEW_BOOKING_TYPES})


def booking_type_of(row: dict | None) -> str:
    """The booking's type; a row without one is an interview."""
    return _clean_str((row or {}).get("booking_type")) or "Interview"


def booking_has_no_round(row: dict | None) -> bool:
    """True for a booking type that has no interview round (see ROUNDLESS_BOOKING_TYPES)."""
    return booking_type_of(row) in ROUNDLESS_BOOKING_TYPES
#: Bookings with no round their evidence states (23 Nov): what Daily Ops shows
#: as "Needs Review" and Bookings analytics counts under that name. The old
#: analytics label "Unspecified" still selects them.
ROUND_FILTER_NEEDS_REVIEW = "needs_review"
ROUND_NEEDS_REVIEW_LABEL = "Round not specified"
_ROUND_FILTER_ALIASES = {
    "other": ROUND_FILTER_OTHER, "others": ROUND_FILTER_OTHER,
    "needs review": ROUND_FILTER_NEEDS_REVIEW, "needs_review": ROUND_FILTER_NEEDS_REVIEW,
    "round not specified": ROUND_FILTER_NEEDS_REVIEW,
    "unspecified": ROUND_FILTER_NEEDS_REVIEW,
}
#: The sitting is off and the hour is free, but no replacement has been booked
#: yet: "Awaiting new slot" in Daily Ops.
RELEASED_FOR_RESCHEDULE_STATUS = "released_for_reschedule"
#: The sitting went ahead but could not be completed for a technical reason --
#: UltraViewer failing, a microphone, the connection dropping: "Technical issue"
#: in Daily Ops. It was recorded as Attended with the problem in the note, which
#: counted a failed sitting as an attended one. Like Attended and Not attended it
#: reports what happened at the sitting, so it names who was there and can only
#: be logged on or after the interview date. Awaiting new slot stays the status
#: for a sitting that is off and waits for a replacement.
TECHNICAL_ISSUE_STATUS = "technical_issue"

INTERVIEW_ATTENDANCE_STATUSES = frozenset({
    "attended",
    "not_attended",
    TECHNICAL_ISSUE_STATUS,
    "cancelled",
    "rescheduled",
    RELEASED_FOR_RESCHEDULE_STATUS,
    # Admin-only marker that grants one free repeat interview. It is never
    # surfaced on the candidate portal and never counts as attendance.
    "re_service",
})


def baseline_for(consultancy: bool) -> int:
    """The default rupee baseline a candidate is expected to pay."""
    return CONSULTANCY_EXPECTED_PAYMENT if consultancy else DEFAULT_EXPECTED_PAYMENT


def baseline_for_service(
    service_type: str,
    *,
    consultancy: bool = False,
    interview_scope: str = "external",
    bgv_certificates: bool = False,
) -> int:
    if service_type == "round_wise":
        scope = _normalise_interview_scope(interview_scope)
        base = (
            ROUND_WISE_INTERNAL_PAYMENT
            if scope == "internal"
            else ROUND_WISE_EXTERNAL_PAYMENT
        )
    else:
        base = baseline_for(consultancy)
    return base + (BGV_CERTIFICATES_PAYMENT if bgv_certificates else 0)

# The referrer (handler) is paid this share of every rupee the client pays
# the business. The operator does not log commissions by hand — they're
# computed from the candidate's `payment` field. The handler_expenses
# ledger now only tracks money already paid OUT (commission disbursements,
# travel, food etc.) — net = auto_earnings − paid_out.
#
# Commission is based on eligible cash received, capped at the agreed client
# charge. Charging below the prescribed tariff does not reduce the referrer's
# percentage; the agreed deal itself already limits the commissionable amount.
HANDLER_COMMISSION_PCT = 50
PROFILE_CLOSURE_COMPLIMENTARY_AMOUNT = 5_000


# Rules about particular people read their names from the private people
# registry on the data volume (features/people_registry.py), never from code.
from features import people_registry as _people


def profile_closure_admin_reference() -> str:
    """The referrer who receives the profile-closure complimentary amount."""
    return _people.get().values["profile_closure_admin_reference"]


def default_slot_booker_reference() -> str:
    """The referrer of a candidate the booking form creates, when none is given."""
    return _people.get().values["default_slot_booker_reference"]

_log = logging.getLogger(__name__)


class AccountingSourceUnavailable(RuntimeError):
    """A store a payable balance depends on could not be read.

    Raised internally so a missing source takes the same path as a corrupt
    one, and both end up reported rather than silently treated as zero.
    """


# Stores that a handler's payable balance is computed from. Losing any of them
# does not break the arithmetic — it quietly removes an offset, which is how
# the August 2026 opening balances came to be overstated after the service
# split. Anything added here must also be registered for migration.
REQUIRED_ACCOUNTING_SOURCES = ("handler_expenses", "handler_salaries",
                               "payment_verification_ledger")


def unavailable_accounting_sources() -> list[str]:
    """Which required accounting stores cannot be read right now."""
    missing: list[str] = []
    try:
        from features import handler_expenses as _he
        if not _he.store_available():
            missing.append("handler_expenses")
    except Exception:
        missing.append("handler_expenses")
    try:
        from features import handler_salaries as _hs
        if not _hs.store_available():
            missing.append("handler_salaries")
    except Exception:
        missing.append("handler_salaries")
    try:
        from features.payment_verification_engine import ledger_available
        if not ledger_available():
            missing.append("payment_verification_ledger")
    except Exception:
        missing.append("payment_verification_ledger")
    return missing

# Owners / admins — not handler commission recipients (hidden from payout UI).
def handler_payout_excluded_reference_keys() -> frozenset[str]:
    return frozenset(_people.get().values["handler_payout_excluded_reference_keys"])


# Always offered in the Reference dropdown (even before their first lead).
def handler_reference_presets() -> tuple[str, ...]:
    return tuple(_people.get().values["handler_reference_presets"])


# WhatsApp interview-slots group — always offer in public submit-slot dropdown.
def public_slot_booker_names() -> tuple[str, ...]:
    return tuple(_people.get().values["public_slot_booker_names"])


# No longer booking slots via /submit-slot (placed, dropped, etc.).
def public_slot_booking_excluded() -> tuple[str, ...]:
    return tuple(_people.get().values["public_slot_booking_excluded"])


def prescribed_baseline(row: dict) -> int:
    """Tariff before any manual expected_payment override."""
    consultancy = bool(row.get("consultancy", False))
    service_type = _normalise_service_type(row.get("service_type"), row)
    interview_scope = _normalise_interview_scope(row.get("interview_scope"), row)
    return baseline_for_service(
        service_type,
        consultancy=consultancy,
        interview_scope=interview_scope,
        bgv_certificates=_coerce_bool(row.get("bgv_certificates")),
    )


def effective_expected_payment(row: dict) -> int:
    """Agreed client charge for this row (manual override or prescribed baseline)."""
    if is_free_service_candidate(row.get("name") or ""):
        return 0
    consultancy = bool(row.get("consultancy", False))
    service_type = _normalise_service_type(row.get("service_type"), row)
    interview_scope = _normalise_interview_scope(row.get("interview_scope"), row)
    fallback = baseline_for_service(
        service_type,
        consultancy=consultancy,
        interview_scope=interview_scope,
        bgv_certificates=_coerce_bool(row.get("bgv_certificates")),
    )
    expected = int(row.get("expected_payment") or 0)
    if expected <= 0:
        return fallback
    # Stale direct default (₹20k) on a consultancy profile row — use ₹15k channel
    # baseline. The BGV add-on is part of the standard price on either channel.
    if service_type == "profile_service" and consultancy:
        add_on = BGV_CERTIFICATES_PAYMENT if _coerce_bool(row.get("bgv_certificates")) else 0
        if expected == DEFAULT_EXPECTED_PAYMENT + add_on:
            return CONSULTANCY_EXPECTED_PAYMENT + add_on
    return expected


def payment_allocation_for(row: dict) -> dict:
    """How this row's verified money splits between service and BGV.

    `expected_payment` already includes the BGV charge, so the service
    obligation is what remains once the pass-through is taken out.
    """
    bgv_enabled = _coerce_bool(row.get("bgv_certificates"))
    bgv_expected = BGV_CERTIFICATES_PAYMENT if bgv_enabled else 0
    expected = effective_expected_payment(row)
    return payment_allocation.allocate(
        verified_total=int(row.get("payment") or 0),
        service_expected=max(0, expected - bgv_expected),
        bgv_expected=bgv_expected,
        bgv_enabled=bgv_enabled,
    )


def referrer_commission_basis(row: dict) -> int:
    """Rupee basis for handler commission before the 50% split.

    BGV certificates are billed by a third-party company and are only
    mediated here, so their ₹30k pass-through amount is never commissionable.
    """
    received = int(row.get("payment") or 0)
    if received <= 0:
        return 0
    # Commission follows the money actually received, not the invoice, and only
    # the service part of it. Subtracting the BGV charge from the total was too
    # blunt: a candidate who owes ₹20,000 service plus ₹30,000 BGV and has paid
    # ₹30,000 has settled the service in full, so ₹20,000 is commissionable —
    # the old arithmetic gave ₹0. Allocation decides which money is which.
    return payment_allocation.commissionable_amount(payment_allocation_for(row))


def referrer_commission_amount(row: dict) -> int:
    return (referrer_commission_basis(row) * HANDLER_COMMISSION_PCT) // 100


def is_closed_profile_service(row: dict) -> bool:
    """Whether a candidate earns the two profile-closure complimentary amounts."""
    return (
        str(row.get("stage") or "").strip().lower() == "completed"
        and _normalise_service_type(row.get("service_type"), row) == "profile_service"
    )


def candidate_is_selected(row: dict) -> bool:
    """Selected: the final outcome of a successful profile-wise candidate.

    A profile-wise candidate whose stage is Closed / Completed has been placed,
    and every page shows them as ★ Selected. It is derived, never stored: the
    stage stays "completed" and the service type "profile_service", so every
    query, payment and complimentary rule that reads those values is unchanged.
    A round-wise candidate who completes stays Closed / Completed. Selected is a
    candidate-level outcome -- not an interview attendance status, and not an
    interview's own result (INTERVIEW_RESULT_VALUES), which can also be
    "selected" for one round.
    """
    return is_closed_profile_service(row)


def referrer_complimentary_amount(row: dict) -> int:
    reference = _reference_key(row.get("reference") or "")
    if reference == "unknown" or not is_closed_profile_service(row):
        return 0
    return PROFILE_CLOSURE_COMPLIMENTARY_AMOUNT


def admin_complimentary_amount(row: dict) -> int:
    if not is_closed_profile_service(row):
        return 0
    return PROFILE_CLOSURE_COMPLIMENTARY_AMOUNT


def handler_earning_allocations(row: dict) -> dict[str, int]:
    """Allocate base commission and closure extras to their earning handlers."""
    allocations: dict[str, int] = {}
    reference = _reference_key(row.get("reference") or "")
    if reference != "unknown":
        allocations[reference] = (
            referrer_commission_amount(row) + referrer_complimentary_amount(row)
        )
    admin_bonus = admin_complimentary_amount(row)
    if admin_bonus:
        admin_key = _reference_key(profile_closure_admin_reference())
        allocations[admin_key] = allocations.get(admin_key, 0) + admin_bonus
    return {key: amount for key, amount in allocations.items() if amount > 0}


# ── Helpers ─────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_iso_date() -> str:
    """Local calendar date. Payout months follow the operator's calendar, not
    UTC — a closure logged late on the 31st belongs to that month."""
    return datetime.now().strftime("%Y-%m-%d")


def canonical_technology(tech: str) -> str:
    """Merge spelling variants (e.g. React Js vs React JS) for roster grouping.

    The variants live in features/designation_taxonomy.json with the
    designations and stacks, so the dashboard reads the same list."""
    from features import designation_taxonomy

    return designation_taxonomy.canonical_technology(tech)


# Who supported the interview (set when marking attendance): the staff in the
# people registry, then "Tool" (an automated attendee, not a person).
def interview_attendee_names() -> tuple[str, ...]:
    return _people.interview_attendee_names()


def default_interview_attendee() -> str:
    return _people.get().values["default_interview_attendee"]


TOOL_PROFILE_CANDIDATE_TECHNOLOGY = "Data Analyst"


def _normalise_candidate_name_key(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def candidate_phone_identity(phone: str | None) -> str:
    """Stable identity; +91, leading zero, spaces and punctuation normalize alike."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if len(digits) >= 8 else ""




def _title_case_name(name: str) -> str:
    """Format candidate name into standard Title Case while preserving initials."""
    words = (name or "").strip().split()
    out = []
    for w in words:
        if len(w) == 1 or (len(w) == 2 and w.endswith(".")):
            out.append(w.upper())
        else:
            out.append(w[0].upper() + w[1:].lower())
    return " ".join(out)


def canonical_candidate_name(name: str) -> str:
    """Single display name per person: a registry alias or pattern (one person
    written two ways, surname first or not), otherwise the name in Title Case."""
    raw = _clean_str(name)
    if not raw:
        return ""
    key = _normalise_candidate_name_key(raw)
    override = _people.canonical_name_override(key)
    if override is not None:
        return override
    return _title_case_name(raw)


def candidate_filter_key(name: str) -> str:
    """The one person a Candidate dropdown selects, as a comparable key.

    The dropdown lists canonical names, so a row belongs to the selection only
    when its own name canonicalises to the same person. This is an equality
    test on purpose: `candidate_matches_search` is a free-text search that
    accepts any word of the query, which is right for a search box and wrong
    for a selection -- "Asha M S" matched "Ashok Kumar" through "ash".
    """
    return _normalise_candidate_name_key(canonical_candidate_name(name))


def candidate_defaults_to_tool_attendee(name: str) -> bool:
    """Complimentary profiles: Tool attends and the Data Analyst tech stack."""
    return is_free_service_candidate(name)


def is_free_service_candidate(name: str) -> bool:
    """Complimentary Tool-attended profiles — no client payment expected."""
    return _people.is_free_service_name(name)


# ── Re-Service ───────────────────────────────────────────────────────────────
# An admin marks a round "Re-Service" when the candidate deserves one free
# repeat interview. The grant lives entirely on the candidate row: the public
# booking flow never names it, and the candidate portal never renders it.
RE_SERVICE_STATUS = "re_service"


def re_service_grant_allowed(role: str) -> bool:
    """Only administrators may issue the one-time Re-Service entitlement."""
    return _clean_str(role).lower() == "admin"


def row_has_re_service_grant(row: dict) -> bool:
    """True when this row carries an unused Re-Service entitlement."""
    if not isinstance(row, dict):
        return False
    return _coerce_bool(row.get("re_service_eligible")) and not _coerce_bool(
        row.get("re_service_consumed")
    )


def find_re_service_grant(
    *,
    name: str = "",
    phone: str = "",
    interview_round: str = "",
    candidate_id: str = "",
    rows: list[dict] | None = None,
) -> dict | None:
    """Locate an unused Re-Service grant for this candidate.

    Matching follows the identifiers the booking form actually supplies:
    candidate id when known, otherwise phone + interview round, falling back to
    phone alone and finally the canonical name. Returns None when the candidate
    has no grant, which keeps every normal booking on the untouched path.
    """
    if rows is None:
        rows = list_candidates(stage="all", month="all")
    grants = [r for r in rows if row_has_re_service_grant(r)]
    if not grants:
        return None

    cid = _clean_str(candidate_id)
    if cid:
        hit = next((r for r in grants if str(r.get("id") or "") == cid), None)
        if hit:
            return hit
        return None

    phone_key = candidate_phone_identity(phone)
    round_label = normalise_interview_round(interview_round)
    if phone_key:
        by_phone = [
            r for r in grants
            if candidate_phone_identity(r.get("phone")) == phone_key
        ]
        if by_phone:
            if round_label:
                exact = next(
                    (
                        r for r in by_phone
                        if normalise_interview_round(r.get("interview_round")) == round_label
                    ),
                    None,
                )
                if exact:
                    return exact
            return by_phone[0]
        return None

    name_key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
    if name_key:
        by_name = [
            r for r in grants
            if _normalise_candidate_name_key(r.get("name") or "") == name_key
        ]
        if by_name:
            if round_label:
                exact = next(
                    (
                        r for r in by_name
                        if normalise_interview_round(r.get("interview_round")) == round_label
                    ),
                    None,
                )
                if exact:
                    return exact
            return by_name[0]
    return None


def candidate_is_re_service_eligible(
    *,
    name: str = "",
    phone: str = "",
    interview_round: str = "",
    candidate_id: str = "",
) -> bool:
    """Public-facing predicate used to waive payment for one repeat booking."""
    return find_re_service_grant(
        name=name,
        phone=phone,
        interview_round=interview_round,
        candidate_id=candidate_id,
    ) is not None


def grant_re_service(cid: str, *, by: str = "") -> dict | None:
    """Give this candidate one free re-service interview."""
    data = _load()
    rows = data.get("candidates") or []
    for i, r in enumerate(rows):
        if str(r.get("id") or "") != str(cid):
            continue
        r = dict(r)
        r["re_service_eligible"] = True
        r["re_service_consumed"] = False
        r["re_service_granted_at"] = _now_iso()
        r["re_service_granted_by"] = (by or "").strip()[:120]
        r["re_service_consumed_at"] = ""
        r["updated_at"] = _now_iso()
        rows[i] = r
        data["candidates"] = rows
        _save(data)
        return _with_computed(r)
    return None


def consume_re_service_grant(cid: str, *, booking_id: str = "") -> dict | None:
    """Burn the one-time grant once the re-service interview is completed."""
    data = _load()
    rows = data.get("candidates") or []
    for i, r in enumerate(rows):
        if str(r.get("id") or "") != str(cid):
            continue
        if not _coerce_bool(r.get("re_service_eligible")):
            return _with_computed(dict(r))
        r = dict(r)
        r["re_service_eligible"] = False
        r["re_service_consumed"] = True
        r["re_service_consumed_at"] = _now_iso()
        if booking_id:
            r["re_service_consumed_booking_id"] = str(booking_id)
        r["updated_at"] = _now_iso()
        rows[i] = r
        data["candidates"] = rows
        _save(data)
        return _with_computed(r)
    return None


def is_low_priority_slot_booker(name: str) -> bool:
    """Last-priority bookers via submit-slot — cannot take slots held by others."""
    return _people.is_low_priority_name_key(_normalise_candidate_name_key(canonical_candidate_name(name)))


# Nicknames / WhatsApp handles → substring expected in canonical store name
# (people registry: candidate_search_hints).
def _candidate_search_hints():
    return _people.get().values["candidate_search_hints"]


def candidate_matches_search(name: str, query: str) -> bool:
    """True when free-text query matches candidate display name (incl. nicknames)."""
    q = (query or "").strip().lower()
    if not q:
        return True
    n = _normalise_candidate_name_key(name)
    if not n:
        return False
    if q in n:
        return True
    hint_table = _candidate_search_hints()
    hints = hint_table.get(q)
    if hints:
        return any(h in n for h in hints)
    for part in q.split():
        if len(part) < 2:
            continue
        if part in n:
            return True
        part_hints = hint_table.get(part)
        if part_hints and any(h in n for h in part_hints):
            return True
    return False


def row_candidate_technology(row: dict) -> str:
    stored = canonical_technology(row.get("technology") or "")
    if candidate_defaults_to_tool_attendee(row.get("name") or ""):
        if stored in {"", "Unspecified"}:
            return TOOL_PROFILE_CANDIDATE_TECHNOLOGY
    return stored


def infer_interview_attendee(technology: str = "", name: str = "") -> str:
    if candidate_defaults_to_tool_attendee(name):
        return "Tool"
    return default_interview_attendee()


def normalise_interview_attendee_name(raw: str | None) -> str:
    key = (raw or "").strip()
    if not key:
        return ""
    canon = _canonical_reference_name(key)
    lowered = canon.lower()
    staff = tuple(_people.get().values["interview_attendee_staff"])
    for person in staff:
        if lowered == person.lower():
            return person
    if lowered == "tool":
        return "Tool"
    raise ValueError(f"Interview attendee must be {', '.join(staff)}, or Tool")


# The graded feedback scale the "Mark as Attended" modal now offers, best to
# worst. "negative" is shared with the legacy two-value scale, so a row saved
# before the grades existed stays valid and keeps its meaning.
INTERVIEW_FEEDBACK_VALUES = {
    "excellent", "good", "average", "needs_improvement", "negative",
}
# Still accepted and stored as-is: rows written before the grading scale carry
# "positive", and old API callers may still send it. Kept valid so no stored
# data is rewritten and no existing caller breaks.
LEGACY_INTERVIEW_FEEDBACK_VALUES = {"positive"}


def normalise_interview_feedback(raw: str | None) -> str:
    """Map feedback onto a supported outcome ("" = not set).

    The scale is Excellent / Good / Average / Needs Improvement / Negative.
    The legacy "positive" (and its synonyms) stays valid and unchanged so a row
    saved before the grades existed is never rewritten; legacy "good"/"pass"
    map onto the grade "good". Free-text synonyms are mapped where unambiguous.
    """
    key = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key in {"", "pending", "none"}:
        return ""
    if key in INTERVIEW_FEEDBACK_VALUES:
        return key
    if key in LEGACY_INTERVIEW_FEEDBACK_VALUES:
        return key
    # Unambiguous synonyms onto the new scale / legacy values.
    if key in {"good", "pass", "passed"}:
        return "good"
    if key in {"excellent", "outstanding", "great"}:
        return "excellent"
    if key in {"average", "ok", "okay", "fair", "mediocre"}:
        return "average"
    if key in {"needs_improvement", "needsimprovement", "weak", "below_average"}:
        return "needs_improvement"
    if key in {"negative", "bad", "fail", "failed", "poor"}:
        return "negative"
    if key in {"positive"}:
        return "positive"
    raise ValueError(
        "Interview feedback must be one of: excellent, good, average, "
        "needs_improvement, negative"
    )


# The outcome of an attended interview, independent of how it went: whether the
# candidate is through to the next round, selected, rejected, or still waiting
# to hear. Additive and optional — a row that never recorded one reads "" and
# nothing downstream requires it, so this field is backward compatible.
INTERVIEW_RESULT_VALUES = {
    "awaiting_result", "next_round", "selected", "rejected",
}


def normalise_interview_result(raw: str | None) -> str:
    """Map an interview result onto a supported value ("" = not set).

    Values are Awaiting result / Next round / Selected / Rejected. Common
    synonyms map on where unambiguous; anything else is rejected so a typo
    cannot silently store a meaningless result.
    """
    key = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key in {"", "pending", "none"}:
        return ""
    if key in INTERVIEW_RESULT_VALUES:
        return key
    if key in {"awaiting_result", "awaiting", "awaited", "waiting", "result_awaited"}:
        return "awaiting_result"
    if key in {"next_round", "nextround", "next", "proceed", "shortlisted"}:
        return "next_round"
    if key in {"selected", "select", "offer", "offered", "hired"}:
        return "selected"
    if key in {"rejected", "reject", "not_selected", "declined"}:
        return "rejected"
    raise ValueError(
        "Interview result must be one of: awaiting_result, next_round, "
        "selected, rejected"
    )


def normalise_interview_attendance_status(
    raw: str | None,
    *,
    legacy_attended: bool | None = None,
) -> str:
    key = (raw or "").strip().lower()
    if key in {"pending", ""}:
        return ""
    if key == "canceled":
        key = "cancelled"
    if key == "reschedule":
        key = "rescheduled"
    if key in INTERVIEW_ATTENDANCE_STATUSES:
        return key
    if legacy_attended is True:
        return "attended"
    return ""


def row_interview_attendance_status(row: dict) -> str:
    stored = (row.get("interview_attendance_status") or "").strip().lower()
    if stored == "canceled":
        stored = "cancelled"
    if stored == "reschedule":
        stored = "rescheduled"
    if stored in INTERVIEW_ATTENDANCE_STATUSES:
        return stored
    if _coerce_bool(row.get("interview_attended")):
        return "attended"
    return ""


#: An interview that will not be sat at this time. The row keeps its date and
#: time as the record of what was booked, and the hour is free again.
#:
#: `rescheduled` used to be left out, because a booking moved to its new time
#: in place kept that marker and was still the live interview. A move no longer
#: keeps it -- `update_interview_slot` carries it into the row's own history --
#: so a row that carries it describes a sitting that is off, which is what an
#: operator means by it; production held no row that had kept it through a
#: move. Left standing, a sitting marked Rescheduled in Daily Ops stayed in
#: Confirmed slots, held its hour against new bookings and kept Mail Alerts
#: reading "Booked" -- on 21 Sep a 15:00 sitting whose replacement at 16:45 was
#: already booked and attended. A booking that is moved stands at its new time.
#: Mail about the interview still reaches the row: see `_confirmed_slots` in
#: services/interview_auto_booking.py.
ENDED_INTERVIEW_STATUSES = frozenset({"cancelled", "rescheduled", RELEASED_FOR_RESCHEDULE_STATUS})

#: The outcomes of a sitting that took place: who was there is recorded with
#: them, and none can be logged before the interview date.
SITTING_OUTCOME_STATUSES = frozenset({"attended", "not_attended", TECHNICAL_ISSUE_STATUS})


def slot_still_stands(row: dict) -> bool:
    """True when this row holds an interview that is still on.

    `slot_confirmed` alone stopped answering that when cancelling from Daily
    Ops began leaving the schedule in place -- on purpose, so a cancelled
    interview keeps its own history. Every reader that means "this hour is
    taken" or "this is the booking that mail is about" has to ask this instead;
    `candidate_has_confirmed_slot` still answers the different question of
    whether the row already holds a booking of its own, which is what the
    payment and slot-clone paths need.
    """
    if not _coerce_bool(row.get("slot_confirmed")):
        return False
    if row_interview_attendance_status(row) in ENDED_INTERVIEW_STATUSES:
        return False
    if _clean_str(row.get("superseded_by_booking_id")) or _clean_str(row.get("duplicate_of_booking_id")):
        return False
    if len(_clean_str(row.get("date"))[:10]) != 10:
        return False
    return bool(_clean_str(row.get("time")))


def mark_slot_superseded(candidate_id: str, *, by_booking_id: str, at: str | None = None) -> dict | None:
    """Point a given-up booking at the one that replaced it.

    The old row keeps everything it had -- its date, its time, its notes, its
    attendance marker -- and stops holding the hour. The first replacement
    wins: a later booking does not rewrite which one took its place.
    """
    cid, replacement = _clean_str(candidate_id), _clean_str(by_booking_id)
    if not cid or not replacement or cid == replacement:
        return None
    data = _load()
    rows = data.get("candidates") or []
    for index, raw in enumerate(rows):
        if str(raw.get("id")) != cid or _clean_str(raw.get("superseded_by_booking_id")):
            continue
        row = dict(raw)
        row["superseded_by_booking_id"] = replacement
        row["superseded_at"] = _clean_str(at) or _now_iso()
        row["updated_at"] = _now_iso()
        rows[index] = row
        data["candidates"] = rows
        _save(data)
        return _with_computed(row)
    return None


def release_slot_for_reschedule(candidate_id: str, *, by: str = "", remark: str = "") -> dict | None:
    """Give up the hour without pretending a replacement exists yet.

    Between "the panel cancelled" and "the new invitation arrived" the roster
    had nothing honest to say: leaving the row confirmed held an hour nobody
    would sit, and cancelling it read as an interview that is not happening.
    """
    return set_interview_attendance(
        candidate_id,
        status=RELEASED_FOR_RESCHEDULE_STATUS,
        remark=remark,
        by=by or "system",
    )


def _interview_attendance_counts(rows: list[dict]) -> dict[str, int]:
    """One counter per stored status, plus Pending for the rows carrying none.

    Counted by iterating INTERVIEW_ATTENDANCE_STATUSES rather than naming four
    of them in an if/elif chain. The chain left `re_service` out, and Pending
    was derived by subtracting the four it did name -- so every Re-Service row
    was reported as Pending, on all five surfaces that call this. A status
    added to the set now gets its own counter instead of quietly landing in
    Pending.
    """
    counted = {status: 0 for status in INTERVIEW_ATTENDANCE_STATUSES}
    for row in rows:
        status = row_interview_attendance_status(row)
        if status in counted:
            counted[status] += 1
    return {
        f"{status}_count": total for status, total in counted.items()
    } | {
        # Pending is the absence of a stored status, never a stored value.
        "pending_count": max(0, len(rows) - sum(counted.values())),
    }


def row_interview_attendee(row: dict) -> str:
    explicit = (row.get("interview_attendee") or "").strip()
    if candidate_defaults_to_tool_attendee(row.get("name") or ""):
        return "Tool"
    if explicit:
        try:
            return normalise_interview_attendee_name(explicit)
        except ValueError:
            # Older imports accidentally copied the referrer into this field.
            # A referrer is never an interview attendee.
            pass
    # The registry's default attendee supports for every non-Tool interview.
    return infer_interview_attendee(row.get("technology") or "", row.get("name") or "")


def repair_invalid_interview_attendees() -> int:
    """Replace legacy referrer values in the attendee field with the default."""
    data = _load()
    rows = data.get("candidates") or []
    changed = 0
    for index, raw in enumerate(rows):
        if not _coerce_bool(raw.get("slot_confirmed")):
            continue
        expected = infer_interview_attendee(raw.get("technology") or "", raw.get("name") or "")
        current = _clean_str(raw.get("interview_attendee"))
        try:
            valid = normalise_interview_attendee_name(current) if current else ""
        except ValueError:
            valid = ""
        if valid == expected:
            continue
        row = dict(raw)
        row["interview_attendee"] = expected
        row["updated_at"] = _now_iso()
        rows[index] = row
        changed += 1
    if changed:
        data["candidates"] = rows
        _save(data)
    return changed


def _is_interview_attender_reference(reference: str | None) -> bool:
    key = (reference or "").strip().lower()
    return key in {person.lower() for person in _people.get().values["interview_attendee_staff"]}


def _technology_key(tech: str) -> str:
    return canonical_technology(tech).lower()


def _new_id() -> str:
    return uuid.uuid4().hex[:10]


def _empty() -> dict:
    return {"candidates": [], "updated_at": None, "_snapshot_versions": {}}


def _snapshot_versions(rows: list[dict]) -> dict[str, str]:
    return {
        str(row.get("id")): str(row.get("_store_updated_at") or "")
        for row in rows
        if isinstance(row, dict) and row.get("id")
    }


def _merge_candidate_snapshot(
    current_rows: list[dict],
    desired_rows: list[dict],
    versions: dict[str, str],
    *,
    save_at: str,
) -> list[dict]:
    """Merge one stale-capable snapshot without losing concurrent row writes."""
    desired_by_id = {
        str(row.get("id")): row
        for row in desired_rows
        if isinstance(row, dict) and row.get("id")
    }
    current_ids: set[str] = set()
    merged: list[dict] = []
    for current in current_rows:
        cid = str(current.get("id") or "")
        if not cid:
            merged.append(current)
            continue
        current_ids.add(cid)
        expected = versions.get(cid)
        current_version = str(current.get("_store_updated_at") or "")
        desired = desired_by_id.get(cid)
        if desired is None:
            if expected is not None and current_version == expected:
                continue
            merged.append(current)
            continue
        if expected is not None and current_version == expected:
            replacement = dict(desired)
            replacement["_store_updated_at"] = save_at
            merged.append(replacement)
        else:
            merged.append(current)
    for cid, desired in desired_by_id.items():
        if cid in current_ids:
            continue
        if cid in versions:
            continue
        replacement = dict(desired)
        replacement["_store_updated_at"] = save_at
        merged.append(replacement)
    return merged


def _load(*, force: bool = False) -> dict:
    global _load_cache, _load_cache_at
    import time

    now = time.monotonic()
    if (
        not force
        and _load_cache is not None
        and (now - _load_cache_at) < _LOAD_CACHE_TTL
    ):
        return _load_cache

    from core.db.connection import use_postgres

    if use_postgres():
        from core.db.candidates_pg import pg_load as pg_candidates_load
        data = pg_candidates_load()
        if not data.get("candidates"):
            data = _empty()
        else:
            data.setdefault("updated_at", None)
    else:
        with _lock:
            if not os.path.exists(_FILE):
                data = _empty()
            else:
                try:
                    with open(_FILE, encoding="utf-8") as f:
                        data = json.load(f)
                    if not isinstance(data, dict):
                        data = _empty()
                    else:
                        data.setdefault("candidates", [])
                        data.setdefault("updated_at", None)
                except (OSError, json.JSONDecodeError):
                    data = _empty()

    data["_snapshot_versions"] = _snapshot_versions(list(data.get("candidates") or []))
    _load_cache = data
    _load_cache_at = now
    return data


def _save(data: dict) -> None:
    global _load_cache, _load_cache_at
    _load_cache = None
    _load_cache_at = 0.0

    from core.db.connection import use_postgres

    if use_postgres():
        from core.db.candidates_pg import pg_save as pg_candidates_save
        data = dict(data)
        data["updated_at"] = _now_iso()
        pg_candidates_save(data)
        return
    os.makedirs(os.path.dirname(_FILE), exist_ok=True)
    save_at = _now_iso()
    desired_rows = list(data.get("candidates") or [])
    versions = dict(data.get("_snapshot_versions") or {})
    with _lock:
        current = _empty()
        if os.path.exists(_FILE):
            try:
                with open(_FILE, encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    current = loaded
            except (OSError, json.JSONDecodeError):
                current = _empty()
        stored = {
            key: value
            for key, value in data.items()
            if key not in {"candidates", "_snapshot_versions"}
        }
        stored["candidates"] = _merge_candidate_snapshot(
            list(current.get("candidates") or []),
            desired_rows,
            versions,
            save_at=save_at,
        )
        stored["updated_at"] = save_at
        tmp = _FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(stored, f, ensure_ascii=False, indent=2)
        os.replace(tmp, _FILE)


# The fields that *are* the booking. Nothing that merely annotates a row —
# evidence pointers, provenance markers — may carry its own copy of these,
# because an older copy written back over a confirmed slot silently un-books
# the interview.
BOOKING_SLOT_FIELDS = ("date", "time", "time_end", "slot_confirmed", "slot_confirmed_at")

_ROW_PATCH_ATTEMPTS = 3


def _patch_row_fields(cid: str, fields) -> dict | None:
    """Persist a few keys on one row without rewriting the rest of the store.

    `fields` is a dict, or a callable taking the freshly-read row and returning
    one — use the callable form for read-modify-write changes such as appending
    to a list, so a retry recomputes against the row as it now stands instead of
    re-applying a change built from a row that has since moved on.

    This replaces a whole-list `_load()` -> mutate -> `_save(data)` pattern. That
    pattern wrote every row from one in-memory snapshot back to storage, so a
    snapshot taken before a booking landed carried the pre-booking values of
    `date`/`time`/`time_end`/`slot_confirmed` back over the row that had just
    been booked — and for a row created *after* the snapshot, the whole-store
    save took the insert branch and dropped the update entirely.

    Reading fresh, writing a snapshot that contains only the target row, and
    re-reading to confirm keeps the write to the one row and the few keys
    actually being changed. A version clash means someone else committed in
    between; retrying re-reads their result rather than overwriting it.
    """
    target = _clean_str(cid)
    if not target or not fields:
        return None
    for _attempt in range(_ROW_PATCH_ATTEMPTS):
        data = _load(force=True)
        current = next(
            (
                r for r in (data.get("candidates") or [])
                if isinstance(r, dict) and str(r.get("id") or "") == target
            ),
            None,
        )
        if current is None:
            return None
        resolved = fields(current) if callable(fields) else fields
        banned = sorted(set(resolved) & set(BOOKING_SLOT_FIELDS))
        if banned:
            raise ValueError(
                f"Booking fields {banned} cannot be changed through a targeted row patch."
            )
        updated = dict(current)
        updated.update(resolved)
        updated["updated_at"] = _now_iso()
        # A single-row desired list with a single-row version map. The merge in
        # `_save`/`pg_save` then has nothing else it *could* rewrite, and its
        # deletion pass — which only visits ids in the version map — has nothing
        # it could delete.
        versions = dict(data.get("_snapshot_versions") or {})
        _save({
            "candidates": [updated],
            "_snapshot_versions": {target: versions.get(target, "")},
        })
        stored = next(
            (
                r for r in (_load(force=True).get("candidates") or [])
                if isinstance(r, dict) and str(r.get("id") or "") == target
            ),
            None,
        )
        if stored is None:
            return None
        if all(stored.get(key) == value for key, value in resolved.items()):
            return _with_computed(stored)
    return None


def _coerce_payment(value) -> int:
    """Accept '5000', '₹5,000', '₹5,000.00', 5000, 5000.5 — normalise to int rupees."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip().replace("₹", "").replace(",", "").replace(" ", "")
    if not s or s.lower() in {"xx.xx", "nan", "-"}:
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def _clean_str(value, *, default: str = "") -> str:
    if value is None:
        return default
    s = str(value).strip()
    return s or default


_ALIAS_CACHE: dict[str, str] | None = None
_ALIAS_BUILD_LOCK = RLock()
_ALIAS_BUILDING = False


def _reference_alias_map() -> dict[str, str]:
    """alias key -> canonical key, from the referrer registry.

    The registry already records that "SURNAME REFERRER TWO" is an alias of
    "Referrer Two" and that the payment account under that holder name belongs
    to referrer-two. Nothing consumed it: reference buckets were built from
    the raw string, so a recovery recorded against the account-holder name
    became a second handler with its own opening balance.

    Cached because this runs once per row; call reload_reference_aliases()
    after the registry changes.

    Built once, never re-entered. Listing the referrers reads every candidate
    row, and each row's computed fields ask for this map again: unguarded,
    every one of those calls started a build of its own -- 124 deep and 27,026
    row computations for a single list, about four seconds with the only API
    worker frozen, on the first Daily Ops load after each deploy. The aliases
    come from the registry's own rows, not from the candidate-derived names
    that cause the re-entry, so a call made during the build gets the raw-key
    fallback and the finished map is unchanged.
    """
    global _ALIAS_CACHE, _ALIAS_BUILDING
    cached = _ALIAS_CACHE
    if cached is not None:
        return cached
    with _ALIAS_BUILD_LOCK:
        if _ALIAS_CACHE is not None:
            return _ALIAS_CACHE
        if _ALIAS_BUILDING:
            return {}
        _ALIAS_BUILDING = True
        mapping: dict[str, str] = {}
        try:
            from features import referrer_registry as _rr

            for row in _rr.list_referrers(include_inactive=True):
                canonical = str(row.get("name") or "").strip().lower()
                if not canonical:
                    continue
                for alias in row.get("aliases") or []:
                    key = str(alias or "").strip().lower()
                    if key and key != canonical:
                        mapping[key] = canonical
        except Exception:
            # Registry unavailable — fall back to raw keys, exactly as before.
            mapping = {}
        finally:
            _ALIAS_BUILDING = False
        _ALIAS_CACHE = mapping
        return mapping


def reload_reference_aliases() -> None:
    """Drop the cached alias map after the referrer registry is written."""
    global _ALIAS_CACHE
    _ALIAS_CACHE = None


def _reference_key(ref: str) -> str:
    """Case-insensitive bucket key for handler / reference names.

    Aliases resolve to their canonical handler so one person cannot appear as
    two rows. Names with no alias entry are unchanged.
    """
    key = (ref or "").strip().lower()
    if not key:
        return "unknown"
    return _reference_alias_map().get(key, key)


def _reference_matches_scope(ref: str, scope_key: str | None) -> bool:
    if not scope_key:
        return True
    return _reference_key(ref) == scope_key


def _payout_excluded_handler(ref: str) -> bool:
    """Owner/admin accounts — excluded from handler payout totals and recovery UI."""
    return _reference_key(ref) in handler_payout_excluded_reference_keys()


def _canonical_reference_name(ref: str) -> str:
    """Normalize spelling for display — 'REFERRER TWO' → 'Referrer Two'.

    An alias resolves to the registry's name for that referrer, so the merged
    row is labelled with the canonical handler rather than whichever spelling
    happened to be typed first.
    """
    s = " ".join((ref or "").split()).strip()
    if not s:
        return ""
    if s.lower() == "unknown":
        return "Unknown"
    canonical = _reference_alias_map().get(s.lower())
    if canonical:
        return canonical.title()
    return s.title()


def _prefer_reference_display(existing: str, new: str) -> str:
    """When the same handler was typed two ways, pick the nicer label."""
    a = (existing or "").strip()
    b = (new or "").strip()
    if not a:
        return _canonical_reference_name(b)
    if not b:
        return a
    if _reference_key(a) != _reference_key(b):
        return a
    a_caps = a == a.upper() and any(c.isalpha() for c in a)
    b_caps = b == b.upper() and any(c.isalpha() for c in b)
    if a_caps and not b_caps:
        return b
    if b_caps and not a_caps:
        return a
    return _canonical_reference_name(a)


def reference_dropdown_names(rows: list[dict] | None = None) -> list[str]:
    """Sorted referrer names for add/edit candidate Reference field.

    Referrers who are inactive as of the current month are excluded: new work
    cannot be assigned to someone who has departed. Historical candidates that
    still carry their name are untouched — this only governs the pick-list for
    NEW/active work.
    """
    if rows is None:
        rows = list_candidates()
    by_key: dict[str, str] = {}
    for preset in handler_reference_presets():
        name = _canonical_reference_name(preset)
        if name:
            by_key[_reference_key(name)] = name
    for row in rows:
        ref_raw = (row.get("reference") or "").strip()
        if not ref_raw or ref_raw.lower() == "unknown":
            continue
        name = _canonical_reference_name(ref_raw)
        key = _reference_key(name)
        by_key[key] = _prefer_reference_display(by_key.get(key, name), ref_raw)
    index, current_month = _lifecycle_index()
    return sorted(
        (
            name for name in by_key.values()
            if _reference_active_now(name, index=index, current_month=current_month)
        ),
        key=lambda x: x.lower(),
    )


def _lifecycle_index():
    """Materialized referrer lifecycle index (normalized name -> fields).

    Reads only persisted registry rows, so it never re-enters the referrer
    registry's dynamic-name path (which calls back into
    ``reference_dropdown_names``). Returns {} on any failure — meaning no
    referrer is treated as inactive, so the filter can only ever hide referrers
    an admin has explicitly retired.
    """
    try:
        from features import referrer_registry as _rr

        return _rr.materialized_lifecycle_index(), _rr._current_month()
    except Exception:
        return {}, ""


def _reference_active_now(reference: str, month: str | None = None, *, index=None, current_month=None) -> bool:
    """Whether a candidate ``reference`` name is active for a current/active view.

    Month-granular: a referrer marked INACTIVE effective month M is active for
    every month strictly before M and inactive from M onward. ``month`` None
    means the current context (resolved to the current IST month). Unknown names
    default to active. ``index``/``current_month`` may be supplied to avoid
    re-reading the registry inside a loop.
    """
    key = " ".join(str(reference or "").strip().lower().split())
    if not key or key == "unknown":
        return True
    if index is None:
        index, current_month = _lifecycle_index()
    fields = index.get(key)
    if not fields:
        return True
    if str(fields.get("lifecycle_status") or "ACTIVE").upper() != "INACTIVE":
        return True
    target = (month or current_month or "")[:7]
    effective = str(fields.get("inactive_effective_month") or "0000-00")
    # Active for months strictly before the effective inactive month.
    return bool(target) and target < effective


def _coerce_bool(value) -> bool:
    """Accept True/False, 1/0, '1', 'true', 'yes', 'on', 'consultancy'."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    s = str(value).strip().lower()
    return s in ("1", "true", "yes", "on", "y", "t", "consultancy")


# ── Schema normalisation ────────────────────────────────────────────────────

_ALLOWED_FIELDS = {
    "re_service_eligible", "re_service_consumed", "re_service_booking",
    "re_service_grant_row_id",
    "name", "stage", "technology", "task", "phone", "email", "reference",
    "consultancy", "bgv_certificates", "ctc_percentage",
    # Placement fee (owner, 4 Dec): an admin's yearly CTC and the money
    # received against % on CTC. Kept apart from `payment`; see placement_fee.py.
    "placement_ctc", "placement_fee_received",
    "payment", "expected_payment", "follow_up",
    "date", "logged_date", "time", "time_end", "expenses", "notes",
    # Auto-stamped when a profile is marked completed; patchable so an operator
    # can correct a closure that was recorded on the wrong day.
    "closure_date",
    "telegram_slot", "telegram_user_id",
    "service_type", "interview_scope",
    "slot_confirmed",
    "slots_group_posted",
    "interview_attendee",
    "interview_round",
    "interview_company", "interview_role", "interview_source_thread_id",
    "interview_source_message_id", "interview_source_timezone",
    # The calendar event a slot came from. An organiser who moves the meeting
    # re-sends the same UID with a higher SEQUENCE, and these are what let a
    # revision find the booking it supersedes instead of creating a second one.
    "interview_calendar_uid", "interview_calendar_sequence",
    "interview_booking_source",
    # An assessment holds a slot like an interview and must stay distinguishable
    # on the roster, and its key is what makes a reminder find the booking the
    # invitation made instead of adding a second one.
    "booking_type", "assessment_key",
    "booking_idempotency_key",
    "previousBookingId", "reusedPaymentId", "paymentReusedByBookingId",
    "purpose",
}


def minimum_payment_for_slot(row: dict) -> int:
    """Rupee threshold before slot_confirmed is allowed (owner + money rule)."""
    if is_free_service_candidate(row.get("name") or ""):
        return 0
    service_type = _normalise_service_type(row.get("service_type"), row)
    consultancy = bool(row.get("consultancy", False))
    expected = effective_expected_payment(row)
    if service_type == "round_wise":
        return expected
    return min(PROFILE_SERVICE_SLOT_MIN_PAYMENT, expected)


def slot_confirm_block_reason(row: dict) -> str | None:
    """None if slot_confirmed may be set; else human-readable blocker."""
    if not _coerce_bool(row.get("slots_group_posted")):
        return (
            "Confirm the slot screenshot was posted in the Interview slots "
            "WhatsApp group first."
        )
    ref = (row.get("reference") or "").strip()
    if not ref or ref.lower() == "unknown":
        return "Assign an owner (reference) before confirming the interview slot."
    if _normalise_service_type(row.get("service_type"), row) == "round_wise":
        received = int(row.get("payment") or 0)
        need = minimum_payment_for_slot(row)
        if received < need:
            return (
                f"Record at least ₹{need:,} received before confirming the slot "
                f"(currently ₹{received:,})."
            )
    elif not is_free_service_candidate(row.get("name") or ""):
        # Profile service: the first interview may be confirmed with the balance
        # pending; a later one only once it is cleared. This used to ask for
        # Rs 10,000 before any slot, the first included.
        owed = row.get("balance_due")
        if owed is None:
            owed = max(0, effective_expected_payment(row) - int(row.get("payment") or 0))
        lock = booking_payment_lock(row.get("name") or "", due=int(owed or 0))
        if lock["blocked"]:
            return lock["message"]
    if not (row.get("date") or "").strip():
        return "Set the interview date before confirming the slot."
    return None


def can_confirm_slot(row: dict) -> bool:
    return slot_confirm_block_reason(row) is None


def _normalise_service_type(raw, base: dict | None = None) -> str:
    val = _clean_str(raw if raw is not None else (base or {}).get("service_type", "profile_service")).lower()
    return val if val in VALID_SERVICE_TYPES else "profile_service"


def _placement_amount(raw, *, allow_zero: bool = False) -> int | str:
    """A whole-rupee placement figure, or "" when none was given.

    Commas and a ₹ sign are accepted ("12,00,000"). A negative, a non-number,
    or zero where zero means nothing all store as "" rather than a guess.
    """
    if raw is None or isinstance(raw, bool):
        return ""
    text = str(raw).strip().replace(",", "").replace("₹", "").strip()
    if not text:
        return ""
    try:
        value = float(text)
    except ValueError:
        raise ValueError("Placement amounts must be a number of rupees.")
    if value < 0 or (value == 0 and not allow_zero):
        raise ValueError("Placement amounts must be more than zero.")
    return int(round(value))


def validate_profile_ctc_percentage(record: dict, *, existing: dict | None = None) -> float | str:
    """Validate and normalize the mandatory profile-service CTC percentage."""
    base = existing or {}
    service_type = _normalise_service_type(record.get("service_type"), base)
    if service_type != "profile_service":
        return ""
    raw = record.get("ctc_percentage", base.get("ctc_percentage", ""))
    stage = _clean_str(record.get("stage", base.get("stage", ""))).lower().replace(" ", "_")
    if stage == "dropped":
        # Dropped candidates are historical closures. Preserve a valid existing
        # percentage when available, but never block closure on this field.
        for optional_raw in (raw, base.get("ctc_percentage", "")):
            try:
                optional_value = float(optional_raw)
            except (TypeError, ValueError):
                continue
            if 0 < optional_value <= 100:
                return int(optional_value) if optional_value.is_integer() else optional_value
        return ""
    if raw is None or str(raw).strip() == "":
        raise ValueError("% on CTC is required for profile-service candidates.")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("% on CTC must be a valid number.") from exc
    if value <= 0 or value > 100:
        raise ValueError("% on CTC must be greater than 0 and not more than 100.")
    return int(value) if value.is_integer() else value


def _normalise_purpose(raw, base: dict | None = None) -> str:
    val = _clean_str(raw if raw is not None else (base or {}).get("purpose", "")).lower().replace(" ", "_")
    if val in VALID_PURPOSES:
        return val
    if "work" in val:
        return "work_support"
    if "experience" in val or "doc" in val:
        return "experience_docs"
    if "interview" in val:
        return "interview_support"
    return "interview_support"


def _normalise_interview_scope(raw, base: dict | None = None) -> str:
    val = _clean_str(
        raw if raw is not None else (base or {}).get("interview_scope", "external"),
    ).lower().replace("-", "_").replace(" ", "_")
    internal_aliases = {
        "non_domestic", "nondomestic", "internal", "international",
        "abroad", "usa", "us", "india_abroad",
    }
    external_aliases = {
        "domestic", "india", "external", "regular", "round",
    }
    if val in internal_aliases:
        return "internal"
    if val in external_aliases:
        return "external"
    return val if val in VALID_INTERVIEW_SCOPES else "external"


def normalise_interview_round(raw) -> str:
    """Canonical interview round label (L1, L2, …) as stored or read.

    A retired round (L3) still reads as itself, so history keeps it; use
    bookable_interview_round for anything being set now.
    """
    val = _clean_str(raw)
    if not val:
        return ""
    compact = re.sub(r"\s+", "", val).upper()
    if compact in _KNOWN_INTERVIEW_ROUNDS:
        return compact
    # A round number must be the whole supplied label (apart from a supported
    # interview-round prefix). Searching anywhere in the text turns unrelated
    # identifiers (for example, "Candidate ID: 123") into L1 and silently
    # changes booking metadata.
    m_num = re.fullmatch(r"(?:(?:TECHNICAL|INTERVIEW)?(?:ROUND|R|L)?)(\d)", compact)
    if m_num:
        label = f"L{m_num.group(1)}"
        if label in _KNOWN_INTERVIEW_ROUNDS:
            return label
    title = val.title()
    if title in _KNOWN_INTERVIEW_ROUNDS:
        return title
    return ""


def bookable_interview_round(raw) -> str:
    """The round a booking or edit may set now: as normalise_interview_round,
    but a retired round (L3, owner 24 Nov) is "" -- not set, never guessed."""
    label = normalise_interview_round(raw)
    return "" if label in RETIRED_INTERVIEW_ROUNDS else label


def _patched_interview_round(record: dict, base: dict) -> str:
    """The round a save leaves on the row. A retired round (L3) is kept where
    the row already holds it, and never written onto a row that does not."""
    current = normalise_interview_round(base.get("interview_round", ""))
    if "interview_round" not in record:
        return current
    label = normalise_interview_round(record.get("interview_round"))
    if label in RETIRED_INTERVIEW_ROUNDS and label != current:
        return current
    return label


def _normalise(record: dict, *, existing: dict | None = None) -> dict:
    """Turn whatever the UI sent into a clean row, preserving existing
    timestamps when patching."""
    base = dict(existing) if existing else {}

    # `consultancy` flips the default baseline: True → ₹15k, False → ₹20k.
    # Stored as a clean bool so the UI doesn't have to guess from strings.
    consultancy = _coerce_bool(record.get("consultancy", base.get("consultancy", False)))
    bgv_certificates = _coerce_bool(record.get("bgv_certificates", base.get("bgv_certificates", False)))
    service_type = _normalise_service_type(record.get("service_type"), base)
    interview_scope = _normalise_interview_scope(record.get("interview_scope"), base)
    if service_type == "round_wise":
        consultancy = False
    ctc_raw = record.get("ctc_percentage", base.get("ctc_percentage", ""))
    try:
        ctc_percentage = float(ctc_raw) if str(ctc_raw).strip() else ""
        if isinstance(ctc_percentage, float) and ctc_percentage.is_integer():
            ctc_percentage = int(ctc_percentage)
    except (TypeError, ValueError):
        ctc_percentage = ""
    if service_type != "profile_service":
        ctc_percentage = ""
    placement_ctc = _placement_amount(record.get("placement_ctc", base.get("placement_ctc", "")))
    placement_fee_received = _placement_amount(
        record.get("placement_fee_received", base.get("placement_fee_received", "")),
        allow_zero=True,
    )
    if service_type != "profile_service":
        placement_ctc = ""
        placement_fee_received = ""

    default_for_channel = baseline_for_service(
        service_type,
        consultancy=consultancy,
        interview_scope=interview_scope,
        bgv_certificates=bgv_certificates,
    )
    exp_raw = record.get("expected_payment",
                         base.get("expected_payment", default_for_channel))
    expected = _coerce_payment(exp_raw)
    if expected <= 0:
        expected = default_for_channel
    elif service_type == "profile_service" and "consultancy" in record:
        # The channel was stated. If the amount is exactly the *other* channel's
        # standard price -- with the BGV add-on counted the same way -- it is a
        # stale default, not an agreed charge, and follows the channel:
        #   Direct (consultancy off)      -> 20,000   (+30,000 with BGV)
        #   Consultancy (consultancy on)  -> 15,000   (+30,000 with BGV)
        # Anything else is a figure someone agreed and is left alone.
        other_channel_default = baseline_for_service(
            service_type,
            consultancy=not consultancy,
            interview_scope=interview_scope,
            bgv_certificates=bgv_certificates,
        )
        if expected == other_channel_default:
            expected = default_for_channel

    # `proofs` is intentionally NOT in _ALLOWED_FIELDS — it's only mutated
    # through add_proof / delete_proof so screenshots can't be wiped by a
    # plain PATCH on the candidate record.
    out = {
        "id":               base.get("id") or _new_id(),
        "name":             canonical_candidate_name(
            _clean_str(record.get("name", base.get("name")))
        ),
        "stage":            _clean_str(record.get("stage", base.get("stage", "in_progress"))).lower().replace(" ", "_"),
        "technology":       canonical_technology(
            _clean_str(record.get("technology", base.get("technology")))
        ),
        "task":             _clean_str(record.get("task", base.get("task", "not_started"))).lower().replace(" ", "_"),
        "phone":            _clean_str(record.get("phone", base.get("phone"))),
        "email":            _clean_str(record.get("email", base.get("email"))).lower(),
        "reference":        _canonical_reference_name(
            _clean_str(record.get("reference", base.get("reference")))
        ),
        "consultancy":      consultancy,
        "bgv_certificates": bgv_certificates,
        "ctc_percentage":   ctc_percentage,
        "placement_ctc":    placement_ctc,
        "placement_fee_received": placement_fee_received,
        "service_type":     service_type,
        "interview_scope":  interview_scope if service_type == "round_wise" else "",
        "payment":          _coerce_payment(record.get("payment", base.get("payment"))),
        "expected_payment": expected,
        "follow_up":        _clean_str(record.get("follow_up", base.get("follow_up"))),
        "purpose":          _normalise_purpose(record.get("purpose"), base),
        "date":             _clean_str(record.get("date", base.get("date"))),
        "logged_date":      _clean_str(record.get("logged_date", base.get("logged_date"))),
        "time":             normalise_interview_clock(record.get("time", base.get("time"))),
        "time_end":         normalise_interview_clock(record.get("time_end", base.get("time_end"))),
        "expenses":         _clean_str(record.get("expenses", base.get("expenses"))),
        "notes":            sanitize_candidate_notes(_clean_str(record.get("notes", base.get("notes")))),
        "interview_attendee": _canonical_reference_name(
            _clean_str(record.get("interview_attendee", base.get("interview_attendee")))
        ),
        "interview_round":  _patched_interview_round(record, base),
        "interview_company": _clean_str(record.get("interview_company", base.get("interview_company"))),
        "interview_role": _clean_str(record.get("interview_role", base.get("interview_role"))),
        "interview_source_thread_id": _clean_str(record.get("interview_source_thread_id", base.get("interview_source_thread_id"))),
        "interview_source_message_id": _clean_str(record.get("interview_source_message_id", base.get("interview_source_message_id"))),
        "interview_source_timezone": _clean_str(record.get("interview_source_timezone", base.get("interview_source_timezone"))),
        "interview_calendar_uid": _clean_str(record.get("interview_calendar_uid", base.get("interview_calendar_uid"))),
        "interview_calendar_sequence": _clean_str(record.get("interview_calendar_sequence", base.get("interview_calendar_sequence"))),
        "interview_booking_source": _clean_str(record.get("interview_booking_source", base.get("interview_booking_source"))).lower(),
        "booking_type": _clean_str(record.get("booking_type", base.get("booking_type"))) or "Interview",
        "assessment_key": _clean_str(record.get("assessment_key", base.get("assessment_key"))),
        "booking_idempotency_key": _clean_str(
            record.get("booking_idempotency_key", base.get("booking_idempotency_key"))
        ),
        "previousBookingId": _clean_str(
            record.get("previousBookingId", base.get("previousBookingId"))
        ),
        "reusedPaymentId": _clean_str(
            record.get("reusedPaymentId", base.get("reusedPaymentId"))
        ),
        "paymentReusedByBookingId": _clean_str(
            record.get("paymentReusedByBookingId", base.get("paymentReusedByBookingId"))
        ),
        # The booking that replaced this one, and when. Written by
        # `mark_slot_superseded`; kept here so a later edit cannot drop it.
        "superseded_by_booking_id": _clean_str(
            record.get("superseded_by_booking_id", base.get("superseded_by_booking_id"))
        ),
        "superseded_at": _clean_str(record.get("superseded_at", base.get("superseded_at"))),
        # One interview booked twice and reconciled (11 Dec 2026): the copy names
        # the booking it duplicated and is no interview of its own; the kept
        # booking lists what was merged into it. Written by
        # `reconcile_duplicate_booking`.
        "duplicate_of_booking_id": _clean_str(
            record.get("duplicate_of_booking_id", base.get("duplicate_of_booking_id"))
        ),
        "duplicate_reconciled_at": _clean_str(
            record.get("duplicate_reconciled_at", base.get("duplicate_reconciled_at"))
        ),
        "duplicate_reconciled_by": _clean_str(
            record.get("duplicate_reconciled_by", base.get("duplicate_reconciled_by"))
        ),
        "merged_duplicate_bookings": list(
            record.get("merged_duplicate_bookings", base.get("merged_duplicate_bookings")) or []
        ),
        # What the row held before it was moved: one entry per previous
        # sitting, so moving a slot in place loses no history.
        "interview_previous_sittings": list(
            record.get("interview_previous_sittings", base.get("interview_previous_sittings")) or []
        ),
        # Once a row's received total has been derived from adjudicated proofs,
        # it stays proof-controlled: later proof changes, including reductions
        # from a rejected proof, apply without a reconciliation prompt.
        "payment_proof_controlled": _coerce_bool(
            record.get(
                "payment_proof_controlled", base.get("payment_proof_controlled", False)
            )
        ),
        "re_service_eligible": _coerce_bool(
            record.get("re_service_eligible", base.get("re_service_eligible", False))
        ),
        "re_service_consumed": _coerce_bool(
            record.get("re_service_consumed", base.get("re_service_consumed", False))
        ),
        "re_service_booking": _coerce_bool(
            record.get("re_service_booking", base.get("re_service_booking", False))
        ),
        "re_service_grant_row_id": _clean_str(
            record.get("re_service_grant_row_id", base.get("re_service_grant_row_id"))
        ),
        "re_service_granted_at": _clean_str(
            record.get("re_service_granted_at", base.get("re_service_granted_at"))
        ),
        "re_service_granted_by": _clean_str(
            record.get("re_service_granted_by", base.get("re_service_granted_by"))
        ),
        "re_service_consumed_at": _clean_str(
            record.get("re_service_consumed_at", base.get("re_service_consumed_at"))
        ),
        "re_service_consumed_booking_id": _clean_str(
            record.get(
                "re_service_consumed_booking_id",
                base.get("re_service_consumed_booking_id"),
            )
        ),
        "telegram_slot":    _clean_str(record.get("telegram_slot", base.get("telegram_slot"))),
        "telegram_user_id": int(record.get("telegram_user_id") or base.get("telegram_user_id") or 0) or None,
        "payment_proofs":   list(record.get("payment_proofs", base.get("payment_proofs")) or []),
        "slot_screenshot_proofs": list(record.get("slot_screenshot_proofs", base.get("slot_screenshot_proofs")) or []),
        # Pointer to the screenshot that evidences this booking. Deliberately
        # absent from _ALLOWED_FIELDS — like `proofs`, it is only ever moved by
        # the attachment path — but it must survive the rebuild here, or the
        # next edit of any kind silently drops the evidence link.
        "slot_screenshot_proof_id": _clean_str(
            record.get("slot_screenshot_proof_id", base.get("slot_screenshot_proof_id"))
        ),
        "profile_photo":    record.get("profile_photo", base.get("profile_photo")) if isinstance(record.get("profile_photo", base.get("profile_photo")), dict) else None,
        "attachment_review_queue": list(record.get("attachment_review_queue", base.get("attachment_review_queue")) or []),
        "attachment_schema_version": int(base.get("attachment_schema_version") or 2),
        "proofs":           list(base.get("proofs") or []),
        "resumes":          list(base.get("resumes") or []),
        "created_at":       base.get("created_at") or _now_iso(),
        "updated_at":       _now_iso(),
    }
    out["slots_group_posted"] = _coerce_bool(
        record.get("slots_group_posted", base.get("slots_group_posted", False))
    )
    want_confirm = _coerce_bool(record.get("slot_confirmed", base.get("slot_confirmed", False)))
    prev_confirm = _coerce_bool(base.get("slot_confirmed", False))
    out["slot_confirmed"] = want_confirm
    if want_confirm and not prev_confirm:
        out["slot_confirmed_at"] = _now_iso()
    elif want_confirm:
        out["slot_confirmed_at"] = base.get("slot_confirmed_at") or _now_iso()
    else:
        out["slot_confirmed"] = False
        out["slot_confirmed_at"] = ""
    out["interview_attendance_status"] = normalise_interview_attendance_status(
        base.get("interview_attendance_status"),
        legacy_attended=_coerce_bool(base.get("interview_attended", False)),
    )
    out["interview_attendance_remark"] = _clean_str(base.get("interview_attendance_remark"))
    out["interview_attended"] = out["interview_attendance_status"] == "attended"
    out["interview_attended_at"] = base.get("interview_attended_at") or ""
    out["interview_attended_by"] = _clean_str(base.get("interview_attended_by"))
    if out["stage"] not in VALID_STAGES:
        out["stage"] = "in_progress"
    if out["task"] not in VALID_TASKS:
        out["task"] = "not_started"
    # ── Closure date ──
    # The profile-closure complimentary is earned on the day a profile actually
    # closes, which can fall in a different month from the day the lead was
    # registered. Stamp the date when the stage becomes "completed" and keep it
    # stable across later edits; clear it if the profile reopens, so that a
    # re-closure records the date it really happened rather than the first one.
    was_completed = str((existing or {}).get("stage") or "").strip().lower() == "completed"
    supplied = _clean_str(record.get("closure_date"))[:10] if "closure_date" in record else ""
    recorded = _clean_str(base.get("closure_date"))[:10]
    if out["stage"] == "completed":
        if len(supplied) == 10:
            # An operator corrected the date; take it and re-stamp the audit time.
            out["closure_date"] = supplied
            out["closure_recorded_at"] = _now_iso()
        elif was_completed and len(recorded) == 10:
            out["closure_date"] = recorded
            out["closure_recorded_at"] = _clean_str(base.get("closure_recorded_at"))
        else:
            out["closure_date"] = _today_iso_date()
            out["closure_recorded_at"] = _now_iso()
    else:
        out["closure_date"] = ""
        out["closure_recorded_at"] = ""
    logged = (out.get("logged_date") or "").strip()[:10]
    day = (out.get("date") or "").strip()[:10]
    if len(logged) != 10 and len(day) == 10 and (not existing or "date" in record):
        out["logged_date"] = day
    return out


def _row_closure_month(row: dict) -> str:
    """Month a profile closed, for attributing closure complimentary amounts.

    Falls back to the registration month for rows closed before closure dates
    were recorded, so no historical figure moves when this is introduced.
    """
    closed = _clean_str(row.get("closure_date"))[:10]
    if len(closed) >= 7 and closed[4] == "-":
        return closed[:7]
    return _row_display_month(row)


def _row_lead_date(row: dict) -> str:
    """When the lead was logged — preserved when interview slots are assigned later."""
    logged = _clean_str(row.get("logged_date"))[:10]
    if len(logged) == 10:
        return logged
    return _clean_str(row.get("date"))[:10]


def interview_booking_source(row: dict) -> str:
    """Return the durable origin label used by Daily Ops.

    New bookings persist the source explicitly. Older AI-mail bookings are
    identified from the audit note written by the booking pipeline so existing
    roster rows receive the correct label without a data migration.
    """
    if not _coerce_bool(row.get("slot_confirmed")):
        return ""
    stored = _clean_str(row.get("interview_booking_source")).lower()
    if stored in {"ai_auto_booked", "candidate_booked"}:
        return stored
    note = _clean_str(row.get("notes")).lower()
    automatic_markers = (
        "automatically booked from validated interview email",
        "rescheduled from validated interview email",
    )
    if any(marker in note for marker in automatic_markers):
        return "ai_auto_booked"
    return "candidate_booked"


def _stored_row_slots(data: dict) -> dict[int, list]:
    return {id(r): [r, None] for r in data.get("candidates") or [] if isinstance(r, dict)}


def _with_computed(row: dict) -> dict:
    """Append derived fields (`balance_due`, `payment_status`) without
    persisting them. Keeps the storage format simple while giving the
    UI a single, server-computed source of truth.

    Inside one shared read a stored row is computed once: the stats card alone
    used to compute every row six times over. Each caller gets its own copy,
    so annotating one never shows up in another. Rows that are not the stored
    ones (a preview, a merged profile) are always computed fresh."""
    slots = _snapshot_memo("computed_rows", _stored_row_slots)
    if slots is not None:
        slot = slots.get(id(row))
        if slot is not None and slot[0] is row:
            if slot[1] is None:
                slot[1] = _compute_row(row)
            return dict(slot[1])
    return _compute_row(row)


def _compute_row(row: dict) -> dict:
    consultancy = bool(row.get("consultancy", False))
    service_type = _normalise_service_type(row.get("service_type"), row)
    interview_scope = _normalise_interview_scope(row.get("interview_scope"), row)
    fallback = baseline_for_service(
        service_type,
        consultancy=consultancy,
        interview_scope=interview_scope,
        bgv_certificates=_coerce_bool(row.get("bgv_certificates")),
    )
    expected = effective_expected_payment(row)
    # Verified payment proofs are what the candidate actually paid. The typed
    # figure is only a fallback for rows that predate proof capture, because
    # deriving those from an empty proof list would erase real money.
    attachments = partition_candidate_attachments(row)
    receipts = payment_receipts.receipt_summary(
        expected=expected,
        recorded=int(row.get("payment") or 0),
        proofs=attachments["payment_proofs"],
        proof_controlled=_coerce_bool(row.get("payment_proof_controlled")),
    )
    received = receipts["verified_received"]
    balance = receipts["outstanding"]
    if received <= 0:
        status = "unpaid"
    elif received >= expected:
        status = "paid"
    else:
        status = "partial"
    enriched = dict(row)
    enriched["interview_booking_source"] = interview_booking_source(row)
    enriched["consultancy"] = consultancy
    enriched["bgv_certificates"] = _coerce_bool(row.get("bgv_certificates"))
    enriched["service_type"] = service_type
    enriched["interview_scope"] = interview_scope if service_type == "round_wise" else ""
    enriched["expected_payment"] = expected
    enriched["prescribed_baseline"] = fallback
    enriched["balance_due"] = balance
    enriched["payment_status"] = status
    enriched["needs_followup"] = balance > 0
    enriched["closure_date"] = _clean_str(row.get("closure_date"))[:10]
    enriched["closure_month"] = _row_closure_month(row)
    # The one place the dashboard reads Selected from, on every candidate and
    # interview row; derived like balance_due, never written (_normalise keeps
    # only the stored fields).
    enriched["candidate_selected"] = candidate_is_selected(row)
    base_commission = referrer_commission_amount(row)
    referrer_bonus = referrer_complimentary_amount(row)
    admin_bonus = admin_complimentary_amount(row)
    enriched["base_handler_commission"] = base_commission
    # The payment-referral share, kept apart from any closure complimentary so
    # the editor can label one without absorbing the other.
    enriched["referral_commission"] = base_commission
    enriched["referral_percentage"] = HANDLER_COMMISSION_PCT
    enriched["referral_basis"] = referrer_commission_basis(row)
    allocation = payment_allocation_for(row)
    enriched["payment_allocation"] = allocation
    enriched["service_expected"] = allocation["service_expected"]
    enriched["service_received"] = allocation["service_received"]
    enriched["service_outstanding"] = allocation["service_outstanding"]
    enriched["bgv_expected"] = allocation["bgv_expected"]
    enriched["bgv_received"] = allocation["bgv_received"]
    enriched["bgv_outstanding"] = allocation["bgv_outstanding"]
    enriched["unallocated_excess"] = allocation["unallocated_excess"]
    enriched["needs_excess_review"] = allocation["needs_excess_review"]
    enriched["referrer_complimentary_amount"] = referrer_bonus
    enriched["admin_complimentary_amount"] = admin_bonus
    # Candidate rows are shown under their own referrer. The admin bonus is
    # itemised separately in the closure admin's earnings breakdown to avoid double count.
    enriched["handler_commission"] = base_commission + referrer_bonus
    enriched["total_handler_earnings"] = sum(handler_earning_allocations(row).values())
    commissionable_expected = max(0, expected - (BGV_CERTIFICATES_PAYMENT if enriched["bgv_certificates"] else 0))
    enriched["handler_commission_max"] = (
        (commissionable_expected * HANDLER_COMMISSION_PCT) // 100
    ) + referrer_bonus
    # BGV money is collected on a third party's behalf, so it is never company
    # revenue. Only the service part of what was received is.
    enriched["company_revenue"] = (
        payment_allocation_for(row)["service_received"]
        - enriched["total_handler_earnings"]
    )
    # The Received field is system-calculated whenever proof evidence exists, so
    # the UI can present it read-only and show the arithmetic behind it.
    enriched["payment"] = received
    enriched["recorded_payment"] = receipts["recorded_amount"]
    enriched["payment_is_proof_derived"] = receipts["proof_derived"]
    enriched["expected_minimum"] = receipts["expected_minimum"]
    enriched["verified_received"] = receipts["verified_received"]
    enriched["verified_proof_total"] = receipts["verified_proof_total"]
    enriched["verified_proof_count"] = receipts["verified_proof_count"]
    enriched["above_minimum"] = receipts["above_minimum"]
    enriched["payment_proof_status_counts"] = receipts["status_counts"]
    enriched["payment_unevidenced"] = receipts["unevidenced"]
    # Proof records exist but not one image survives: distinct from never having
    # uploaded anything, and the recorded amount is left exactly as it was.
    enriched["payment_proof_files_lost"] = bool(
        receipts["unevidenced"]
        and attachments["payment_proofs"]
        and not any(
            _proof_file_present(str(row.get("id") or ""), proof)
            for proof in attachments["payment_proofs"]
        )
    )
    enriched["payment_needs_reconciliation"] = receipts["needs_reconciliation"]
    enriched["payment_reconciliation_gap"] = receipts["reconciliation_gap"]
    payment_proofs = attachments["payment_proofs"]
    enriched.pop("proofs", None)
    enriched["payment_proofs"] = payment_proofs
    enriched["proof_count"] = len(payment_proofs)
    enriched["slot_screenshot_proofs"] = attachments["slot_screenshot_proofs"]
    enriched["profile_photo"] = attachments["profile_photo"]
    enriched["attachment_review_queue"] = attachments["attachment_review_queue"]
    enriched["attachment_schema_version"] = 2
    resumes = enriched.get("resumes") or []
    enriched["resumes"] = resumes
    _set_active_resume(enriched, [row], len(resumes))
    required_details = {
        "name": _clean_str(enriched.get("name")),
        "technology": _clean_str(enriched.get("technology")),
        "date": _clean_str(enriched.get("date")),
        "phone": _clean_str(enriched.get("phone")),
        "reference": _clean_str(enriched.get("reference")),
        # Profile service only, and only a resume whose file is stored: a
        # round-wise booking needs none, and a record of a lost file is not one.
        "resume": bool(enriched.get("active_resume")) if service_type != "round_wise" else True,
        # Once money is recorded, at least one payment proof is required
        # before the row can be considered fully complete.
        "payment_proof": bool(payment_proofs) if received > 0 else True,
    }
    enriched["completion_missing"] = [
        field for field, value in required_details.items() if not value
    ]
    # This is a data-entry completion signal only. An unpaid balance or a
    # future interview slot must not hide it, because those are workflow state.
    enriched["details_complete"] = not enriched["completion_missing"]
    block_reason = slot_confirm_block_reason(enriched)
    enriched["can_confirm_slot"] = block_reason is None
    enriched["slot_confirm_block_reason"] = block_reason
    enriched["slot_confirm_min_payment"] = minimum_payment_for_slot(enriched)
    enriched["interview_attendee_resolved"] = row_interview_attendee(enriched)
    enriched["interview_attendance_status_resolved"] = row_interview_attendance_status(enriched)
    enriched["technology_resolved"] = row_candidate_technology(enriched)
    # Designation, technology stack and skills: computed from the separate
    # classification store, never written to the row (the stored technology
    # keeps exactly what was entered).
    from features import candidate_classification

    # A slot row of a profile candidate shows the person's classification:
    # it is recorded on whichever of their rows the Candidates page listed.
    enriched.update(candidate_classification.row_fields(enriched, classification_record(enriched)))
    # No round its evidence states: Daily Ops shows "Needs Review" (23 Nov).
    enriched["interview_round_needs_review"] = interview_round_needs_review(enriched)
    return enriched


def backfill_tool_default_interview_attendees() -> int:
    """Persist Tool on complimentary-profile slots still empty or on the default attendee."""
    data = _load(force=True)
    rows = data.get("candidates") or []
    changed = 0
    for i, r in enumerate(rows):
        if not candidate_defaults_to_tool_attendee(r.get("name") or ""):
            continue
        if not _clean_str(r.get("date")):
            continue
        explicit = (r.get("interview_attendee") or "").strip().lower()
        if explicit == "tool":
            continue
        if explicit and explicit not in {"", default_interview_attendee().lower()}:
            continue
        r = dict(r)
        r["interview_attendee"] = "Tool"
        r["updated_at"] = _now_iso()
        rows[i] = r
        changed += 1
    if changed:
        data["candidates"] = rows
        data["updated_at"] = _now_iso()
        _save(data)
        global _load_cache, _load_cache_at
        _load_cache = None
        _load_cache_at = 0.0
    return changed


def backfill_logged_dates() -> int:
    """Set logged_date from earliest slot/lead date (or created_at) per profile client name."""
    data = _load(force=True)
    rows = data.get("candidates") or []
    earliest_by_name: dict[str, str] = {}
    for r in rows:
        if _normalise_service_type(r.get("service_type"), r) == "round_wise":
            continue
        key = _normalise_candidate_name_key(r.get("name") or "")
        if not key:
            continue
        # Use logged_date if available, then date, then created_at
        day = _clean_str(r.get("logged_date"))[:10]
        if len(day) != 10:
            day = _clean_str(r.get("date"))[:10]
        if len(day) != 10:
            day = _clean_str(r.get("created_at"))[:10]
        if len(day) != 10:
            continue
        prev = earliest_by_name.get(key)
        if not prev or day < prev:
            earliest_by_name[key] = day
    changed = 0
    for i, r in enumerate(rows):
        if _normalise_service_type(r.get("service_type"), r) == "round_wise":
            continue
        key = _normalise_candidate_name_key(r.get("name") or "")
        lead = earliest_by_name.get(key, "")
        if len(lead) != 10:
            continue
        current = _clean_str(r.get("logged_date"))[:10]
        if current == lead:
            continue
        r = dict(r)
        r["logged_date"] = lead
        r["updated_at"] = _now_iso()
        rows[i] = r
        changed += 1
    if changed:
        data["candidates"] = rows
        data["updated_at"] = _now_iso()
        _save(data)
        global _load_cache, _load_cache_at
        _load_cache = None
        _load_cache_at = 0.0
    return changed


def backfill_tool_default_candidate_technology() -> int:
    """Persist Data Analyst on complimentary-profile rows still marked Unspecified."""
    data = _load(force=True)
    rows = data.get("candidates") or []
    changed = 0
    for i, r in enumerate(rows):
        if not candidate_defaults_to_tool_attendee(r.get("name") or ""):
            continue
        stored = canonical_technology(r.get("technology") or "")
        if stored not in {"", "Unspecified"}:
            continue
        r = dict(r)
        r["technology"] = TOOL_PROFILE_CANDIDATE_TECHNOLOGY
        r["updated_at"] = _now_iso()
        rows[i] = r
        changed += 1
    if changed:
        data["candidates"] = rows
        data["updated_at"] = _now_iso()
        _save(data)
        global _load_cache, _load_cache_at
        _load_cache = None
        _load_cache_at = 0.0
    return changed


def _normalise_keeping_stored(record: dict, *, existing: dict) -> dict:
    """`_normalise`, without discarding stored fields it does not model.

    `_normalise` builds a row from a fixed list of keys. Used to replace a stored
    row on edit, it silently dropped everything else on that row: a saved
    `interview_feedback` ("positive") vanished the next time anyone changed an
    unrelated field, and any field added later would have vanished the same way.
    Edits change what they are given; everything else on the row is kept.
    """
    out = _normalise(record, existing=existing)
    for key, value in (existing or {}).items():
        if key not in out:
            out[key] = value
    return out


def backfill_canonical_candidate_names() -> int:
    """Merge name variants (surname first vs given name first) to one canonical label."""
    data = _load(force=True)
    rows = data.get("candidates") or []
    changed = 0
    for i, r in enumerate(rows):
        old = (r.get("name") or "").strip()
        new = canonical_candidate_name(old)
        if not new or new == old:
            continue
        rows[i] = _normalise_keeping_stored({"name": new}, existing=r)
        changed += 1
    if changed:
        data["candidates"] = rows
        data["updated_at"] = _now_iso()
        _save(data)
        global _load_cache, _load_cache_at
        _load_cache = None
        _load_cache_at = 0.0
    return changed


# ── Public API ──────────────────────────────────────────────────────────────

def _apply_list_filters(
    rows: list[dict],
    *,
    stage: str | None = None,
    task: str | None = None,
    search: str | None = None,
    month: str | None = None,
    pending_only: bool = False,
    reference: str | None = None,
    service_type: str | None = None,
    designation: str | list[str] | None = None,
    classification_status: str | list[str] | None = None,
) -> list[dict]:
    if stage and stage != "all":
        # Two filters split the stored "completed" by outcome, as the page
        # labels it: Selected (profile-wise) and Closed / Completed (the rest).
        # "completed" itself still means every completed candidate.
        if stage == "selected":
            rows = [r for r in rows if candidate_is_selected(r)]
        elif stage == "closed_completed":
            rows = [r for r in rows if r.get("stage") == "completed" and not candidate_is_selected(r)]
        else:
            rows = [r for r in rows if r.get("stage") == stage]
    if task and task != "all":
        rows = [r for r in rows if r.get("task") == task]
    if month and month != "all":
        if month == "undated":
            rows = [r for r in rows if not _row_month(r) and not _row_display_month(r)]
        else:
            rows = [r for r in rows if _row_in_month(r, month)]
    if pending_only:
        rows = [r for r in rows if r.get("balance_due", 0) > 0]
    if reference and reference != "all":
        needle = reference.strip().lower()
        rows = [r for r in rows if (r.get("reference") or "").strip().lower() == needle]
    if service_type and service_type != "all":
        rows = [r for r in rows if _normalise_service_type(r.get("service_type"), r) == service_type]
    designations = _filter_id_values(designation)
    if designations:
        rows = [r for r in rows if (r.get("designation_id") or "") in designations]
    statuses = _filter_id_values(classification_status)
    if statuses:
        rows = [r for r in rows if (r.get("classification_status") or "") in statuses]
    if search:
        q = search.strip().lower()
        if q:
            def _hit(r: dict) -> bool:
                if q == "consultancy" and r.get("consultancy"):
                    return True
                # The status a row is shown with is searchable by its word.
                if q.lstrip("★ ").strip() == "selected" and candidate_is_selected(r):
                    return True
                for k in ("name", "technology", "reference", "phone", "notes", "follow_up",
                          "designation", "technology_stack"):
                    if q in (r.get(k) or "").lower():
                        return True
                # Secondary skills are searchable too ("terraform" finds the
                # DevOps engineers whose classification lists it).
                if any(q in str(skill).lower() for skill in (r.get("secondary_skills") or [])):
                    return True
                return False
            rows = [r for r in rows if _hit(r)]
    rows.sort(key=lambda r: (r.get("date") or "", r.get("updated_at") or ""), reverse=True)
    return rows


def _filter_id_values(value: str | list[str] | None) -> set[str]:
    """Designation / status filter values: repeated or comma-separated ids; "all" is none.

    Anything that is not a string or a list of strings (a route called as a
    plain function hands over its unfilled `Query(...)` default) is no choice."""
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        items = [item for item in value if isinstance(item, str)]
    else:
        return set()
    out: set[str] = set()
    for item in items:
        for part in item.split(","):
            part = part.strip()
            if part and part != "all":
                out.add(part)
    return out


def _slim_list_row(row: dict) -> dict:
    """Drop payment proof blobs from list payloads — resume metadata stays for the viewer."""
    slim = dict(row)
    slim.pop("proofs", None)
    return slim


class _PhoneNames(dict):
    """Phones seen under each name, plus `people`: for each phone, the distinct
    people (one name each, first seen first) whose rows carry it."""

    people: dict[str, list[str]]


def _same_candidate_name(a: str, b: str) -> bool:
    """Do two names belong to one person? Aliases and spelling variants do
    (surname first or not, a dropped letter)."""
    from features.resume_autofill import same_person

    first, second = canonical_candidate_name(a), canonical_candidate_name(b)
    if not first or not second:
        return False
    return first.lower() == second.lower() or same_person(first, second)


def _phones_by_name_key(rows: list[dict]) -> dict[str, set[str]]:
    """Every distinct phone identity seen under each normalised name."""
    phones = _PhoneNames()
    people: dict[str, list[str]] = {}
    for row in rows:
        name = " ".join((row.get("name") or "").strip().lower().split())
        phone = candidate_phone_identity(row.get("phone"))
        if name and phone:
            phones.setdefault(name, set()).add(phone)
            holders = people.setdefault(phone, [])
            if not any(_same_candidate_name(name, other) for other in holders):
                holders.append(name)
    phones.people = people
    return phones


def _person_on_phone(phone: str, name: str, phones_by_name: dict) -> str:
    """"" for the first person holding a phone, "#n" for another person on it.

    11 Oct: a Save gave a candidate the number 13 rows of another person carry; the
    table then showed one row under the first name, with the other's proof and payment
    (2 proofs, Rs 40,000), and the other person vanished. Different people on one phone
    stay different profiles; one person's spellings still group together."""
    holders = (getattr(phones_by_name, "people", None) or {}).get(phone) or []
    if len(holders) < 2 or not name:
        return ""
    for index, holder in enumerate(holders):
        if _same_candidate_name(name, holder):
            return f"#{index}" if index else ""
    return ""


def _profile_group_key(row: dict, phones_by_name: dict[str, set[str]]) -> str:
    """Which profile a slot row belongs to, phone before name.

    A phone number is something the candidate holds; a name is not, and two
    people can share one. Rows that carry a phone group on it, so a spelling
    difference does not split a candidate and a shared name does not join two.
    A row with no phone can only fall back on its name, and does so onto the
    phone group of that name only when the name maps to exactly one phone --
    an ambiguous name stays a group of its own rather than picking a person.
    """
    name = " ".join((row.get("name") or "").strip().lower().split())
    phone = candidate_phone_identity(row.get("phone"))
    if phone:
        return f"phone:{phone}{_person_on_phone(phone, name, phones_by_name)}"
    if not name:
        return ""
    known = phones_by_name.get(name) or set()
    if len(known) == 1:
        only = next(iter(known))
        return f"phone:{only}{_person_on_phone(only, name, phones_by_name)}"
    return f"name:{name}"


def _recompute_group_payment(merged: dict, group: list[dict]) -> dict:
    """Derive the collapsed row's money from the whole profile, not one slot.

    Every slot of a profile carries the proofs it was booked with, and a proof
    uploaded for a later slot is not copied back onto an earlier one. The
    displayed row is the newest slot, so its received/outstanding/status used to
    reflect only the proofs that slot happened to hold. The figures are now
    derived from the union of the group's proofs and the recorded amount, and
    every dependent field (status, allocation, commission) follows from that.
    """
    recorded = max(
        int(r.get("recorded_payment", r.get("payment")) or 0) for r in group
    )
    controlled = any(_coerce_bool(r.get("payment_proof_controlled")) for r in group)
    raw = dict(merged)
    raw["payment"] = recorded
    raw["payment_proof_controlled"] = controlled
    return _with_computed(raw)


_PROFILE_GROUPS: tuple = (None, {})


def classification_record(row: dict) -> dict | None:
    """The stored classification a row shows: its own, else its profile
    candidate's latest (another slot row of the same person), else None."""
    from features import candidate_classification

    record = candidate_classification.stored(str(row.get("id") or ""))
    if record is None:
        record = candidate_classification.latest_of(_profile_group_members(row))
    return record


def _profile_group_members(row: dict) -> list[str]:
    """Ids of every stored slot row of the same profile candidate as `row`.

    The same grouping `_collapse_profile_candidates` shows as one Candidates
    record (phone first, then name). Round-wise rows stay their own: [].
    Nothing is merged; this only says which rows are one person's slots.
    """
    global _PROFILE_GROUPS
    if _normalise_service_type(row.get("service_type"), row) == "round_wise":
        return []
    data = _load()
    seen, groups = _PROFILE_GROUPS
    if seen is not data:
        profile_rows = [
            r for r in data.get("candidates") or []
            if isinstance(r, dict) and r.get("id")
            and _normalise_service_type(r.get("service_type"), r) != "round_wise"
        ]
        phones_by_name = _phones_by_name_key(profile_rows)
        by_key: dict[str, list[str]] = {}
        for r in profile_rows:
            key = _profile_group_key(r, phones_by_name)
            if key:
                by_key.setdefault(key, []).append(str(r["id"]))
        groups = {member: ids for ids in by_key.values() for member in ids}
        _PROFILE_GROUPS = (data, groups)
    return groups.get(str(row.get("id") or ""), [])


def _collapse_profile_candidates(rows: list[dict], *, month: str | None = None) -> list[dict]:
    """Show one Candidates-page record per profile candidate.

    Multiple interview slots are stored as separate rows for scheduling, but
    they are not separate profile candidates.  Keep round-wise support rows
    independent and merge only profile-service rows by normalised name.
    """
    grouped: dict[str, list[dict]] = {}
    result: list[dict] = []
    profile_rows = [
        row for row in rows
        if _normalise_service_type(row.get("service_type"), row) != "round_wise"
    ]
    phones_by_name = _phones_by_name_key(profile_rows)
    for row in rows:
        if _normalise_service_type(row.get("service_type"), row) == "round_wise":
            result.append(row)
            continue
        key = _profile_group_key(row, phones_by_name)
        if not key:
            result.append(row)
            continue
        grouped.setdefault(key, []).append(row)
    for group in grouped.values():
        # When a month filter is active, prefer the row whose date matches that month.
        # This prevents picking a row with an empty date or wrong month as the winner.
        if month and month != "all":
            month_matching = [r for r in group if _row_display_month(r) == month]
            if month_matching:
                newest = max(month_matching, key=lambda r: (r.get("date") or "", r.get("updated_at") or ""))
            else:
                newest = max(group, key=lambda r: (r.get("updated_at") or "", r.get("date") or ""))
        else:
            newest = max(group, key=lambda r: (r.get("updated_at") or "", r.get("date") or ""))
        merged = dict(newest)
        merged["slot_count"] = len(group)
        # A profile may have old interview-slot duplicates.  Keep its explicit
        # referral to the registry's preferred referrer instead of letting a
        # newer duplicate (imported with another referrer) replace it in the
        # consolidated row.
        people = _people.get().values
        preferred = people["merge_preferred_reference"]
        preferred_row = next(
            (r for r in group if _reference_key(r.get("reference") or "") == preferred.lower()),
            None,
        )
        if preferred_row:
            merged["reference"] = preferred
        elif key in set(people["merge_preferred_reference_name_keys"]):
            merged["reference"] = preferred
        all_resumes = {item.get("id"): item for r in group for item in (r.get("resumes") or []) if item.get("id")}
        if all_resumes:
            merged["resumes"] = list(all_resumes.values())
        # One resume per person: the newest one whose file is stored, across
        # every slot row. The count used to add up each row's records -- lost
        # files and copies included -- and showed "10 resumes".
        _set_active_resume(merged, group, len(all_resumes))
        _refresh_resume_completion(merged)
        # Merge each typed collection independently across legacy profile clones.
        all_proofs = {}
        slot_proofs = {}
        for r in group:
            attachments = partition_candidate_attachments(r)
            for item in attachments["payment_proofs"]:
                pid = item.get("id")
                if not pid or pid in all_proofs:
                    continue
                item = dict(item)
                item.setdefault("candidate_id", r.get("id"))
                all_proofs[pid] = item
            for item in attachments["slot_screenshot_proofs"]:
                pid = item.get("id")
                if not pid or pid in slot_proofs:
                    continue
                item = dict(item)
                item.setdefault("candidate_id", r.get("id"))
                slot_proofs[pid] = item
        if all_proofs:
            merged["payment_proofs"] = list(all_proofs.values())
            merged["proof_count"] = len(all_proofs)
        if slot_proofs:
            merged["slot_screenshot_proofs"] = list(slot_proofs.values())
        merged = _recompute_group_payment(merged, group)
        merged["slot_count"] = len(group)
        # The placement figures belong to the person, not to one slot row: a
        # newer slot row must not hide an admin's CTC or the fee received.
        for field in ("placement_ctc", "placement_fee_received"):
            holders = [r for r in group if r.get(field) not in (None, "")]
            if holders:
                merged[field] = max(holders, key=lambda r: (r.get("updated_at") or "", r.get("date") or ""))[field]
        result.append(merged)
    result.sort(key=lambda r: (r.get("date") or "", r.get("updated_at") or ""), reverse=True)
    return result


def _in_progress_rows(rows: list[dict], month: str | None) -> list[dict]:
    out = [r for r in rows if r.get("stage") == "in_progress"]
    if month and month != "all":
        if month == "undated":
            out = [r for r in out if not _row_month(r)]
        else:
            out = [r for r in out if _row_in_month(r, month)]
    return out


def _attach_pending_work_stats(payload: dict, pw: dict) -> dict:
    payload["pending_works"] = pw["works"]
    payload["pending_works_count"] = pw["count"]
    payload["pending_works_candidates"] = pw["candidate_count"]
    payload["pending_works_checked"] = pw["candidates_checked"]
    payload["pending_works_by_kind"] = pw["by_kind"]
    return payload


_READ_SNAPSHOT: ContextVar[dict | None] = ContextVar("candidate_read_snapshot", default=None)


@contextmanager
def shared_read_snapshot():
    """Answer one read's cross-row questions once instead of once per row.

    A list, a stats card or the booking form computes every row, and some of a
    row's fields are questions about the other rows (how many interviews this
    person already has booked, what the person owes across slot clones). Asked
    row by row they made each read quadratic. Inside this block the answers
    are taken once per store snapshot and shared; outside it nothing is kept,
    so a write path still reads the rows as they stand at that moment.

    Scoped to the calling context, so two requests never share answers, and
    tied to the snapshot object, so a reload or a save starts afresh.
    """
    if _READ_SNAPSHOT.get() is not None:
        yield
        return
    token = _READ_SNAPSHOT.set({})
    try:
        yield
    finally:
        _READ_SNAPSHOT.reset(token)


def reads_one_snapshot(fn):
    """Run a read-only, whole-store function inside `shared_read_snapshot`."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        with shared_read_snapshot():
            return fn(*args, **kwargs)
    return wrapper


def _snapshot_memo(name: str, build):
    """`build(data)` once per snapshot inside a shared read; None outside one."""
    memo = _READ_SNAPSHOT.get()
    if memo is None:
        return None
    data = _load()
    hit = memo.get(name)
    if hit is not None and hit[0] is data:
        return hit[1]
    value = build(data)
    memo[name] = (data, value)
    return value


def _booked_round_evidencing(row: dict, raw_rows: list[dict]) -> dict | None:
    """The booked round whose verified proof already evidences this row's money.

    A round-wise candidate has a ledger row before they book. The booking form
    reuses that row only while it is still unpaid, so once an operator types the
    amount received onto it the booking creates a second row -- with its own
    verified proof -- and the first is left paid, unbooked and proofless although
    the payment is evidenced a row away. The two rows are one payment seen twice.

    Matched on phone identity (never name), the same scope, a booked round
    created no earlier than this row, and verified proof covering the amount.
    Read-only: nothing here changes a payment, a proof or a row.
    """
    if _normalise_service_type(row.get("service_type"), row) != "round_wise":
        return None
    recorded = int(row.get("recorded_payment", row.get("payment")) or 0)
    if recorded <= 0 or _coerce_bool(row.get("slot_confirmed")):
        return None
    if row.get("payment_proofs") or int(row.get("proof_count") or 0) > 0:
        return None
    phone = candidate_phone_identity(row.get("phone"))
    if not phone:
        return None
    scope = _normalise_interview_scope(row.get("interview_scope"), row)
    created = _clean_str(row.get("created_at"))
    best: tuple[str, dict, int] | None = None
    for other in raw_rows:
        if str(other.get("id")) == str(row.get("id")):
            continue
        if candidate_phone_identity(other.get("phone")) != phone:
            continue
        if _normalise_service_type(other.get("service_type"), other) != "round_wise":
            continue
        if not _coerce_bool(other.get("slot_confirmed")):
            continue
        if _normalise_interview_scope(other.get("interview_scope"), other) != scope:
            continue
        if _clean_str(other.get("created_at")) < created:
            continue
        total = payment_receipts.verified_proof_total(
            partition_candidate_attachments(other)["payment_proofs"]
        )
        if total >= recorded and (best is None or _clean_str(other.get("created_at")) < best[0]):
            best = (_clean_str(other.get("created_at")), other, total)
    return best[1] if best else None


def _annotate_evidenced_elsewhere(row: dict, raw_rows: list[dict]) -> dict:
    other = _booked_round_evidencing(row, raw_rows)
    if other:
        row["payment_evidenced_on"] = {
            "id": str(other.get("id") or ""),
            "date": _clean_str(other.get("date"))[:10],
        }
    return row


@reads_one_snapshot
def list_candidates(*, stage: str | None = None, task: str | None = None,
                    search: str | None = None, month: str | None = None,
                    pending_only: bool = False,
                    reference: str | None = None,
                    service_type: str | None = None,
                    include_test_records: bool = True,
                    designation: str | list[str] | None = None,
                    classification_status: str | list[str] | None = None) -> list[dict]:
    """Return candidates sorted by most-recent first.
    Optional filters: by stage, by task, by free-text search across
    name / technology / reference / phone / notes / follow_up, by month
    ('YYYY-MM'), `pending_only=True` to keep only rows where the
    received payment is less than the expected baseline, and `reference`
    for an exact case-insensitive handler match (so the dashboard can
    show only one handler's leads)."""
    reconcile_resume_metadata()
    data = _load()
    raw_rows = data.get("candidates") or []
    rows = [_annotate_evidenced_elsewhere(_with_computed(r), raw_rows) for r in raw_rows]
    if not include_test_records:
        # Screens and money figures leave out rows marked as test data;
        # matching and lookups (the default) still see every row.
        rows = test_record_exclusions.without_test_records(rows)
    # Apply month filter BEFORE collapse so we don't accidentally pick
    # a June slot when filtering for July (collapse picks newest by updated_at).
    if month and month != "all":
        if month == "undated":
            rows = [r for r in rows if not _row_month(r) and not _row_display_month(r)]
        else:
            rows = [r for r in rows if _row_in_month(r, month)]
    # Consolidate after month filtering. Reference filter still needs to happen
    # after collapse to respect the preferred-referrer fallback logic.
    rows = _collapse_profile_candidates(rows, month=month)
    return _apply_list_filters(
        rows,
        stage=stage,
        task=task,
        search=search,
        month=None,  # Already applied above
        pending_only=pending_only,
        reference=reference,
        service_type=service_type,
        designation=designation,
        classification_status=classification_status,
    )


def _is_roster_placeholder(row: dict) -> bool:
    """Skip empty import stubs from the active tech roster (e.g. Unspecified / not started)."""
    tech = (row.get("technology") or "").strip().lower()
    task = (row.get("task") or "").strip().lower()
    phone = (row.get("phone") or "").strip()
    if tech not in {"", "unspecified"}:
        return False
    if task != "not_started":
        return False
    return not phone


def _hidden_from_candidates_page(name: str) -> bool:
    """Match dashboard Candidates page — hide Tool-only roster names."""
    return is_free_service_candidate(name)


PENDING_WORK_LABELS = {
    "missing_reference": "Assign referrer",
    "missing_resume": "Upload resume",
    "payment_due": "Payment pending",
    "missing_payment_proof": "Upload payment proof",
    "payment_proof_file_lost": "Restore / Upload payment proof",
    "payment_evidenced_elsewhere": "Same payment evidenced on another booking",
    "missing_follow_up": "Add follow-up remark",
    "missing_phone": "Add phone number",
    "interview_date_far_ahead": "Check interview date",
}

PENDING_WORK_PRIORITY = {
    "missing_reference": 10,
    "missing_resume": 20,
    "missing_payment_proof": 25,
    "payment_proof_file_lost": 26,
    "payment_evidenced_elsewhere": 27,
    "payment_due": 30,
    "missing_follow_up": 35,
    "missing_phone": 50,
    "interview_date_far_ahead": 15,
}


# A lost proof image whose payment is still backed by another stored proof: the
# record needs its screenshot back, but no money is unevidenced. Listed, below
# every task that puts money or a booking at risk.
PENDING_WORK_PRIORITY_LOST_BUT_COVERED = 45


def _pending_work_item(*, kind: str, row: dict, detail: str = "", priority: int | None = None) -> dict:
    return {
        "id": f"{kind}:{row.get('id')}",
        "kind": kind,
        "label": PENDING_WORK_LABELS[kind],
        "detail": detail,
        "priority": PENDING_WORK_PRIORITY[kind] if priority is None else priority,
        "candidate_id": row.get("id"),
        "candidate_name": row.get("name") or "",
        "reference": row.get("reference") or "",
        "technology": row.get("technology") or "",
        "designation": row.get("designation_display") or row.get("designation") or "",
        "classification_status": row.get("classification_status") or "",
        "service_type": row.get("service_type") or "profile_service",
        "date": _clean_str(row.get("date"))[:10],
    }


def _lost_payment_proofs(rows: list[dict]) -> list[dict]:
    """Every payment-proof record of these rows whose image is no longer stored.

    Checked per unverified proof, not per candidate. A profile whose newer slot holds a
    verified proof can still carry an older record with nothing behind it (the
    files written before the 25 Aug 2026 server move were never carried over).
    The Candidates table badges that record "Proof file lost" in any month view
    that holds only the older slots, so Pending Works must list it too: it used
    to decide per merged profile, where the verified proof hid it entirely.

    A slot clone's copy of a proof may lack `candidate_id`, so a proof counts as
    present if any row of the group can find its file. Returns
    [{"proof_id", "row_id", "date"}], each proof once, oldest slot first.
    """
    found: dict[str, dict] = {}
    for r in sorted(rows, key=lambda x: (x.get("date") or "", x.get("id") or "")):
        for proof in partition_candidate_attachments(r)["payment_proofs"]:
            pid = str(proof.get("id") or "")
            if not pid or pid in found:
                continue
            # A merged candidate row carries its slots' proofs with the owning
            # slot in `candidate_id`; that slot is the one to open.
            owner = str(proof.get("candidate_id") or r.get("id") or "")
            date = _clean_str(r.get("date"))[:10] if owner == str(r.get("id") or "") else ""
            found[pid] = {"proof": proof, "row_id": owner, "date": date}
    lost = []
    for pid, info in found.items():
        if _clean_str(info["proof"].get("verification_state")):
            # An adjudicated proof keeps its amount without its image: the
            # verification record (amount, reference, receiver) is the evidence,
            # and the table never badges it lost. Only an unverified record with
            # nothing behind it is a proof that has to be supplied again.
            continue
        if any(_proof_file_present(str(r.get("id") or ""), info["proof"]) for r in rows):
            continue
        lost.append({"proof_id": pid, "row_id": info["row_id"], "date": info["date"]})
    return lost


def _merge_profile_rows_for_pending(rows: list[dict]) -> dict:
    """Collapse profile slot clones — same rules as the Candidates table merge."""
    rep = max(
        rows,
        key=lambda r: (
            int(r.get("payment") or 0),
            len(r.get("resumes") or []),
            len(partition_candidate_attachments(r)["payment_proofs"]),
            (r.get("date") or ""),
        ),
    )
    payment = max(int(r.get("payment") or 0) for r in rows)
    # Match dashboard merge: use representative row's channel-aware expected, not max across clones.
    expected = effective_expected_payment(rep)
    # Merge resumes from all clones into the representative row
    all_resumes_merged = {}
    for r in rows:
        for res in (r.get("resumes") or []):
            rid = res.get("id")
            if rid and rid not in all_resumes_merged:
                all_resumes_merged[rid] = res
    merged_resumes = list(all_resumes_merged.values())
    phone = next((r.get("phone") for r in rows if _clean_str(r.get("phone"))), "")
    reference = next(
        (
            r.get("reference")
            for r in rows
            if _clean_str(r.get("reference"))
            and (r.get("reference") or "").strip().lower() != "unknown"
        ),
        rep.get("reference"),
    )
    follow_up = next((r.get("follow_up") for r in rows if _clean_str(r.get("follow_up"))), "")
    # A profile is unevidenced only if none of its slots holds an adjudicated
    # proof: the proof may sit on a different slot from the representative.
    group_proofs = payment_receipts.collect_proofs(
        [partition_candidate_attachments(r) for r in rows]
    )
    merged = {
        **rep,
        "payment": payment,
        "recorded_payment": max(int(r.get("recorded_payment", r.get("payment")) or 0) for r in rows),
        "payment_unevidenced": (
            payment > 0 and not payment_receipts.has_proof_evidence(group_proofs)
        ),
        "proof_count": len({str(p.get("id")) for p in group_proofs}),
        "payment_proof_files_lost": bool(
            group_proofs
            and not any(
                _proof_file_present(str(r.get("id") or ""), proof)
                for r in rows
                for proof in group_proofs
            )
        ),
        "expected_payment": expected,
        "balance_due": max(0, expected - payment),
        "resume_count": 1 if active_resume(rows) else 0,
        "active_resume": active_resume(rows),
        "resume_history_count": len(merged_resumes),
        "resumes": merged_resumes,
        "phone": phone or rep.get("phone"),
        "reference": reference or rep.get("reference"),
        "follow_up": follow_up or rep.get("follow_up"),
        "lost_payment_proofs": _lost_payment_proofs(rows),
    }
    return merged


_STAGE_RANK = {"completed": 4, "in_progress": 3, "fail": 2, "dropped": 1}


def _merge_profile_rows_for_stats(rows: list[dict]) -> dict:
    """Collapse slot clones for KPI aggregates — one profile's money, once.

    The money is derived exactly as the month views derive it
    (`_recompute_group_payment`): from the verified proofs of all the slots,
    and from the typed amount only where no slot is under proof control. The
    largest `payment` of any clone used to stand here, so a typed amount left
    on one old slot outranked the verified total on the others, and the opening
    balance carried commission no month had ever shown (14 Dec 2026: Rs 5,000
    on a typed amount Rs 10,000 above the verified one).
    """
    merged = _merge_profile_rows_for_pending(rows)
    proofs: dict[str, dict] = {}
    for r in rows:
        for proof in partition_candidate_attachments(r)["payment_proofs"]:
            pid = str(proof.get("id") or "")
            if pid:
                proofs.setdefault(pid, proof)
    group = _recompute_group_payment({**merged, "payment_proofs": list(proofs.values())}, rows)
    merged["payment"] = int(group.get("payment") or 0)
    merged["balance_due"] = max(0, int(merged["expected_payment"] or 0) - merged["payment"])
    merged["stage"] = max(
        (r.get("stage") or "in_progress" for r in rows),
        key=lambda s: _STAGE_RANK.get(s, 0),
    )
    merged["consultancy"] = any(_coerce_bool(r.get("consultancy")) for r in rows)
    return merged


def _stats_rows_deduped(rows: list[dict]) -> list[dict]:
    """One logical client per profile name; round-wise stays one row per slot."""
    profile_by_name: dict[str, list[dict]] = {}
    round_rows: list[dict] = []
    for row in rows:
        if _hidden_from_candidates_page(row.get("name") or ""):
            continue
        if _is_roster_placeholder(row):
            continue
        if _normalise_service_type(row.get("service_type"), row) == "round_wise":
            round_rows.append(row)
            continue
        key = _normalise_candidate_name_key(row.get("name") or "")
        if not key:
            continue
        profile_by_name.setdefault(key, []).append(row)
    merged_profiles = [
        _merge_profile_rows_for_stats(group)
        for group in profile_by_name.values()
    ]
    return merged_profiles + round_rows


def _pending_collections_from_rows(
    rows: list[dict],
) -> tuple[int, int, int, dict[str, dict[str, int]]]:
    """Pending balance once per profile client — not per slot clone."""
    profile_by_name: dict[str, list[dict]] = {}
    round_rows: list[dict] = []
    for row in rows:
        if _normalise_service_type(row.get("service_type"), row) == "round_wise":
            round_rows.append(row)
            continue
        key = _normalise_candidate_name_key(row.get("name") or "")
        if not key:
            continue
        profile_by_name.setdefault(key, []).append(row)

    merged = [
        _merge_profile_rows_for_pending(group)
        for group in profile_by_name.values()
    ] + round_rows

    pending_total = 0
    pending_count = 0
    pending_no_remark = 0
    by_ref: dict[str, dict[str, int]] = {}

    for row in merged:
        balance = int(row.get("balance_due") or 0)
        if balance <= 0:
            expected = effective_expected_payment(row)
            paid = int(row.get("payment") or 0)
            balance = max(0, expected - paid)
        if balance <= 0:
            continue
        pending_total += balance
        pending_count += 1
        if not (row.get("follow_up") or "").strip():
            pending_no_remark += 1
        ref_key = _reference_key(row.get("reference") or "Unknown")
        bucket = by_ref.setdefault(ref_key, {"pending_total": 0, "pending_count": 0})
        bucket["pending_total"] += balance
        bucket["pending_count"] += 1

    return pending_total, pending_count, pending_no_remark, by_ref


def _payment_proof_gap(row: dict) -> str:
    """"" when the payment is evidenced, else why it is not.

    "missing"   no proof record of any kind stands behind a recorded amount.
    "file_lost" a proof was uploaded, but none of its images is still stored.
    It is the same condition the Candidates table badges, so the two agree.
    """
    recorded = int(row.get("recorded_payment", row.get("payment")) or 0)
    if recorded <= 0:
        return ""
    unevidenced = bool(row.get("payment_unevidenced")) or (
        int(row.get("proof_count") or len(row.get("payment_proofs") or [])) == 0
    )
    if not unevidenced:
        return ""
    if row.get("payment_evidenced_on"):
        return "evidenced_elsewhere"
    if row.get("payment_proof_files_lost"):
        return "file_lost"
    # A proof exists and its image is stored: it awaits review, it is not missing.
    return "" if int(row.get("proof_count") or 0) > 0 else "missing"


def _payment_proof_missing(row: dict) -> bool:
    return _payment_proof_gap(row) == "missing"


def _collect_pending_works_for_row(row: dict) -> list[dict]:
    works: list[dict] = []
    ref = (row.get("reference") or "").strip()
    if not ref or ref.lower() == "unknown":
        works.append(_pending_work_item(kind="missing_reference", row=row))
    service_type = _normalise_service_type(row.get("service_type"), row)
    # Missing Resume: Profile service only, and only when no resume is stored
    # and openable. This read `resume_count or len(resumes)`, so a candidate
    # whose files were all lost (resume_count 0) fell back to counting the lost
    # records and was never flagged. Round-wise bookings need no resume and are
    # never flagged or counted.
    if service_type != "round_wise" and not _has_active_resume(row):
        works.append(_pending_work_item(kind="missing_resume", row=row))
    # Payment balance is enforced at slot booking — do not surface as pending work.
    # A recorded amount with no proof behind it is different: money is claimed
    # but nothing evidences it. It is the same condition the Candidates table
    # badges "Recorded — proof missing", so the two must never disagree.
    gap = _payment_proof_gap(row)
    lost = row["lost_payment_proofs"] if "lost_payment_proofs" in row else _lost_payment_proofs([row])
    if gap == "missing":
        works.append(_pending_work_item(kind="missing_payment_proof", row=row))
    elif gap == "file_lost":
        works.append(_pending_work_item(
            kind="payment_proof_file_lost", row=_row_holding_lost_proof(row, lost),
            detail=_lost_proof_detail(lost, covered=False),
        ))
    elif gap == "evidenced_elsewhere":
        on = row.get("payment_evidenced_on") or {}
        works.append(_pending_work_item(
            kind="payment_evidenced_elsewhere", row=row,
            detail=f"A verified proof for this payment is on the {on.get('date') or 'later'} booking. "
                   "This row looks like the same payment recorded twice; review it rather than uploading a proof.",
        ))
    if lost and gap != "file_lost":
        # The amount is backed by another stored proof, so nothing is at risk,
        # but the record the table badges "Proof file lost" still needs its
        # screenshot back.
        works.append(_pending_work_item(
            kind="payment_proof_file_lost", row=_row_holding_lost_proof(row, lost),
            detail=_lost_proof_detail(lost, covered=True),
            priority=PENDING_WORK_PRIORITY_LOST_BUT_COVERED,
        ))
    if not (row.get("phone") or "").strip():
        works.append(_pending_work_item(kind="missing_phone", row=row))
    return works


def _has_active_resume(row: dict) -> bool:
    """A resume is stored and openable for this (possibly merged) row."""
    if "active_resume" in row:
        return bool(row.get("active_resume"))
    return active_resume([row]) is not None


def _refresh_resume_completion(row: dict) -> None:
    """Re-judge the resume part of "all required details" for a merged row."""
    missing = [field for field in (row.get("completion_missing") or []) if field != "resume"]
    if _normalise_service_type(row.get("service_type"), row) != "round_wise" and not row.get("active_resume"):
        missing.append("resume")
    row["completion_missing"] = missing
    row["details_complete"] = not missing


def _row_holding_lost_proof(row: dict, lost: list[dict]) -> dict:
    """Open the slot that holds the lost record, so the editor shows it with its
    re-upload button; keep the candidate's own name, reference and technology."""
    if not lost or not lost[0].get("row_id") or lost[0]["row_id"] == row.get("id"):
        return row
    return {**row, "id": lost[0]["row_id"], "date": lost[0].get("date") or row.get("date")}


def _lost_proof_detail(lost: list[dict], *, covered: bool) -> str:
    count = max(1, len(lost))
    noun = "payment proof record has" if count == 1 else "payment proof records have"
    dates = sorted({item.get("date") for item in lost if item.get("date")})
    when = f" (slot {', '.join(dates[:3])}{' …' if len(dates) > 3 else ''})" if dates else ""
    if covered:
        return (f"{count} {noun} no stored image{when}. The recorded amount is backed by another "
                "stored proof; upload the original screenshot again if you have it.")
    return (f"{count} {noun} no stored image{when}, and no other stored proof backs the recorded "
            "amount. Upload the payment screenshot again; the amount is not changed.")


def _pending_works_core(rows: list[dict]) -> dict:
    """Build pending-work items from pre-filtered in-progress rows."""
    rows = [
        r for r in rows
        if not _hidden_from_candidates_page(r.get("name") or "")
        and not _is_roster_placeholder(r)
    ]
    profile_groups: dict[str, list[dict]] = {}
    round_rows: list[dict] = []
    phones_by_name = _phones_by_name_key([
        r for r in rows
        if _normalise_service_type(r.get("service_type"), r) != "round_wise"
    ])
    for row in rows:
        if _normalise_service_type(row.get("service_type"), row) == "round_wise":
            round_rows.append(row)
            continue
        key = _profile_group_key(row, phones_by_name)
        if not key:
            # The Candidates table shows an ungroupable row on its own; this
            # used to `continue`, so such a row could never have pending work.
            key = f"__row__:{row.get('id')}"
        profile_groups.setdefault(key, []).append(row)

    merged_profiles = [
        _merge_profile_rows_for_pending(group)
        for group in profile_groups.values()
    ]
    works: list[dict] = []
    for row in merged_profiles + round_rows:
        works.extend(_collect_pending_works_for_row(row))
    # Per slot row, not per person: each wrong date is its own fix. Listed, never
    # corrected here -- the right date is not known.
    for row in rows:
        if slot_still_stands(row) and interview_date_problem(row.get("date")):
            works.append(_pending_work_item(
                kind="interview_date_far_ahead", row=row,
                detail=f"Booked for {_normalize_iso_date(_clean_str(row.get('date')))}: more than "
                       f"{INTERVIEW_DATE_MAX_DAYS_AHEAD} days ahead, probably a wrong year.",
            ))
    works.sort(
        key=lambda item: (
            item["priority"],
            (item.get("candidate_name") or "").lower(),
        ),
    )
    by_kind: dict[str, int] = {}
    candidate_keys: set[str] = set()
    for item in works:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
        candidate_keys.add(_normalise_candidate_name_key(item.get("candidate_name") or ""))
    return {
        "works": works,
        "count": len(works),
        "candidate_count": len(candidate_keys),
        "candidates_checked": len(merged_profiles) + len(round_rows),
        "by_kind": by_kind,
    }


@reads_one_snapshot
def pending_works(*, month: str | None = None, reference: str | None = None) -> dict:
    """Auto-detected operator to-dos for active in-progress candidates.

    Omit `month` or pass ``all`` to scan the whole active pipeline (default for
    dashboard alerts). Pass ``YYYY-MM`` only when a month-scoped view is needed.
    """
    month_filter = month if month and month != "all" else None
    rows = list_candidates(stage="in_progress", month=month_filter, reference=reference,
                           include_test_records=False)
    rows = _drop_inactive_referrer_rows(rows, month_filter)
    return _pending_works_core(rows)


def _drop_inactive_referrer_rows(rows: list[dict], month: str | None) -> list[dict]:
    """Exclude active-pipeline rows whose referrer is inactive as of ``month``.

    This governs CURRENT/active views (Pending Works, active roster, current &
    future-month earnings) only. ``month`` None means "current context" and the
    registry resolves it to the current IST month. Rows for a month strictly
    before a referrer's inactive-effective month are kept, so September and
    earlier history is never affected.
    """
    index, current_month = _lifecycle_index()
    if not index:
        return rows
    kept: list[dict] = []
    for row in rows:
        ref = (row.get("reference") or "").strip()
        if ref and not _reference_active_now(ref, month, index=index, current_month=current_month):
            continue
        kept.append(row)
    return kept


def _drop_rows_after_leaving(rows: list[dict]) -> list[dict]:
    """Keep each row whose referrer was still active in the row's own month."""
    index, current_month = _lifecycle_index()
    if not index:
        return rows
    return [
        row for row in rows
        if _reference_active_now(
            row.get("reference") or "",
            _row_display_month(row) or None,
            index=index,
            current_month=current_month,
        )
    ]


@reads_one_snapshot
def active_roster(
    *,
    month: str | None = None,
    reference: str | None = None,
) -> dict:
    """Active (in_progress) candidates grouped by technology for roster views."""
    rows = [
        r for r in _drop_inactive_referrer_rows(
            list_candidates(stage="in_progress", month=month, reference=reference,
                            include_test_records=False),
            month if month and month != "all" else None,
        )
        if not _is_roster_placeholder(r)
    ]
    by_technology: dict[str, list[dict]] = {}
    for row in rows:
        tech = canonical_technology(row.get("technology") or "")
        by_technology.setdefault(tech, []).append(row)
    tech_counts = {tech: len(items) for tech, items in by_technology.items()}
    sorted_techs = sorted(
        by_technology.keys(),
        key=lambda t: (-len(by_technology[t]), t.lower()),
    )
    from features import candidate_classification

    return {
        "candidates": rows,
        "count": len(rows),
        "by_technology": tech_counts,
        "groups": {tech: by_technology[tech] for tech in sorted_techs},
        "designation_summary": candidate_classification.summary(rows),
    }


_SLOT_SCREENSHOT_NOTE_RE = re.compile(
    r"slot\s*screenshot|interview\s*(slot\s*)?screenshot|interview\s*confirmation",
    re.I,
)


def _is_slot_screenshot_proof(proof: dict) -> bool:
    note = (proof.get("note") or "").strip()
    if note and _SLOT_SCREENSHOT_NOTE_RE.search(note):
        return True
    if "payment" in note.lower():
        return False
    oname = (proof.get("original_name") or proof.get("filename") or "").lower()
    return oname.startswith("slot-screenshot")


def _slim_slot_screenshot_proof(cid: str, proof: dict) -> dict:
    pid = proof.get("id")
    return {
        "id": pid,
        "candidate_id": cid,
        "url": f"/candidates/{cid}/attachments/slot_screenshot_proof/{pid}",
        "note": proof.get("note"),
        "uploaded_at": proof.get("uploaded_at"),
        "original_name": proof.get("original_name") or proof.get("filename"),
    }


def _latest_slot_screenshot_proof(row: dict) -> dict | None:
    cid = str(row.get("id") or "")
    proof_id = _clean_str(row.get("slot_screenshot_proof_id"))
    if cid and proof_id:
        hit = get_attachment(
            cid, proof_id, AttachmentType.SLOT_SCREENSHOT_PROOF
        )
        if hit:
            _, entry = hit
            return _slim_slot_screenshot_proof(cid, entry)
    hits = partition_candidate_attachments(row)["slot_screenshot_proofs"]
    if not hits:
        return None
    # More than one screenshot accumulates whenever a slot is re-uploaded, or
    # when auto-booking evidence is later joined by a manual upload. Returning
    # None for that case hid the screenshot completely and the roster read
    # "Not available" for a booking that had two of them on disk. The roster
    # shows one thumbnail, and the newest upload is the one that describes the
    # current booking — which is what this function's name already promised.
    latest = max(
        hits,
        key=lambda proof: (
            _clean_str(proof.get("uploaded_at")),
            _clean_str(proof.get("id")),
        ),
    )
    return _slim_slot_screenshot_proof(cid, latest)


def _resolve_slot_screenshot_proof(
    row: dict,
    *,
    by_id: dict[str, dict],
    by_name: dict[str, list[dict]],
) -> dict | None:
    """Return the slot screenshot stored on this interview row only."""
    del by_name  # kept for call-site compatibility
    cid = str(row.get("id") or "")
    full = by_id.get(cid) or row
    return _latest_slot_screenshot_proof(full)


def _enrich_interview_rows_with_slot_screenshots(rows: list[dict]) -> list[dict]:
    """Attach slot_screenshot_proof from this row or a same-name profile/slot clone."""
    if not rows:
        return rows
    all_candidates = _load().get("candidates") or []
    by_id = {str(raw.get("id") or ""): raw for raw in all_candidates if raw.get("id")}
    by_name: dict[str, list[dict]] = {}
    for raw in all_candidates:
        key = _normalise_candidate_name_key(
            canonical_candidate_name((raw.get("name") or "").strip()),
        )
        if key:
            by_name.setdefault(key, []).append(raw)
    enriched: list[dict] = []
    for row in rows:
        r = dict(row)
        proof = _resolve_slot_screenshot_proof(r, by_id=by_id, by_name=by_name)
        if proof:
            r["slot_screenshot_proof"] = proof
        enriched.append(r)
    return enriched


@reads_one_snapshot
def daily_interview_roster(
    day: str,
    *,
    viewer_reference: str | None = None,
    filter_attendee: str | list[str] | None = None,
    filter_search: str | None = None,
    filter_channel: str | None = None,
    filter_round: str | list[str] | None = None,
    filter_technology: str | list[str] | None = None,
    filter_designation: str | list[str] | None = None,
    include_unconfirmed: bool = False,
    filter_candidate: str | list[str] | None = None,
) -> dict:
    """Confirmed interview slots for one calendar day (YYYY-MM-DD).

    Interview attenders (the registry staff) see slots assigned to them.
    Other handlers see only their referred candidates. Admins see everything.
    """
    day = (day or "").strip()[:10]
    if len(day) != 10 or day[4] != "-" or day[7] != "-":
        raise ValueError("date must be YYYY-MM-DD")

    rows = _interview_rows_for_range(day, day, include_unconfirmed=include_unconfirmed)
    rows = _filter_interview_rows(
        rows,
        viewer_reference=viewer_reference,
        filter_attendee=filter_attendee,
        filter_search=filter_search,
        filter_channel=filter_channel,
        filter_round=filter_round,
        filter_technology=filter_technology,
        filter_designation=filter_designation,
        filter_candidate=filter_candidate,
    )
    counts = _interview_attendance_counts(rows)
    rows = _annotate_resume_missing(annotate_duplicate_bookings(_enrich_interview_rows_with_slot_screenshots(rows)))
    return {
        "date": day,
        "interviews": rows,
        "count": len(rows),
        **counts,
    }


# Every stored slot, for the readers that are not asking about a date at all:
# the month list, and the global unresolved view. Written as a span rather than
# "no range" so one code path reads the roster.
_ALL_TIME_SPAN = ("2000-01-01", "2100-12-31")


def _interview_rows_for_range(
    from_date: str,
    to_date: str,
    *,
    include_unconfirmed: bool = False,
) -> list[dict]:
    start = (from_date or "").strip()[:10]
    end = (to_date or "").strip()[:10]
    if len(start) != 10 or len(end) != 10:
        raise ValueError("from and to must be YYYY-MM-DD")
    if start > end:
        start, end = end, start
    rows: list[dict] = []
    for raw in _load().get("candidates") or []:
        if raw.get("stage") in {"dropped", "fail"}:
            continue
        # A reconciled duplicate is the record of a second booking of an
        # interview held by another row: listing it would count one sitting
        # twice (as Pending beside its Attended twin, 11 Dec 2026).
        if _clean_str(raw.get("duplicate_of_booking_id")):
            continue
        slot_date = (raw.get("date") or "").strip()[:10]
        if not slot_date or slot_date < start or slot_date > end:
            continue
        if not include_unconfirmed and not _coerce_bool(raw.get("slot_confirmed")):
            continue
        rows.append(_with_computed(raw))
    return rows


def _interview_time_sort_key(value: str) -> tuple[int, str]:
    """Minutes since midnight — earliest interview first in roster lists."""
    raw = (value or "").strip()
    if not raw:
        return (24 * 60 + 1, "")
    s = re.sub(r"\s+", " ", raw.lower().replace(".", ":"))
    s = s.replace("a.m.", "am").replace("p.m.", "pm")

    m = re.match(r"^(\d{1,2}):(\d{2})(?::\d{2})?(?:\s*(am|pm))?$", s)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2))
        ampm = m.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return (hour * 60 + minute, raw)

    m = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)$", s)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        if m.group(3) == "pm" and hour < 12:
            hour += 12
        elif m.group(3) == "am" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return (hour * 60 + minute, raw)

    return (24 * 60, raw)


def _normalize_iso_date(value: str) -> str:
    """YYYY-MM-DD with zero-padded month/day so string sort matches calendar order."""
    raw = _clean_str(value)[:10]
    if not raw:
        return ""
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", raw)
    if not m:
        return raw
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _slot_chronological_sort_key(row: dict) -> tuple:
    """Earliest interview first — date, then time of day, then name."""
    day = _normalize_iso_date(row.get("date") or "")
    time_mins = _interview_time_sort_key(row.get("time") or "")[0]
    return (day, time_mins, (row.get("name") or "").lower())


def normalise_interview_clock(value: str) -> str:
    """A slot time as the schema promises it: "HH:MM", 24 hour.

    The roster stored whatever was typed. Production held a 3pm and a 4pm,
    booked by hand for the same afternoon, and every reader that parses rather
    than sorts -- the exact-schedule match in the calendar recovery report, the
    "had this started?" guard on missed-interview mail, anything using
    strptime -- silently failed on them while the sort key coped. Sorting was
    never the contract; the shape is.

    Anything unreadable is handed back as it came, so no import loses a value
    it cannot express. `_validate_interview_slot_times` is where a booking
    refuses one.
    """
    raw = _clean_str(value)
    if not raw:
        return ""
    minutes = _interview_time_sort_key(raw)[0]
    if minutes >= 24 * 60:
        return raw
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _slot_range_minutes(time: str, time_end: str = "") -> tuple[int, int] | None:
    """Start/end minutes since midnight; default 1hr when end missing or invalid."""
    start = _interview_time_sort_key(time or "")[0]
    if start >= 24 * 60:
        return None
    end = _interview_time_sort_key(time_end or "")[0]
    if end >= 24 * 60 or not (time_end or "").strip() or end <= start:
        end = start + 60
    return start, end


def _slot_ranges_overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _interview_slot_still_upcoming(
    date_str: str,
    time: str,
    time_end: str = "",
    *,
    now: float | None = None,
) -> bool:
    """True when the slot end (IST) is still in the future — hides completed interviews."""
    from core.ist_time import ist_now

    day = (date_str or "").strip()[:10]
    if len(day) != 10:
        return True
    rng = _slot_range_minutes(time, time_end)
    if not rng:
        return True
    end_min = rng[1]
    try:
        y, m, d = int(day[:4]), int(day[5:7]), int(day[8:10])
    except ValueError:
        return True
    from datetime import timedelta

    now_dt = ist_now(now)
    try:
        midnight = now_dt.replace(year=y, month=m, day=d, hour=0, minute=0, second=0, microsecond=0)
    except ValueError:
        return True
    # Added as minutes, not set as hour/minute: a slot from 23:30 (or with no end
    # time after 23:00) ends at 24:00 or later, and replace(hour=24) raised,
    # taking the whole Confirmed slots / Daily Ops listing down with it.
    slot_end = midnight + timedelta(minutes=end_min)
    return now_dt < slot_end


def _filter_upcoming_only_rows(rows: list[dict]) -> list[dict]:
    """Daily ops Upcoming tab — pending slots only (exclude resolved attendance)."""
    out: list[dict] = []
    for row in rows:
        # Any stored status is a resolved one. Naming four of them left a
        # Re-Service row sitting in Upcoming as though nothing had happened to
        # it, which is the same omission the counters had.
        if row_interview_attendance_status(row) in INTERVIEW_ATTENDANCE_STATUSES:
            continue
        # A row replaced by another booking carries no status of its own, and
        # the interview it describes is not the one being sat.
        if not slot_still_stands(row):
            continue
        out.append(row)
    out.sort(key=_slot_chronological_sort_key)
    return out


def _split_pending_interviews_by_slot_phase(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Pending rows split into scheduled (slot not ended) vs awaiting status update."""
    scheduled: list[dict] = []
    awaiting: list[dict] = []
    for raw in rows:
        if row_interview_attendance_status(raw) or not slot_still_stands(raw):
            continue
        row = dict(raw)
        slot_date = (row.get("date") or "").strip()[:10]
        slot_time = (row.get("time") or "").strip()
        slot_end = (row.get("time_end") or "").strip()
        still = _interview_slot_still_upcoming(slot_date, slot_time, slot_end)
        row["slot_phase"] = "scheduled" if still else "awaiting_status"
        if still:
            scheduled.append(row)
        else:
            awaiting.append(row)
    scheduled.sort(key=_slot_chronological_sort_key)
    awaiting.sort(key=_slot_chronological_sort_key)
    return scheduled, awaiting


def find_interview_slot_conflicts(
    date: str,
    time: str,
    time_end: str = "",
    *,
    exclude_candidate_id: str | None = None,
    attendee: str | None = None,
) -> list[dict]:
    """Confirmed slots on the same day that overlap the proposed time range.

    A clash is a clash for *a person*. Two candidates interviewed at the same
    hour by two different attendees are not competing for anything, and
    blocking one of them loses a real interview to a scheduling rule that was
    never about the schedule.

    So when the caller says who will attend, only that attendee's slots count.
    When it does not — or when either side's attendee is unknown — every
    overlap still counts, because an unattributed clash is exactly the case
    where guessing is unsafe. Existing callers that pass no attendee therefore
    behave exactly as before.
    """
    day = _clean_str(date)[:10]
    if len(day) != 10:
        return []
    proposed = _slot_range_minutes(time, time_end)
    if not proposed:
        return []
    exclude = _clean_str(exclude_candidate_id or "")
    wanted_attendee = _clean_str(attendee or "").casefold()
    conflicts: list[dict] = []
    for raw in _load().get("candidates") or []:
        if raw.get("stage") in {"dropped", "fail"}:
            continue
        # A cancelled interview keeps its schedule but not its hour: holding
        # the time against a new booking would lose a real interview to a slot
        # nobody is sitting.
        if not slot_still_stands(raw):
            continue
        cid = _clean_str(raw.get("id") or "")
        if exclude and cid == exclude:
            continue
        slot_date = _clean_str(raw.get("date") or "")[:10]
        if slot_date != day:
            continue
        existing = _slot_range_minutes(raw.get("time") or "", raw.get("time_end") or "")
        if not existing or not _slot_ranges_overlap(proposed, existing):
            continue
        row = _with_computed(raw)
        existing_attendee = row_interview_attendee(row)
        if wanted_attendee and _clean_str(existing_attendee).casefold() and _clean_str(existing_attendee).casefold() != wanted_attendee:
            # Different people, same hour — not a clash.
            continue
        conflicts.append({
            "id": cid,
            "name": row.get("name") or "",
            "date": slot_date,
            "time": row.get("time") or "",
            "time_end": row.get("time_end") or "",
            "interview_attendee": existing_attendee,
        })
    conflicts.sort(
        key=lambda r: (
            _interview_time_sort_key(r.get("time") or "")[0],
            (r.get("name") or "").lower(),
        ),
    )
    return conflicts


class SlotBookedError(ValueError):
    """Raised when a new slot overlaps an existing confirmed interview."""

    def __init__(
        self,
        *,
        date: str,
        time: str,
        time_end: str,
        conflicts: list[dict],
    ):
        self.date = date
        self.time = time
        self.time_end = time_end
        self.conflicts = conflicts
        if len(conflicts) == 1:
            who = conflicts[0].get("name") or "another candidate"
            super().__init__(f"This interview slot is already booked — {who} has this time.")
        else:
            names = ", ".join(c.get("name") or "Unknown" for c in conflicts[:3])
            if len(conflicts) > 3:
                names = f"{names} (+{len(conflicts) - 3} more)"
            super().__init__(f"This interview slot is already booked — overlaps with {names}.")


class SlotNotPersistedError(ValueError):
    """Raised when a booking call returned but storage does not hold the slot.

    A booking that is not durably stored must never be reported as booked. The
    corruption this guards against was silent precisely because the in-memory
    return value looked correct while the stored row had been overwritten.
    """

    def __init__(self, *, candidate_id: str, date: str, time: str, time_end: str, stored: dict | None):
        self.candidate_id = candidate_id
        self.date = date
        self.time = time
        self.time_end = time_end
        self.stored = stored
        if stored is None:
            detail = "the booking row is missing from storage"
        else:
            detail = (
                "stored slot is "
                f"{stored.get('date') or 'no date'} "
                f"{stored.get('time') or 'no time'}-{stored.get('time_end') or 'no end'} "
                f"confirmed={bool(stored.get('slot_confirmed'))}"
            )
        super().__init__(
            f"Interview slot {date} {time}-{time_end} was not persisted for "
            f"candidate {candidate_id} — {detail}."
        )


def slot_row_matches(row: dict | None, *, date: str, time: str, time_end: str) -> bool:
    """True when a stored row really holds this confirmed slot."""
    if not isinstance(row, dict):
        return False
    # Compared as times, not as strings: the row stores the canonical "HH:MM"
    # and a caller may be holding the "02:00 PM" it submitted.
    return (
        _clean_str(row.get("date"))[:10] == _clean_str(date)[:10]
        and normalise_interview_clock(row.get("time")) == normalise_interview_clock(time)
        and normalise_interview_clock(row.get("time_end")) == normalise_interview_clock(time_end)
        and _coerce_bool(row.get("slot_confirmed"))
    )


def assert_slot_persisted(candidate_id: str, *, date: str, time: str, time_end: str = "") -> dict:
    """Re-read past every cache and prove the slot survived the write."""
    cid = _clean_str(candidate_id)
    stored = next(
        (
            r for r in (_load(force=True).get("candidates") or [])
            if isinstance(r, dict) and str(r.get("id") or "") == cid
        ),
        None,
    )
    if not slot_row_matches(stored, date=date, time=time, time_end=time_end):
        raise SlotNotPersistedError(
            candidate_id=cid, date=date, time=time, time_end=time_end, stored=stored,
        )
    return _with_computed(stored)


class PaymentDueError(ValueError):
    """Raised when a candidate with dues must upload payment proof before booking."""

    def __init__(self, *, name: str, balance_due: int, needs_proof: bool = True, message: str = ""):
        self.name = name
        self.balance_due = balance_due
        self.needs_proof = needs_proof
        if message:
            msg = message
        elif needs_proof:
            msg = (
                f"₹{balance_due:,} payment is pending for {name}. "
                "Upload your payment screenshot first, then book the interview slot."
            )
        else:
            msg = (
                f"₹{balance_due:,} payment is pending for {name}. "
                "Please pay your handler before booking an interview slot."
            )
        super().__init__(msg)


PAYMENT_PROOF_MAX_AGE_HOURS = 12


def _proof_uploaded_recently(entry: dict, max_hours: int = PAYMENT_PROOF_MAX_AGE_HOURS) -> bool:
    raw = (entry.get("uploaded_at") or "").strip()
    if not raw:
        return False
    try:
        ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - ts <= timedelta(hours=max_hours)
    except ValueError:
        return False


def _best_row_for_slot_name(name: str) -> dict | None:
    """Representative in-progress profile row for public slot / proof actions."""
    canon = canonical_candidate_name(_clean_str(name))
    key = _normalise_candidate_name_key(canon)
    if not key:
        return None
    rows = [
        r for r in list_candidates(stage="in_progress", month="all")
        if _normalise_service_type(r.get("service_type"), r) != "round_wise"
    ]
    best: dict | None = None
    for row in rows:
        if _normalise_candidate_name_key(row.get("name") or "") != key:
            continue
        if best is None or _slot_picker_row_score(row, prefer_react_js=True) > _slot_picker_row_score(
            best, prefer_react_js=True
        ):
            best = row
    if best:
        return best
    for row in list_candidates(stage="in_progress", month="all"):
        if _normalise_candidate_name_key(row.get("name") or "") == key:
            return row
    return None


def candidate_id_for_slot_name(name: str) -> str | None:
    row = _best_row_for_slot_name(name)
    cid = (row or {}).get("id")
    return str(cid) if cid else None


def _round_wise_pending_payment_row(name: str) -> dict | None:
    """Return the current unpaid, unbooked round ledger row for a name."""
    canon = canonical_candidate_name(_clean_str(name))
    key = _normalise_candidate_name_key(canon)
    if not key:
        return None
    matches: list[dict] = []
    for row in list_candidates(stage="all", month="all"):
        if _normalise_candidate_name_key(row.get("name") or "") != key:
            continue
        if _normalise_service_type(row.get("service_type"), row) != "round_wise":
            continue
        computed = _with_computed(row)
        if _candidate_has_confirmed_slot(computed):
            continue
        expected = effective_expected_payment(computed)
        paid = int(computed.get("payment") or 0)
        if max(0, expected - paid) <= 0:
            continue
        matches.append(computed)
    if not matches:
        return None
    return max(matches, key=lambda row: _clean_str(row.get("created_at") or row.get("updated_at")))


def round_wise_payment_due_for_name(name: str) -> int:
    """Amount due for the next round, independent of old/profile balances."""
    pending = _round_wise_pending_payment_row(name)
    if pending:
        return max(0, effective_expected_payment(pending) - int(pending.get("payment") or 0))
    return baseline_for_service("round_wise")


def _round_wise_identity_source(name: str, *, exclude_id: str = "") -> dict | None:
    """Best existing same-name row from which a new round inherits identity."""
    key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
    if not key:
        return None
    matches = [
        row
        for row in list_candidates(stage="all", month="all")
        if str(row.get("id") or "") != str(exclude_id or "")
        and _normalise_candidate_name_key(row.get("name") or "") == key
        and (
            candidate_phone_identity(row.get("phone"))
            or _clean_str(row.get("reference"))
            or canonical_technology(row.get("technology")) not in {"", "Unspecified"}
        )
    ]
    if not matches:
        return None
    return max(
        matches,
        key=lambda row: (
            int(bool(candidate_phone_identity(row.get("phone"))))
            + int(bool(_clean_str(row.get("reference"))))
            + int(canonical_technology(row.get("technology")) not in {"", "Unspecified"}),
            int(row.get("payment") or 0),
            _clean_str(row.get("updated_at") or row.get("created_at")),
        ),
    )


def ensure_round_wise_payment_row(
    name: str,
    *,
    phone: str,
    technology: str,
    interview_round: str,
    allow_incomplete: bool = False,
) -> dict:
    """Create/reuse the unpaid round row before payment verification.

    First-time round-wise candidates are intentionally allowed on the public
    booking form.  The payment engine and proof store therefore need a stable
    candidate ID before either writes audit data.
    """
    canon = canonical_candidate_name(_clean_str(name))
    if not canon:
        raise ValueError("Enter your name")
    phone_key = candidate_phone_identity(phone)
    if not phone_key and not allow_incomplete:
        raise ValueError("Enter a valid phone number")
    tech = canonical_technology(_clean_str(technology))
    if (not tech or tech == "Unspecified") and not allow_incomplete:
        raise ValueError("Select the technology for this round")
    round_label = bookable_interview_round(interview_round)
    if not round_label and not allow_incomplete:
        raise ValueError("Select the interview round")

    pending = _round_wise_pending_payment_row(canon)
    identity_source = _round_wise_identity_source(
        canon,
        exclude_id=str((pending or {}).get("id") or ""),
    )
    if not phone_key and identity_source:
        inherited_phone = _clean_str(identity_source.get("phone"))
        phone_key = candidate_phone_identity(inherited_phone)
        if phone_key:
            phone = inherited_phone
    if (not tech or tech == "Unspecified") and identity_source:
        inherited_tech = canonical_technology(identity_source.get("technology"))
        if inherited_tech not in {"", "Unspecified"}:
            tech = inherited_tech
    inherited_reference = _clean_str((identity_source or {}).get("reference"))

    if pending:
        patch = {}
        if phone_key and candidate_phone_identity(pending.get("phone")) != phone_key:
            patch["phone"] = _clean_str(phone)
        if tech and tech != "Unspecified" and canonical_technology(pending.get("technology")) != tech:
            patch["technology"] = tech
        if inherited_reference and not _clean_str(pending.get("reference")):
            patch["reference"] = inherited_reference
        if round_label and normalise_interview_round(pending.get("interview_round")) != round_label:
            patch["interview_round"] = round_label
        if patch:
            pending = update_candidate(
                str(pending["id"]),
                patch,
                allow_slot_without_rules=True,
            ) or pending
        return pending

    return create_candidate(
        {
            "name": canon,
            "phone": _clean_str(phone),
            "technology": tech or "Unspecified",
            "reference": inherited_reference,
            "interview_round": round_label,
            "service_type": "round_wise",
            "interview_scope": "external",
            "stage": "in_progress",
            "task": "in_progress",
            "payment": 0,
            "expected_payment": baseline_for_service("round_wise"),
            "slot_confirmed": False,
        },
        allow_slot_without_rules=True,
    )


def _payment_proof_owner_for_slot_name(
    name: str,
    payment_proof_id: str | None,
) -> tuple[dict, tuple[Path, dict]] | None:
    """Find a proof across every same-name ledger row, not only the display row."""
    proof_id = _clean_str(payment_proof_id)
    key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
    if not proof_id or not key:
        return None
    for row in list_candidates(stage="all", month="all"):
        if _normalise_candidate_name_key(row.get("name") or "") != key:
            continue
        cid = _clean_str(row.get("id"))
        if not cid:
            continue
        hit = get_proof(cid, proof_id)
        if hit:
            return row, hit
    return None


def _in_progress_balance_rows(_data: dict) -> list[dict]:
    return [_with_computed(r) for r in list_candidates(stage="in_progress", month="all")]


def profile_phone_identities(name: str, candidate_id: str = "") -> set[str]:
    """Every phone on file for this profile, normalised (`candidate_phone_identity`).

    The rows are the ones its balance is read from (`merged_balance_due_for_name`):
    every in-progress, non-round-wise row with this name, plus the chosen row.
    The public booking page asks for one of these before it shows a signed-out
    visitor the profile's balance (11 Dec 2026). Empty when none is recorded.
    """
    key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
    phones: set[str] = set()
    if key:
        for row in list_candidates(stage="in_progress", month="all"):
            if (
                _normalise_candidate_name_key(row.get("name") or "") == key
                and _normalise_service_type(row.get("service_type"), row) != "round_wise"
            ):
                phones.add(candidate_phone_identity(row.get("phone")))
    cid = _clean_str(candidate_id)
    if cid:
        row = get_candidate(cid)
        if row and _normalise_candidate_name_key(canonical_candidate_name(row.get("name") or "")) == key:
            phones.add(candidate_phone_identity(row.get("phone")))
    phones.discard("")
    return phones


def merged_balance_due_for_name(name: str, rows: list[dict] | None = None) -> int:
    """Outstanding balance once per profile — merged slot clones."""
    canon = canonical_candidate_name(_clean_str(name))
    if not canon or is_free_service_candidate(canon):
        return 0
    key = _normalise_candidate_name_key(canon)
    if not key:
        return 0
    if rows is None:
        rows = _snapshot_memo("in_progress_balance_rows", _in_progress_balance_rows)
        if rows is None:
            rows = _in_progress_balance_rows(_load())
    else:
        rows = [_with_computed(r) for r in rows]
    profile_rows = [
        r for r in rows
        if _normalise_candidate_name_key(r.get("name") or "") == key
        and _normalise_service_type(r.get("service_type"), r) != "round_wise"
    ]
    if not profile_rows:
        profile_rows = [
            r for r in rows
            if _normalise_candidate_name_key(r.get("name") or "") == key
        ]
    if not profile_rows:
        return 0
    if len(profile_rows) == 1 and _normalise_service_type(profile_rows[0].get("service_type"), profile_rows[0]) == "round_wise":
        rep = profile_rows[0]
    else:
        rep = _merge_profile_rows_for_pending(profile_rows)
    balance = int(rep.get("balance_due") or 0)
    if balance <= 0:
        expected = effective_expected_payment(rep)
        paid = int(rep.get("payment") or 0)
        balance = max(0, expected - paid)
    return balance


def payment_pending_booking_message(due: int) -> str:
    """What a later booking is told while money is owed (owner's wording, 11 Oct)."""
    return f"₹{int(due):,} payment pending. Clear the balance to book another interview slot."


@lru_cache(maxsize=4096)
def _booking_name_key(name: str) -> str:
    return _normalise_candidate_name_key(canonical_candidate_name(name))


def _booked_slot_counts(data: dict) -> dict[str, int]:
    """Standing profile bookings per candidate name key, over one snapshot."""
    counts: dict[str, int] = {}
    for row in data.get("candidates") or []:
        if not isinstance(row, dict):
            continue
        if _normalise_service_type(row.get("service_type"), row) == "round_wise":
            continue
        if not slot_still_stands(row):
            continue
        key = _booking_name_key(_clean_str(row.get("name")))
        if key:
            counts[key] = counts.get(key, 0) + 1
    return counts


def profile_booked_slot_count(name: str) -> int:
    """Interviews this profile candidate has booked that stand or took place.

    Read from the stored rows, so a row being confirmed right now is not yet
    counted. A cancelled, released or superseded booking does not count.

    Every row's computed fields ask this, so a read of the whole store used to
    walk the whole store once per row: 1.5 s for the Candidates list, 5 s for
    its stats and 21 s for the booking form's name list on 286 rows. Inside one
    read (`shared_read_snapshot`) the counts are taken once."""
    key = _booking_name_key(_clean_str(name))
    if not key:
        return 0
    counts = _snapshot_memo("booked_slot_counts", _booked_slot_counts)
    if counts is None:
        counts = _booked_slot_counts(_load())
    return counts.get(key, 0)


def booking_payment_lock(name: str, *, due: int | None = None) -> dict:
    """The one payment rule for booking a profile candidate's interview slot.

    * First slot: may be booked with a balance pending; the amount is shown as
      a reminder.
    * Second and later slots: refused while anything is outstanding, and
      allowed again as soon as verified payments bring the balance to 0.

    Used by the public booking form and /bookings/confirm, the dashboard's
    booking API, slot confirmation and booking from interview emails, so no
    path books around it. Round-wise rounds keep their per-round tariff rule.
    """
    owed = max(0, int(merged_balance_due_for_name(name) if due is None else due or 0))
    prior = profile_booked_slot_count(name)
    first = prior == 0
    blocked = (not first) and owed > 0
    return {
        "balance_due": owed,
        "prior_slots": prior,
        "first_slot": first,
        "blocked": blocked,
        "message": payment_pending_booking_message(owed) if blocked else "",
        "reminder": f"₹{owed:,} payment pending." if first and owed > 0 else "",
    }


def public_booking_payment_requirement(
    *,
    service_type: str,
    name: str = "",
    phone: str = "",
    candidate_id: str = "",
    interview_round: str = "",
) -> dict:
    """What a public slot booking must pay, and whether a proof is required.

    The single authority for the amount. The upload boundary verifies against
    it, /bookings/confirm enforces it, and the booking form asks it rather than
    deriving a figure of its own — which is how round-wise came to display a
    profile balance while the backend charged the round-wise tariff.

    The two services price differently and always have. Round-wise is a flat
    per-round tariff (`baseline_for_service`), owed on every round regardless of
    any profile balance; `merged_balance_due_for_name` deliberately excludes
    round-wise rows and answers a different question. Profile service bills the
    outstanding profile balance. Either is waived by an unused Re-Service grant,
    matching the waiver confirm already applies.
    """
    normalized_service = "round_wise" if _clean_str(service_type) == "round_wise" else "profile_service"
    if find_re_service_grant(
        name=name,
        phone=phone,
        interview_round=interview_round,
        candidate_id=candidate_id,
    ):
        return {
            "service_type": normalized_service,
            "payment_required": False,
            "amount_due": 0,
            "re_service": True,
        }
    if normalized_service == "round_wise":
        amount = max(0, int(baseline_for_service("round_wise") or 0))
        # Round-wise is payable per round, so a proof is always required. This
        # is the rule /bookings/confirm already enforces by refusing a
        # round-wise booking that carries no verified proof.
        return {
            "service_type": normalized_service,
            "payment_required": True,
            "amount_due": amount,
            "re_service": False,
        }
    amount = max(0, int(merged_balance_due_for_name(name) or 0)) if _clean_str(name) else 0
    # The first interview may be booked with the balance pending (shown as a
    # reminder); a later one needs the balance cleared first.
    lock = booking_payment_lock(name, due=amount) if _clean_str(name) else {
        "first_slot": True, "blocked": False, "message": "", "reminder": "",
    }
    return {
        "service_type": normalized_service,
        "payment_required": bool(lock["blocked"]),
        "amount_due": amount,
        "re_service": False,
        "first_slot": bool(lock["first_slot"]),
        "booking_blocked": bool(lock["blocked"]),
        "message": lock["message"] or lock["reminder"],
    }


def slot_booking_payment_block_reason(
    name: str,
    *,
    payment_proof_id: str | None = None,
    require_payment_proof: bool = False,
    phone: str = "",
    interview_round: str = "",
) -> str | None:
    """None if the candidate may book; else human-readable payment blocker."""
    # One admin-granted free re-interview: no dues, no receipt, no expiry check.
    if candidate_is_re_service_eligible(
        name=name, phone=phone, interview_round=interview_round
    ):
        return None
    due = merged_balance_due_for_name(name)
    if due <= 0 and not require_payment_proof:
        return None
    if not require_payment_proof:
        lock = booking_payment_lock(name, due=due)
        if lock["first_slot"]:
            # The first interview may be booked with the balance still pending.
            return None
        if not payment_proof_id:
            return lock["message"]
    canon = canonical_candidate_name(_clean_str(name))
    if not payment_proof_id:
        if require_payment_proof and due <= 0:
            return "Upload a verified payment screenshot before booking this round."
        return (
            f"₹{due:,} payment is pending for {canon or name}. "
            "Upload your payment screenshot first, then book the interview slot."
        )
    owner = _payment_proof_owner_for_slot_name(name, payment_proof_id)
    if not owner:
        return "Payment screenshot not found — upload it again before booking."
    _owner_row, hit = owner
    _path, entry = hit
    if _is_slot_screenshot_proof(entry):
        return "Upload a payment screenshot — an interview invite cannot be used as payment proof."
    from features.payment_verification_engine import stored_proof_is_booking_eligible
    if not stored_proof_is_booking_eligible(entry):
        return (
            "This receipt is not a verified company or registered-referrer payment. "
            "Upload a valid receipt or wait for authorized review."
        )
    if not _proof_uploaded_recently(entry):
        return (
            "Your payment screenshot has expired — upload a fresh payment screenshot, "
            "then book the interview slot."
        )
    return None


def _idempotent_round_wise_duplicate(name: str, fraud_check: dict) -> dict | None:
    """Reuse a recent verified proof for the same still-unbooked round."""
    key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
    if not key:
        return None
    rows_by_id = {
        str(row.get("id") or ""): row
        for row in (_load(force=True).get("candidates") or [])
        if isinstance(row, dict) and row.get("id")
    }
    from features.payment_verification_engine import stored_proof_is_booking_eligible

    for match in fraud_check.get("duplicate_matches") or []:
        cid = str(match.get("candidate_id") or "")
        proof_id = str(match.get("proof_id") or "")
        row = rows_by_id.get(cid)
        if not row or not proof_id:
            continue
        if _normalise_candidate_name_key(row.get("name") or "") != key:
            continue
        if _normalise_service_type(row.get("service_type"), row) != "round_wise":
            continue
        if _candidate_has_confirmed_slot(row):
            continue
        hit = get_proof(cid, proof_id)
        if not hit:
            continue
        _path, proof = hit
        if not stored_proof_is_booking_eligible(proof):
            continue
        if not _proof_uploaded_recently(proof):
            continue
        return {"candidate_id": cid, "row": row, "proof": proof}
    return None


def public_add_payment_proof_for_name(
    name: str,
    *,
    data: bytes,
    original_name: str,
    mime_type: str,
    note: str = "",
    extraction: dict | None = None,
    service_type: str = "",
) -> dict:
    """Attach a payment screenshot from the public submit-slot page.

    Also updates the received amount after centralized Ollama verification.
    """
    canon = canonical_candidate_name(_clean_str(name))
    if not canon:
        raise ValueError("Enter your name")
    is_round_wise = _normalise_service_type(service_type, {}) == "round_wise"
    pending = _round_wise_pending_payment_row(canon) if is_round_wise else None
    if is_round_wise:
        cid = str((pending or {}).get("id") or "")
        due = (
            max(0, effective_expected_payment(pending) - int(pending.get("payment") or 0))
            if pending
            else baseline_for_service("round_wise")
        )
    else:
        due = merged_balance_due_for_name(canon)
        cid = candidate_id_for_slot_name(canon)
    if due <= 0:
        raise ValueError("No payment due — you can book your interview slot directly.")
    if not cid:
        raise ValueError(
            "Round-wise candidate details were not saved. "
            "Re-enter the name, phone number, technology, and interview round."
            if is_round_wise
            else "Candidate not found — contact your coordinator."
        )
    engine_result = dict(extraction or {})
    if (
        engine_result.get("verification_engine")
        not in {"central_payment_verification_v1", "central_payment_verification_v2"}
        or not engine_result.get("booking_eligible")
    ):
        reasons = list(engine_result.get("deterministic_reasons") or [])
        raise ValueError(
            " ".join(reasons)
            or "This receipt is not a verified payment to the company account."
        )
    caption = _clean_str(note)[:200]
    if not caption:
        caption = f"Payment proof · ₹{due:,} due · submit-slot"
    from features.payment_fraud_detection import assess_payment_proof
    fraud_check = assess_payment_proof(data, extraction, candidate_id=cid, candidate_name=canon)
    if fraud_check["decision"] == "rejected":
        duplicate = _idempotent_round_wise_duplicate(canon, fraud_check) if is_round_wise else None
        if duplicate:
            return {
                "candidate_id": duplicate["candidate_id"],
                "proof_id": duplicate["proof"]["id"],
                "proof": duplicate["proof"],
                "balance_due": 0,
                "fraud_check": {**fraud_check, "decision": "idempotent", "verified": True},
                "name": canon,
                "reused_existing_proof": True,
            }
        match = (fraud_check.get("duplicate_matches") or [{}])[0]
        duplicate_name = match.get("candidate_name") or "another candidate"
        raise ValueError(f"Duplicate payment proof already used for {duplicate_name}.")
    entry = add_payment_proof(
        cid,
        data=data,
        original_name=original_name,
        mime_type=mime_type,
        note=caption,
        metadata={
            "sha256": fraud_check["sha256"],
            "fraud_decision": fraud_check["decision"],
            "fraud_reasons": fraud_check["reasons"],
            "fraud_warnings": fraud_check["warnings"],
            "fraud_checked_at": fraud_check["checked_at"],
            "utr_number": str(
                engine_result.get("utr_number")
                or engine_result.get("reference_number")
                or engine_result.get("transaction_id")
                or ""
            ),
            "transaction_id": str((extraction or {}).get("transaction_id") or ""),
            "payment_status": engine_result.get("status") or "",
            "company_payment_verified": bool(engine_result.get("company_payment_verified")),
            "booking_eligible": bool(engine_result.get("booking_eligible")),
            "verification_state": engine_result.get("verification_state") or "",
            "receiver_name": engine_result.get("receiver_name") or "",
            "receiver_upi_id": engine_result.get("receiver_upi_id") or "",
            "receiver_phone": engine_result.get("receiver_phone") or "",
            "receiver_account": engine_result.get("receiver_account") or "",
            "receiver_type": engine_result.get("receiver_type") or "company",
            "verified_amount": int(engine_result.get("amount") or 0),
            "ledger_entry_id": engine_result.get("ledger_entry_id") or "",
            "ledger_action": engine_result.get("ledger_action") or "",
            "ledger_status": engine_result.get("ledger_status") or "",
            "payment_id": engine_result.get("payment_id") or "",
            "evidence_id": engine_result.get("evidence_id") or "",
            "entitlement_id": engine_result.get("entitlement_id") or "",
            "payment_scope": engine_result.get("payment_scope") or "",
            "source_module": engine_result.get("source_module") or "",
        },
    )
    if entry is None:
        raise ValueError("Could not save payment screenshot — try again")
    # Auto-update received amount: add the due amount to payment
    # (since validation already confirmed the proof covers the full due)
    try:
        _auto_increment_payment_on_proof(cid, due)
    except Exception:
        pass  # Don't fail the upload if auto-update fails
    new_due = 0 if is_round_wise else merged_balance_due_for_name(canon)
    return {
        "candidate_id": cid,
        "proof_id": entry["id"],
        "proof": entry,
        "balance_due": new_due,
        "fraud_check": fraud_check,
        "name": canon,
    }


def _auto_increment_payment_on_proof(cid: str, amount_proven: int) -> None:
    """Add the proven amount to the candidate's received payment field."""
    data = _load(force=True)
    rows = data.get("candidates") or []
    for i, row in enumerate(rows):
        if row.get("id") == cid:
            current_payment = int(row.get("payment") or 0)
            expected = effective_expected_payment(row)
            new_payment = min(current_payment + amount_proven, expected)
            if new_payment > current_payment:
                rows[i] = dict(row)
                rows[i]["payment"] = new_payment
                rows[i]["updated_at"] = _now_iso()
                data["candidates"] = rows
                _save(data)
            return

def _resolve_public_slot_conflicts(
    *,
    candidate_name: str,
    date: str,
    time: str,
    time_end: str,
    exclude_candidate_id: str | None = None,
) -> None:
    """Apply booking priority: low-priority names yield slots to everyone else."""
    conflicts = find_interview_slot_conflicts(
        date, time, time_end, exclude_candidate_id=exclude_candidate_id,
    )
    # This person's own bookings at this hour are not a conflict for another
    # candidate to win or lose: whether one is the same interview is decided
    # by the one booking rule (`find_duplicate_booking`), and a genuinely
    # different interview of theirs may share the hour (12 Oct). The priority
    # rule below still settles the hour between different candidates.
    own_key = _normalise_candidate_name_key(canonical_candidate_name(candidate_name))
    conflicts = [
        c for c in conflicts
        if not own_key or _normalise_candidate_name_key(c.get("name") or "") != own_key
    ]
    if not conflicts:
        return

    if is_low_priority_slot_booker(candidate_name):
        raise SlotBookedError(
            date=date,
            time=time,
            time_end=time_end,
            conflicts=conflicts,
        )

    blocking = [
        c for c in conflicts
        if not is_low_priority_slot_booker(c.get("name") or "")
    ]
    bumpable = [
        c for c in conflicts
        if is_low_priority_slot_booker(c.get("name") or "")
    ]

    if blocking:
        raise SlotBookedError(
            date=date,
            time=time,
            time_end=time_end,
            conflicts=blocking,
        )

    for row in bumpable:
        cancel_interview_slot(candidate_id=row["id"])


def filter_values(value: Any) -> list[str]:
    """The values chosen for one Daily Ops filter field, as a clean list.

    A field may arrive as one string (older callers, a single choice) or as a
    list (the multi-select panel sends `round=HR&round=L2`). Anything else --
    a route called as a plain function hands over its unfilled `Query(...)`
    default -- means nothing was chosen. Blank entries are dropped and
    duplicates kept once, in the order given.
    """
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        items = [item for item in value if isinstance(item, str)]
    else:
        return []
    seen: list[str] = []
    for item in items:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _row_matches_round_filter(row: dict, round_keys: set[str]) -> bool:
    label = normalise_interview_round(row.get("interview_round"))
    if label and label in round_keys:
        return True
    if ROUND_FILTER_NEEDS_REVIEW in round_keys and not label and not booking_has_no_round(row):
        return True
    return ROUND_FILTER_OTHER in round_keys and label not in STANDARD_INTERVIEW_ROUNDS


def _filter_interview_rows(
    rows: list[dict],
    *,
    viewer_reference: str | None = None,
    filter_attendee: str | list[str] | None = None,
    filter_search: str | None = None,
    filter_channel: str | None = None,
    filter_round: str | list[str] | None = None,
    filter_technology: str | list[str] | None = None,
    filter_designation: str | list[str] | None = None,
    filter_candidate: str | list[str] | None = None,
) -> list[dict]:
    """Narrow interview rows by the Daily Ops filters.

    Several values in one field are alternatives (Level HR or L2 or L3);
    different fields must all match (that level AND that attendee).
    """
    attendee_keys = {value.lower() for value in filter_values(filter_attendee)}
    search_filter = (filter_search or "").strip() if isinstance(filter_search, str) else ""
    candidate_keys = {
        key for key in (candidate_filter_key(value) for value in filter_values(filter_candidate)) if key
    }
    channel_filter = (filter_channel or "").strip().lower() if isinstance(filter_channel, str) else ""
    # Daily Ops is a shared operations roster.  Do not hide another
    # handler's booked interview from a handler session; every authenticated
    # operator needs the same live schedule as admin.
    if attendee_keys:
        rows = [
            r for r in rows
            if _reference_key(row_interview_attendee(r)) in attendee_keys
        ]
    if search_filter:
        rows = [
            r for r in rows
            if candidate_matches_search(r.get("name") or "", search_filter)
        ]
    # A selected candidate is exact: those people's rows and nobody else's.
    if candidate_keys:
        rows = [
            r for r in rows
            if candidate_filter_key(r.get("name") or "") in candidate_keys
        ]
    if channel_filter and channel_filter != "all":
        if channel_filter == "round_wise":
            rows = [
                r for r in rows
                if _normalise_service_type(r.get("service_type"), r) == "round_wise"
            ]
        elif channel_filter in {"profile", "profile_service"}:
            rows = [
                r for r in rows
                if _normalise_service_type(r.get("service_type"), r) != "round_wise"
            ]

    # Round filter — normalize both the filter values and each row's round.
    # A value that names no known round matches nothing rather than everything.
    # "Others" selects every row whose round is not one of the standard six:
    # none recorded, Assessment, or any other label.
    round_values = filter_values(filter_round)
    if round_values:
        round_keys = set()
        for value in round_values:
            alias = _ROUND_FILTER_ALIASES.get(value.strip().lower())
            round_keys.add(alias or normalise_interview_round(value) or value)
        rows = [r for r in rows if _row_matches_round_filter(r, round_keys)]

    # Technology filter -- compared case-insensitively on the same label the
    # Profile list shows (row_candidate_technology), so every profile offered
    # there selects exactly the rows counted under it. Comparing the raw stored
    # value missed rows whose label is derived (a Tool candidate with no
    # technology is listed under TOOL_PROFILE_CANDIDATE_TECHNOLOGY).
    tech_values = filter_values(filter_technology)
    if tech_values:
        tech_keys = {canonical_technology(value).lower() for value in tech_values}
        rows = [
            r for r in rows
            if row_candidate_technology(r).lower() in tech_keys
        ]
    # Designation filter -- by taxonomy id (features/designation_taxonomy.json),
    # matching the designation each row shows, provisional ones included.
    designation_values = set(filter_values(filter_designation))
    if designation_values:
        rows = [r for r in rows if (r.get("designation_id") or "") in designation_values]

    rows.sort(key=_slot_chronological_sort_key)
    return rows


#: An interview further ahead than this is taken to be a mistyped year. On
#: 11 Oct three confirmed slots sat in 2027 (8-14 months ahead of when they were
#: logged): attendance cannot be recorded on a future slot, and a standing one
#: counts toward the second-slot payment lock. Nothing books that far out.
INTERVIEW_DATE_MAX_DAYS_AHEAD = 180


def interview_date_problem(value: Any, *, today: Any = None) -> str | None:
    """Why this interview date cannot be saved, or None. Only the far future is
    refused here; an unparseable or past date is left to the existing checks."""
    from datetime import date, timedelta

    try:
        day = date.fromisoformat(_normalize_iso_date(_clean_str(value)))
    except ValueError:
        return None
    today = today or date.today()
    if day > today + timedelta(days=INTERVIEW_DATE_MAX_DAYS_AHEAD):
        return (
            f"The interview date {day.strftime('%d %b %Y')} is more than "
            f"{INTERVIEW_DATE_MAX_DAYS_AHEAD} days ahead. Check the year."
        )
    return None


def _refuse_far_future_date(new_value: Any, old_value: Any = "") -> None:
    """Refuse a new or changed date that is too far ahead; a date already on
    record is left alone, so an old row can still be edited."""
    new_day = _normalize_iso_date(_clean_str(new_value))
    if not new_day or new_day == _normalize_iso_date(_clean_str(old_value)):
        return
    problem = interview_date_problem(new_day)
    if problem:
        raise ValueError(problem)


def _interview_slot_is_future(row: dict) -> bool:
    from datetime import date

    slot_date = (row.get("date") or "").strip()[:10]
    if len(slot_date) != 10:
        return False
    return slot_date > date.today().isoformat()


@reads_one_snapshot
def interview_monitor(
    from_date: str,
    to_date: str,
    *,
    viewer_reference: str | None = None,
    filter_attendee: str | list[str] | None = None,
    filter_search: str | None = None,
    filter_channel: str | None = None,
    filter_round: str | list[str] | None = None,
    filter_technology: str | list[str] | None = None,
    filter_designation: str | list[str] | None = None,
    include_unconfirmed: bool = False,
    upcoming_only: bool = False,
    unresolved_only: bool = False,
    filter_candidate: str | list[str] | None = None,
    pending_status: bool = False,
) -> dict:
    """All confirmed interview slots in a date range — admin monitor view.

    `unresolved_only` answers a different question: every interview still
    waiting for its outcome, whatever its date. The range is deliberately
    ignored, because an interview nobody closed in May is exactly what this
    view exists to surface and no date filter an operator would think to pick
    contains it. It takes precedence over the two views below.

    `pending_status` is Daily Ops' Pending Status quick filter (11 Dec 2026):
    every sitting whose time has passed with no status recorded, at any age,
    until someone records one. Until then nothing on the page listed them: the
    opening Upcoming view drops a sitting the hour it ends, and the "All
    unresolved" list meant to hold them was no longer reachable, so an
    interview nobody closed simply vanished from Daily Ops.

    `upcoming_only` is the opening view, and it reads every date too: the
    pending sittings still to come at any distance (the 30-day window the page
    asks for used to cut off the rest). Its `awaiting_count` says how many
    ended sittings the Pending Status view holds under the same filters.
    """
    def _read(start: str, end: str) -> list[dict]:
        return _filter_interview_rows(
            _interview_rows_for_range(start, end, include_unconfirmed=include_unconfirmed),
            viewer_reference=viewer_reference,
            filter_attendee=filter_attendee,
            filter_search=filter_search,
            filter_channel=filter_channel,
            filter_round=filter_round,
            filter_technology=filter_technology,
            filter_designation=filter_designation,
            filter_candidate=filter_candidate,
        )

    reads_every_date = unresolved_only or pending_status or upcoming_only
    rows = _read(*(_ALL_TIME_SPAN if reads_every_date else (from_date, to_date)))
    # Always empty since 11 Dec 2026: ended sittings are their own view
    # (`pending_status`), not a list beside Upcoming's. The key stays so an
    # older reader sees "nothing awaiting", not a failure.
    awaiting_rows: list[dict] = []
    awaiting_count = 0
    if unresolved_only:
        # The same unresolved rule Upcoming uses — no stored status and the
        # booking still stands — so a row leaves this list the moment an
        # operator sets its status, and a superseded or cancelled sitting was
        # never in it.
        rows = _filter_upcoming_only_rows(rows)
    elif pending_status:
        # The other half of the same split: ended, no status, any date. It
        # leaves this list only when a status is recorded.
        _still_to_come, rows = _split_pending_interviews_by_slot_phase(rows)
        awaiting_count = len(rows)
    elif upcoming_only:
        # Upcoming is what is still to come: pending sittings whose time has
        # not passed. A sitting whose end time has passed with no status moves
        # to the Pending Status view (8 Dec 2026: an "Ended - awaiting status
        # update" section under Upcoming; 11 Dec: its own quick filter, with
        # its live count on the button), whatever its date, and stays there
        # until a status is recorded. The split is IST time-aware, so it
        # happens on the hour, not at date rollover.
        rows, past_their_time = _split_pending_interviews_by_slot_phase(rows)
        awaiting_count = len(past_their_time)
    counts = _interview_attendance_counts(rows)
    rows = _annotate_resume_missing(annotate_duplicate_bookings(_enrich_interview_rows_with_slot_screenshots(rows)))
    by_date: dict[str, list[dict]] = {}
    by_attendee: dict[str, int] = {}
    for row in rows:
        day = (row.get("date") or "")[:10]
        by_date.setdefault(day, []).append(row)
        att = row_interview_attendee(row)
        by_attendee[att] = by_attendee.get(att, 0) + 1
    start = (from_date or "").strip()[:10]
    end = (to_date or "").strip()[:10]
    if start > end:
        start, end = end, start
    if reads_every_date:
        # Say which span was read, not the one that was asked for and ignored.
        start, end = _ALL_TIME_SPAN
    return {
        "from": start,
        "to": end,
        "unresolved_only": bool(unresolved_only),
        "pending_status": bool(pending_status and not unresolved_only),
        "interviews": rows,
        "awaiting_interviews": awaiting_rows,
        "count": len(rows),
        "awaiting_count": awaiting_count,
        **counts,
        "by_date": {day: by_date[day] for day in sorted(by_date.keys())},
        "by_attendee": dict(sorted(by_attendee.items(), key=lambda kv: kv[0].lower())),
    }


@reads_one_snapshot
def interview_upcoming(
    *,
    days: int = 14,
    filter_search: str | None = None,
    filter_attendee: str | list[str] | None = None,
    filter_channel: str | None = None,
    viewer_reference: str | None = None,
    include_today_pending: bool = True,
    phase: str | None = None,
    lookback_days: int | None = None,
    all_time: bool = False,
) -> dict:
    """Team-wide pending interviews — split by slot phase when requested.

    `lookback_days=None` (the default) reads every unresolved sitting however
    old, the same span Slot Booking and Daily Ops' Pending Status read, so the
    sidebar's pending count reconciles with both. A 30-day lookback silently
    dropped older interviews nobody had closed.

    `all_time` reads every date ahead too: the sidebar's Daily Ops badge counts
    every interview still waiting for a status, the same set Daily Ops lists
    between Upcoming and Pending Status, however old or far off.

    phase:
      - scheduled: slot end still in the future (sidebar upcoming list)
      - awaiting_status: slot finished, attendance not logged yet
      - all / None: both groups combined
    """
    from datetime import date, timedelta

    today = date.today()
    forward_end = (today + timedelta(days=max(int(days), 1))).isoformat()
    if lookback_days is None:
        range_start = _ALL_TIME_SPAN[0]
    else:
        range_start = (today - timedelta(days=max(int(lookback_days), 0))).isoformat()
    if all_time:
        range_start, forward_end = _ALL_TIME_SPAN
    rows = _interview_rows_for_range(range_start, forward_end)
    rows = _filter_interview_rows(
        rows,
        viewer_reference=viewer_reference,
        filter_attendee=filter_attendee,
        filter_search=filter_search,
        filter_channel=filter_channel,
    )
    scheduled, awaiting = _split_pending_interviews_by_slot_phase(rows)
    phase_key = (phase or "all").strip().lower()
    if phase_key == "scheduled":
        out_rows = scheduled
    elif phase_key in {"awaiting_status", "awaiting", "pending_status"}:
        out_rows = awaiting
    else:
        out_rows = scheduled + awaiting
        out_rows.sort(key=_slot_chronological_sort_key)
    out_rows = _annotate_resume_missing(_enrich_interview_rows_with_slot_screenshots(out_rows))
    counts = _interview_attendance_counts(out_rows)
    return {
        "from": range_start,
        "to": forward_end,
        "interviews": out_rows,
        "scheduled_interviews": _enrich_interview_rows_with_slot_screenshots(scheduled),
        "awaiting_interviews": _enrich_interview_rows_with_slot_screenshots(awaiting),
        "count": len(out_rows),
        "scheduled_count": len(scheduled),
        "awaiting_status_count": len(awaiting),
        **counts,
    }


SLOT_PHASE_UPCOMING = "upcoming"
SLOT_PHASE_NEEDS_STATUS_UPDATE = "needs_status_update"


@reads_one_snapshot
def public_booked_interview_slots(*, days: int = 60, now: float | None = None) -> dict:
    """Confirmed slots awaiting an attendance outcome for the public submit page.

    A past slot remains visible until Daily Ops records a final attendance
    status.  The same ``row_interview_attendance_status`` / ``slot_still_stands``
    predicate used by Daily Ops is the only removal rule: attended, not
    attended, re-service, cancelled, rescheduled, released-for-reschedule and
    superseded slots disappear immediately.  Clock time must never remove a
    pending slot, otherwise an outcome can no longer be recorded from the two
    synchronized operational surfaces.
    """
    from datetime import date, timedelta

    today = date.today()
    # Do not impose an arbitrary history window: an unresolved historical
    # sitting is still awaiting an outcome.  ``days`` continues to bound only
    # future slots so the public page cannot accidentally show far-future data.
    start = "2000-01-01"
    end = (today + timedelta(days=max(int(days), 1))).isoformat()
    rows = annotate_duplicate_bookings(_filter_upcoming_only_rows(_interview_rows_for_range(start, end)))
    slots: list[dict] = []
    for row in rows:
        slot_date = (row.get("date") or "").strip()[:10]
        slot_time = (row.get("time") or "").strip()
        slot_end = (row.get("time_end") or "").strip()
        if not slot_date or not slot_time:
            continue
        slots.append({
            "name": canonical_candidate_name((row.get("name") or "").strip()),
            "technology": row_candidate_technology(row) or row.get("technology") or "",
            # The company the interview is with, as Daily Ops shows it. Empty
            # when nobody recorded one.
            "company": _clean_str(row.get("interview_company")),
            "interview_round": normalise_interview_round(row.get("interview_round")),
            "date": _normalize_iso_date(slot_date),
            "time": slot_time,
            "time_end": slot_end,
            # Provenance so the page can label how the slot was booked, through
            # the same resolver Daily Ops uses so the two surfaces cannot
            # disagree. It reads the stored source, then the persisted booking
            # note for older AI-mail rows — never anything the UI knows. An
            # unresolved row yields "" and the page shows plain "Booked".
            "interview_booking_source": interview_booking_source(row),
            # An assessment holds a confirmed slot exactly as an interview
            # does, so it belongs in this list -- but the page can only label
            # it if the payload says which it is. Rows booked before the type
            # existed have none, and those are interviews.
            "booking_type": _clean_str(row.get("booking_type")) or "Interview",
            # One interview held twice (12 Oct): the page flags both rows.
            # Absent on every genuinely separate interview.
            **({"duplicate_count": row["duplicate_count"], "duplicate_rank": row["duplicate_rank"]}
               if row.get("duplicate_count") else {}),
            # Which section of Confirmed slots it belongs in, by the same rule
            # Daily Ops uses to split Scheduled from Awaiting status: once the
            # slot's end (IST) has passed with no outcome recorded, it needs a
            # status update. It stays listed until Daily Ops records one; clock
            # time never removes it.
            "slot_phase": (
                SLOT_PHASE_UPCOMING
                if _interview_slot_still_upcoming(slot_date, slot_time, slot_end, now=now)
                else SLOT_PHASE_NEEDS_STATUS_UPDATE
            ),
        })
    slots.sort(key=_slot_chronological_sort_key)
    needs_update = sum(1 for slot in slots if slot["slot_phase"] == SLOT_PHASE_NEEDS_STATUS_UPDATE)
    return {
        "from": start,
        "to": end,
        "slots": slots,
        "count": len(slots),
        "needs_status_update_count": needs_update,
        "upcoming_count": len(slots) - needs_update,
    }


def clear_future_interview_attendance(*, by: str = "system") -> int:
    """Reset wrongly-logged attendance on slots after today (restores upcoming list)."""
    from datetime import date

    today = date.today().isoformat()
    data = _load()
    rows = data.get("candidates") or []
    changed = 0
    for i, raw in enumerate(rows):
        slot_date = (raw.get("date") or "").strip()[:10]
        if not slot_date or slot_date <= today:
            continue
        status = row_interview_attendance_status(raw)
        if status not in SITTING_OUTCOME_STATUSES:
            continue
        r = dict(raw)
        r["interview_attendance_status"] = ""
        r["interview_attended"] = False
        r["interview_attendance_remark"] = ""
        r["interview_attended_at"] = ""
        r["interview_attended_by"] = ""
        r["updated_at"] = _now_iso()
        rows[i] = r
        changed += 1
    if changed:
        data["candidates"] = rows
        _save(data)
    return changed


@reads_one_snapshot
def interview_global_summary(
    from_date: str,
    to_date: str,
    *,
    viewer_reference: str | None = None,
    filter_attendee: str | list[str] | None = None,
    filter_search: str | None = None,
    filter_channel: str | None = None,
    filter_round: str | list[str] | None = None,
    filter_technology: str | list[str] | None = None,
    filter_designation: str | list[str] | None = None,
    include_unconfirmed: bool = False,
    upcoming_only: bool = False,
    unresolved_only: bool = False,
    filter_candidate: str | list[str] | None = None,
    pending_status: bool = False,
) -> dict:
    """Ops snapshot — interviews by attendee/referrer/tech + tasks (scoped per viewer).

    `unresolved_only` matches `interview_monitor`'s view of the same name, so
    the counters above the table describe the rows in it: every interview still
    waiting for an outcome, from any date. `pending_status` and `upcoming_only`
    match their `interview_monitor` views the same way, every date included.

    `awaiting_status_count` is the Pending Status button's number, in every
    view: ended sittings with no status, any date, under the same filters --
    exactly the rows that view lists when the button is pressed.
    """
    start = (from_date or "").strip()[:10]
    end = (to_date or "").strip()[:10]
    if len(start) != 10 or len(end) != 10:
        raise ValueError("from and to must be YYYY-MM-DD")
    if start > end:
        start, end = end, start

    all_rows = _interview_rows_for_range(
        *_ALL_TIME_SPAN,
        include_unconfirmed=include_unconfirmed,
    )
    all_rows = _filter_interview_rows(all_rows, viewer_reference=viewer_reference)
    reads_every_date = unresolved_only or pending_status or upcoming_only
    rows = _interview_rows_for_range(
        *(_ALL_TIME_SPAN if reads_every_date else (start, end)),
        include_unconfirmed=include_unconfirmed,
    )
    rows = _filter_interview_rows(
        rows,
        viewer_reference=viewer_reference,
        filter_attendee=filter_attendee,
        filter_search=filter_search,
        filter_channel=filter_channel,
    )
    # The Pending Status button's count, read from every date whatever range
    # this summary covers. `all_rows` is that read already, scoped to the
    # viewer; the roster's filters narrow it as they narrow the view.
    _unused_still_to_come, awaiting_status_rows = _split_pending_interviews_by_slot_phase(
        _filter_interview_rows(
            all_rows,
            filter_attendee=filter_attendee,
            filter_search=filter_search,
            filter_channel=filter_channel,
            filter_round=filter_round,
            filter_technology=filter_technology,
            filter_designation=filter_designation,
            filter_candidate=filter_candidate,
        )
    )
    if unresolved_only:
        rows = _filter_upcoming_only_rows(rows)
    elif pending_status:
        _unused_still_to_come, rows = _split_pending_interviews_by_slot_phase(rows)
    elif upcoming_only:
        # The roster's own Upcoming rule (interview_monitor): pending sittings
        # whose time has not passed, IST-aware. Read by date alone, a sitting
        # from earlier today stayed in this summary after the table had
        # dropped it, and the "Bookings by candidate" pie said 6 above a table
        # of 5 (12 Oct).
        rows, _past_their_time = _split_pending_interviews_by_slot_phase(rows)
    # The Profile + Round control lists the period's profiles from these rows,
    # read before the profile and round selections narrow them. Built from the
    # narrowed rows, ticking React JS left React JS as the only profile on the
    # list (15 Nov, real data: 23 profiles became 1), so a second profile
    # could never be ticked, and ticking a round hid profiles too.
    profile_option_rows = rows
    if filter_values(filter_candidate):
        profile_option_rows = _filter_interview_rows(profile_option_rows, filter_candidate=filter_candidate)
    technology_options = sorted(
        {row_candidate_technology(row) or "Unspecified" for row in profile_option_rows},
        key=lambda name: name.lower(),
    )
    designation_option_rows = rows
    if filter_values(filter_candidate):
        designation_option_rows = _filter_interview_rows(designation_option_rows, filter_candidate=filter_candidate)
    from features import candidate_classification

    designation_options = [
        {"id": item["id"], "label": item["label"], "count": item["records"]}
        for item in candidate_classification.summary(designation_option_rows)["by_designation"]
    ]
    if filter_values(filter_round) or filter_values(filter_technology) or filter_values(filter_designation):
        rows = _filter_interview_rows(
            rows, filter_round=filter_round, filter_technology=filter_technology,
            filter_designation=filter_designation,
        )
    # The Candidate dropdown is built from by_candidate, so that list is taken
    # before the candidate selection narrows the rows: choosing one person
    # must not remove everyone else from the list it was chosen from. Every
    # count below it describes the selection.
    candidate_option_rows = rows
    if filter_values(filter_candidate):
        rows = _filter_interview_rows(rows, filter_candidate=filter_candidate)
    # The booking overview (the "Bookings by candidate" pie, its total and the
    # level/technology breakdowns beside it) describes the active selection,
    # the candidate filter included. Reading it off the fully narrowed rows is
    # what keeps it from saying "208 across all candidates" above a table that
    # a candidate filter has cut down to one person -- the counters above the
    # table already describe the selection, and the pie must not disagree with
    # them. Only `candidate_option_rows` stays wide, so the dropdown the
    # selection was made from keeps listing everyone.
    overview_rows = rows
    interview_counts = _interview_attendance_counts(rows)

    overview_candidates: dict[str, dict] = {}
    overview_levels: dict[str, int] = {}
    overview_technologies: dict[str, int] = {}
    # Designations by id, so a filter chosen from this list is exact.
    overview_designations: dict[str, dict] = {}
    for overview_row in overview_rows:
        candidate_label = canonical_candidate_name((overview_row.get("name") or "").strip()) or "Unknown"
        level_label = normalise_interview_round(overview_row.get("interview_round")) or (
            booking_type_of(overview_row) if booking_has_no_round(overview_row)
            else ROUND_NEEDS_REVIEW_LABEL
        )
        technology_label = row_candidate_technology(overview_row) or "Unspecified"
        candidate_bucket = overview_candidates.setdefault(candidate_label, {"count": 0, "levels": {}, "technologies": {}})
        candidate_bucket["count"] += 1
        candidate_bucket["levels"][level_label] = candidate_bucket["levels"].get(level_label, 0) + 1
        candidate_bucket["technologies"][technology_label] = candidate_bucket["technologies"].get(technology_label, 0) + 1
        overview_levels[level_label] = overview_levels.get(level_label, 0) + 1
        overview_technologies[technology_label] = overview_technologies.get(technology_label, 0) + 1
        designation_id = overview_row.get("designation_id") or "unclassified"
        designation_bucket = overview_designations.setdefault(
            designation_id, {"id": designation_id, "name": overview_row.get("designation") or designation_id, "count": 0},
        )
        designation_bucket["count"] += 1

    # Selected is the candidate's outcome, not the period's: read over every
    # stored interview (all_rows), so a name reads the same in any range.
    selected_candidates = {
        canonical_candidate_name((row.get("name") or "").strip()) or "Unknown"
        for row in all_rows
        if candidate_is_selected(row)
    }

    # Month options are offered only for days a real interview actually sits on.
    # `all_rows` has already dropped cancelled, failed and unconfirmed records;
    # what remained was a shape check loose enough to admit "2027-99", so the
    # full date is parsed and anything that is not a real calendar day is
    # ignored rather than turned into a filter nobody can use.
    month_counts: dict[str, int] = {}
    for row in all_rows:
        slot_day = str(row.get("date") or "").strip()[:10]
        try:
            parsed_day = _date.fromisoformat(slot_day)
        except ValueError:
            continue
        # Taken from the parsed date rather than sliced off the string:
        # fromisoformat also accepts the dash-less "20260804", whose first
        # seven characters are not a month at all.
        month_key = f"{parsed_day.year:04d}-{parsed_day.month:02d}"
        month_counts[month_key] = month_counts.get(month_key, 0) + 1
    current_dt = datetime.now(timezone.utc)
    current_month = current_dt.strftime("%Y-%m")
    previous_year = current_dt.year if current_dt.month > 1 else current_dt.year - 1
    previous_month = current_dt.month - 1 if current_dt.month > 1 else 12
    month_counts.setdefault(current_month, 0)
    month_counts.setdefault(f"{previous_year:04d}-{previous_month:02d}", 0)
    month_names = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    interview_months = []
    for month_key in sorted(month_counts, reverse=True):
        year, month = month_key.split("-")
        interview_months.append({
            "value": month_key,
            "label": f"{month_names[int(month) - 1]} {year}",
            "count": month_counts[month_key],
            "is_current": month_key == current_month,
        })

    def _empty_bucket() -> dict[str, int]:
        # "scheduled" is the booking state -- every row in the bucket -- and
        # the rest are the attendance statuses, taken from the same set the
        # counters use so a new one cannot silently land in "pending".
        return {
            "scheduled": 0,
            "pending": 0,
            **{status: 0 for status in sorted(INTERVIEW_ATTENDANCE_STATUSES)},
        }

    by_attendee: dict[str, dict[str, int]] = {}
    by_referrer: dict[str, dict[str, int]] = {}
    by_candidate: dict[str, dict[str, int]] = {}
    by_technology: dict[str, dict[str, int]] = {}

    def _bump(bucket: dict[str, dict[str, int]], key: str, status: str) -> None:
        label = (key or "").strip() or "Unknown"
        entry = bucket.setdefault(label, _empty_bucket())
        entry["scheduled"] += 1
        # Pending is the absence of a stored status. Naming four statuses here
        # and sweeping the rest into "pending" counted every Re-Service row as
        # pending in each of these four breakdowns.
        entry[status if status in INTERVIEW_ATTENDANCE_STATUSES else "pending"] += 1

    for row in rows:
        status = row_interview_attendance_status(row)
        _bump(by_attendee, row_interview_attendee(row), status)
        _bump(by_referrer, (row.get("reference") or "").strip() or "Unknown", status)
        _bump(by_technology, row_candidate_technology(row) or "Unspecified", status)
    for row in candidate_option_rows:
        status = row_interview_attendance_status(row)
        _bump(by_candidate, canonical_candidate_name((row.get("name") or "").strip()) or "Unknown", status)

    def _bucket_rows(bucket: dict[str, dict[str, int]]) -> list[dict]:
        return [
            {"name": name, **stats}
            for name, stats in sorted(
                bucket.items(),
                key=lambda kv: (-kv[1]["scheduled"], kv[0].lower()),
            )
        ]

    from features import operator_tasks_store

    viewer = (viewer_reference or "").strip()
    task_scope = None
    if viewer and not _is_interview_attender_reference(viewer):
        task_scope = viewer

    task_by_handler: dict[str, dict[str, int]] = {}
    task_totals = {"open": 0, "done": 0}
    for task in operator_tasks_store.list_tasks(include_done=True, reference=task_scope):
        day = (task.get("date") or "").strip()[:10]
        if day and (day < start or day > end):
            continue
        handler = (task.get("reference") or "").strip() or "Unknown"
        entry = task_by_handler.setdefault(handler, {"open": 0, "done": 0})
        if task.get("done"):
            entry["done"] += 1
            task_totals["done"] += 1
        else:
            entry["open"] += 1
            task_totals["open"] += 1

    return {
        "from": start,
        "to": end,
        "awaiting_status_count": len(awaiting_status_rows),
        "available_months": interview_months,
        "booking_overview": {
            "total": len(overview_rows),
            "by_candidate": [
                {
                    "name": name,
                    "count": stats["count"],
                    "selected": name in selected_candidates,
                    "levels": [
                        {"name": level, "count": count}
                        for level, count in sorted(stats["levels"].items(), key=lambda item: (-item[1], item[0].lower()))
                    ],
                    "technologies": [
                        {"name": technology, "count": count}
                        for technology, count in sorted(stats["technologies"].items(), key=lambda item: (-item[1], item[0].lower()))
                    ],
                }
                for name, stats in sorted(overview_candidates.items(), key=lambda item: (-item[1]["count"], item[0].lower()))
            ],
            "by_level": [
                {"name": name, "count": count}
                for name, count in sorted(overview_levels.items(), key=lambda item: (-item[1], item[0].lower()))
            ],
            "by_technology": [
                {"name": name, "count": count}
                for name, count in sorted(overview_technologies.items(), key=lambda item: (-item[1], item[0].lower()))
            ],
            "by_designation": sorted(
                overview_designations.values(), key=lambda item: (-item["count"], item["name"].lower()),
            ),
        },
        "interviews": {
            "count": len(rows),
            **interview_counts,
            "by_attendee": _bucket_rows(by_attendee),
            "by_referrer": _bucket_rows(by_referrer),
            "by_candidate": [
                {**entry, "selected": entry["name"] in selected_candidates}
                for entry in _bucket_rows(by_candidate)
            ],
            "by_technology": _bucket_rows(by_technology),
            # Every profile in the period under the other filters, whatever
            # profile or round is ticked: the Profile + Round control's list.
            "technology_options": technology_options,
            # The same for designations (taxonomy ids and labels, with counts).
            "designation_options": designation_options,
        },
        "tasks": {
            **task_totals,
            "by_handler": [
                {"name": name, **stats}
                for name, stats in sorted(
                    task_by_handler.items(),
                    key=lambda kv: (-(kv[1]["open"] + kv[1]["done"]), kv[0].lower()),
                )
            ],
        },
    }


def set_interview_attendance(
    cid: str,
    *,
    status: str = "",
    remark: str = "",
    attended: bool | None = None,
    attendee: str | None = None,
    feedback: str | None = None,
    result: str | None = None,
    by: str,
    allow_future: bool = False,
) -> dict | None:
    data = _load()
    rows = data.get("candidates") or []
    for i, r in enumerate(rows):
        if r.get("id") != cid:
            continue
        r = dict(r)
        if attended is not None and not (status or "").strip():
            resolved_status = "attended" if attended else ""
        else:
            resolved_status = normalise_interview_attendance_status(status)
        if (
            not allow_future
            and resolved_status in SITTING_OUTCOME_STATUSES
            and _interview_slot_is_future(r)
        ):
            raise ValueError("Attendance can only be logged on or after the interview date")
        remark_text = _clean_str(remark)[:500]
        r["interview_attendance_status"] = resolved_status
        r["interview_attended"] = resolved_status == "attended"
        # "Re-Service" is an entitlement, not an attendance outcome: it grants
        # one free repeat interview and leaves the round's own history alone.
        if resolved_status == RE_SERVICE_STATUS:
            r["re_service_eligible"] = True
            r["re_service_consumed"] = False
            r["re_service_granted_at"] = _now_iso()
            r["re_service_granted_by"] = (by or "").strip()[:120]
            r["re_service_consumed_at"] = ""
        # A completed re-service interview burns the one-time grant, so the
        # candidate's next booking is charged normally again.
        elif resolved_status == "attended" and _coerce_bool(r.get("re_service_booking")):
            r["re_service_eligible"] = False
            r["re_service_consumed"] = True
            r["re_service_consumed_at"] = _now_iso()
        # Feedback describes how an attended interview went, so it is kept only
        # while the round stays "attended". Omitting the field leaves whatever
        # was recorded before untouched.
        if resolved_status == "attended":
            if feedback is None:
                try:
                    r["interview_feedback"] = normalise_interview_feedback(
                        r.get("interview_feedback")
                    )
                except ValueError:
                    r["interview_feedback"] = ""
            else:
                r["interview_feedback"] = normalise_interview_feedback(feedback)
        else:
            r["interview_feedback"] = ""
        # The interview result (next round / selected / rejected / awaiting)
        # belongs to an attended interview, exactly like feedback: it is kept
        # while the round stays "attended" and cleared otherwise. Omitting the
        # field (None) re-normalises whatever was stored rather than wiping it,
        # so an unrelated attendance re-save does not discard a recorded result.
        if resolved_status == "attended":
            if result is None:
                try:
                    r["interview_result"] = normalise_interview_result(
                        r.get("interview_result")
                    )
                except ValueError:
                    r["interview_result"] = ""
            else:
                r["interview_result"] = normalise_interview_result(result)
        else:
            r["interview_result"] = ""
        if resolved_status in SITTING_OUTCOME_STATUSES:
            r["interview_attendance_remark"] = remark_text
            r["interview_attended_at"] = _now_iso()
            r["interview_attended_by"] = (by or "").strip()[:120]
            if attendee is not None:
                try:
                    r["interview_attendee"] = normalise_interview_attendee_name(attendee)
                except ValueError:
                    fallback = row_interview_attendee(r) or "Tool"
                    r["interview_attendee"] = normalise_interview_attendee_name(fallback)
            else:
                r["interview_attendee"] = row_interview_attendee(r)
        elif resolved_status in {"cancelled", "rescheduled", RELEASED_FOR_RESCHEDULE_STATUS,
                                 RE_SERVICE_STATUS}:
            # No attendee: nobody sat these interviews. The note is kept
            # because the form requires one for every status change, and
            # dropping it for Re-Service discarded what an admin had just been
            # made to type — on the one status that is an admin-only grant.
            r["interview_attendance_remark"] = remark_text
            r["interview_attended_at"] = _now_iso()
            r["interview_attended_by"] = (by or "").strip()[:120]
        else:
            r["interview_attendance_remark"] = ""
            r["interview_attended_at"] = ""
            r["interview_attended_by"] = ""
        r["updated_at"] = _now_iso()
        rows[i] = r
        data["candidates"] = rows
        _save(data)
        # The grant may have been issued on a different round's row, so clear it
        # at the source too — otherwise the benefit could be spent twice.
        grant_row_id = _clean_str(r.get("re_service_grant_row_id"))
        if (
            resolved_status == "attended"
            and _coerce_bool(r.get("re_service_booking"))
            and grant_row_id
            and grant_row_id != str(cid)
        ):
            consume_re_service_grant(grant_row_id, booking_id=str(cid))
        return _with_computed(r)
    return None


def set_interview_attendee(
    cid: str,
    *,
    attendee: str = "",
    by: str = "",
) -> dict | None:
    data = _load()
    rows = data.get("candidates") or []
    for i, r in enumerate(rows):
        if r.get("id") != cid:
            continue
        r = dict(r)
        r["interview_attendee"] = normalise_interview_attendee_name(attendee)
        r["updated_at"] = _now_iso()
        rows[i] = r
        data["candidates"] = rows
        _save(data)
        return _with_computed(r)
    return None


#: Every round change keeps this many entries on the row, newest last.
INTERVIEW_ROUND_HISTORY_LIMIT = 50


def _select_round_message() -> str:
    return "Select the interview round (" + ", ".join(sorted(VALID_INTERVIEW_ROUNDS)) + ")."


def interview_round_is_set(row: dict | None) -> bool:
    """True when the row carries a recognised round (what the roster shows)."""
    return bool(normalise_interview_round((row or {}).get("interview_round")))


def set_interview_round(
    cid: str,
    *,
    interview_round: str,
    by: str = "",
    source: str = "dashboard",
    evidence: dict | None = None,
) -> dict | None:
    """Set or correct an interview's round and record who changed it, when.

    Only the round and its history change: status, feedback, attendee, notes
    and the slot itself are left exactly as they were. A round is never
    guessed -- an empty or unrecognised value is refused, not stored.
    """
    label = normalise_interview_round(interview_round)
    if label in RETIRED_INTERVIEW_ROUNDS:
        # Re-sending the L3 a row already holds is not a change; setting it
        # anywhere else is refused (owner, 24 Nov).
        held = next((r for r in (_load().get("candidates") or []) if r.get("id") == cid), None)
        if held is not None and normalise_interview_round(held.get("interview_round")) == label:
            return _with_computed(held)
        raise ValueError(f"{label} is no longer an interview round. " + _select_round_message())
    if not label:
        raise ValueError(_select_round_message())
    data = _load()
    rows = data.get("candidates") or []
    for i, r in enumerate(rows):
        if r.get("id") != cid:
            continue
        previous = normalise_interview_round(r.get("interview_round"))
        if previous == label and _clean_str(r.get("interview_round")) == label:
            return _with_computed(r)
        r = dict(r)
        history = [h for h in (r.get("interview_round_history") or []) if isinstance(h, dict)]
        history.append({
            "from": _clean_str(r.get("interview_round")),
            "to": label,
            "by": (by or "").strip()[:120],
            "at": _now_iso(),
            "source": _clean_str(source)[:40] or "dashboard",
        })
        r["interview_round"] = label
        r["interview_round_history"] = history[-INTERVIEW_ROUND_HISTORY_LIMIT:]
        if evidence is not None:
            r["interview_round_evidence"] = dict(evidence)
        elif (r.get("interview_round_evidence") or {}).get("status") == round_evidence.NEEDS_REVIEW_STATUS:
            # A person settled what the evidence could not.
            r["interview_round_evidence"] = {
                **(r.get("interview_round_evidence") or {}),
                "status": "reviewed",
                "round": label,
                "reviewed_by": (by or "").strip()[:120],
                "reviewed_at": _now_iso(),
            }
        r["updated_at"] = _now_iso()
        rows[i] = r
        data["candidates"] = rows
        _save(data)
        return _with_computed(r)
    return None


def interview_round_needs_review(row: dict | None) -> bool:
    """A booking with no recognised round: Daily Ops shows "Needs Review".

    An assessment, career consultation or BGV verification has no round by
    nature and is not one of these.
    """
    row = row or {}
    if booking_has_no_round(row):
        return False
    if len(_clean_str(row.get("date"))[:10]) != 10:
        return False
    return not interview_round_is_set(row)


def round_evidence_sources(row: dict) -> list[tuple[str, str]]:
    """The text a booking row itself carries that may state its round."""
    return [
        ("booking.invite_title", _clean_str(row.get("interview_role"))),
        ("booking.notes", _clean_str(row.get("notes"))),
        ("booking.telegram_slot", _clean_str(row.get("telegram_slot"))),
    ]


def record_interview_round_evidence(
    cid: str,
    *,
    sources: list[tuple[str, object]] | None = None,
    by: str = "round-evidence",
    resolution: dict | None = None,
) -> dict | None:
    """Give a booking with no round the round its own evidence states, or mark it.

    Runs after every booking write (create, clone, assign, reschedule), and
    from the backfill with the linked emails as extra `sources`. A booking that
    already holds a round, or is an assessment, is left exactly as it is. A
    round is set only when the text names it outright
    (`features.interview_round_evidence`); otherwise the booking is stored as
    needing review, with what was read and why it was not enough. Returns the
    row as stored, or None when there is no such row.
    """
    cid = _clean_str(cid)
    if not cid:
        return None
    data = _load()
    rows = data.get("candidates") or []
    for i, r in enumerate(rows):
        if r.get("id") != cid:
            continue
        if interview_round_needs_review(r) and not resolution:
            kind, phrase = round_evidence.non_interview_type_from_title(r.get("interview_role"))
            if kind:
                r = _classify_non_interview_booking(r, kind=kind, phrase=phrase, by=by)
                rows[i] = r
                data["candidates"] = rows
                _save(data)
                return _with_computed(r)
        if not interview_round_needs_review(r):
            return _with_computed(r)
        result = resolution or round_evidence.resolve_round(
            round_evidence_sources(r) + list(sources or [])
        )
        evidence = {
            "status": result.get("status") or round_evidence.NEEDS_REVIEW_STATUS,
            "round": result.get("round") or "",
            "evidence_source": result.get("evidence_source") or "",
            "phrase": _clean_str(result.get("phrase"))[:200],
            "confidence": result.get("confidence") or "",
            "reason": _clean_str(result.get("reason"))[:500],
            "sources_checked": list(result.get("sources_checked") or [])[:20],
            "checked_at": _now_iso(),
            "checked_by": _clean_str(by)[:120],
        }
        # A retired round (L3) read from the evidence is not set: Needs Review.
        label = bookable_interview_round(evidence["round"])
        if label:
            evidence["round"] = label
            return set_interview_round(
                cid, interview_round=label, by=by, source="evidence", evidence=evidence,
            )
        evidence["status"] = round_evidence.NEEDS_REVIEW_STATUS
        evidence["round"] = ""
        previous = r.get("interview_round_evidence") or {}
        if previous.get("status") == evidence["status"] and previous.get("reason") == evidence["reason"]:
            return _with_computed(r)
        r = dict(r)
        r["interview_round_evidence"] = evidence
        r["updated_at"] = _now_iso()
        rows[i] = r
        data["candidates"] = rows
        _save(data)
        return _with_computed(r)
    return None


def _classify_non_interview_booking(row: dict, *, kind: str, phrase: str, by: str) -> dict:
    """Record that an interview-typed booking is really `kind`, and why.

    The booking itself is kept -- slot, status, history -- only its type
    changes, and the round stays empty: it never had one. The earlier round
    marker is closed as "not_an_interview" so no count reads it as pending.
    """
    now = _now_iso()
    row = dict(row)
    row["booking_type_evidence"] = {
        "booking_type": kind,
        "previous_booking_type": booking_type_of(row),
        "evidence_source": "booking.invite_title",
        "phrase": _clean_str(phrase)[:200],
        "checked_at": now,
        "checked_by": _clean_str(by)[:120],
    }
    row["booking_type"] = kind
    previous = row.get("interview_round_evidence") or {}
    row["interview_round_evidence"] = {
        **previous,
        "status": "not_an_interview",
        "round": "",
        "reason": f"the invite title names a {kind}, not an interview",
        "checked_at": now,
        "checked_by": _clean_str(by)[:120],
    }
    row["updated_at"] = now
    return row


def roster_csv_rows(rows: list[dict]) -> str:
    """Excel-friendly CSV: #, Name, Technology — quoted fields, sorted by tech then name."""
    import csv
    import io

    from core.spreadsheet_text import spreadsheet_text

    from features import candidate_classification

    def fields_of(row):
        return row if "designation" in row else {**row, **candidate_classification.row_fields(row)}

    # Grouped by Technical Designation, the one classification (14 Dec 2026).
    sorted_rows = sorted(
        rows,
        key=lambda r: (
            str(fields_of(r).get("designation") or "").lower(),
            (r.get("name") or "").strip().lower(),
        ),
    )
    buf = io.StringIO()
    writer = csv.writer(
        buf,
        lineterminator="\r\n",
        quoting=csv.QUOTE_ALL,
    )
    # The columns keep their places, so a sheet built on the old layout still
    # reads; the technology is the value entered, the designation the master's.
    writer.writerow([
        "#", "Name", "Technology (as entered)", "Technical Designation", "Technology stack",
        "Secondary skills", "Classification status",
    ])
    for idx, row in enumerate(sorted_rows, start=1):
        fields = fields_of(row)
        writer.writerow([
            idx,
            spreadsheet_text((row.get("name") or "").strip()),
            spreadsheet_text(canonical_technology(row.get("technology") or "")),
            spreadsheet_text(fields.get("designation_display") or fields.get("designation") or ""),
            spreadsheet_text(fields.get("technology_stack") or ""),
            spreadsheet_text(", ".join(fields.get("secondary_skills") or [])),
            spreadsheet_text(fields.get("classification_status_label") or ""),
        ])
    return buf.getvalue()


def get_candidate(cid: str) -> dict | None:
    reconcile_resume_metadata()
    raw_rows = _load().get("candidates") or []
    for r in raw_rows:
        if r.get("id") == cid:
            return _annotate_evidenced_elsewhere(_with_computed(r), raw_rows)
    return None


def phone_holders(phone: str | None, *, name: str, exclude_ids=()) -> list[dict]:
    """Other people whose profile records carry this phone: [{"name", "records"}].

    A phone groups a person's profile records and their payments, so it may not
    be shared by two people. Round-wise bookings are not grouped by phone and
    are left out; so is anyone with the same name (aliases, spellings)."""
    key = candidate_phone_identity(phone)
    if not key:
        return []
    skip = {str(item) for item in exclude_ids}
    counts: dict[str, int] = {}
    for row in _load().get("candidates") or []:
        if str(row.get("id")) in skip:
            continue
        if _normalise_service_type(row.get("service_type"), row) == "round_wise":
            continue
        if candidate_phone_identity(row.get("phone")) != key:
            continue
        other = _clean_str(row.get("name"))
        if other and _same_candidate_name(name, other):
            continue
        label = canonical_candidate_name(other) or "a record with no name"
        counts[label] = counts.get(label, 0) + 1
    return [{"name": label, "records": count} for label, count in counts.items()]


def email_holders(email: str | None, *, name: str, exclude_ids=()) -> list[dict]:
    """Other people whose records carry this email: [{"name", "records"}]."""
    wanted = _clean_str(email).lower()
    if not wanted or "@" not in wanted:
        return []
    skip = {str(item) for item in exclude_ids}
    counts: dict[str, int] = {}
    for row in _load().get("candidates") or []:
        if str(row.get("id")) in skip or _clean_str(row.get("email")).lower() != wanted:
            continue
        other = _clean_str(row.get("name"))
        if other and _same_candidate_name(name, other):
            continue
        label = canonical_candidate_name(other) or "a record with no name"
        counts[label] = counts.get(label, 0) + 1
    return [{"name": label, "records": count} for label, count in counts.items()]


def _holders_text(holders: list[dict]) -> str:
    return ", ".join(
        f"{h['name']} ({h['records']} records)" if h["records"] > 1 else h["name"] for h in holders
    )


def identity_warnings(row: dict) -> dict[str, str]:
    """Field warnings for the edit form: a phone or email another person holds."""
    warnings: dict[str, str] = {}
    name = _clean_str(row.get("name"))
    ids = {str(row.get("id"))}
    if _normalise_service_type(row.get("service_type"), row) != "round_wise":
        holders = phone_holders(row.get("phone"), name=name, exclude_ids=ids)
        if holders:
            warnings["phone"] = f"Also the phone of {_holders_text(holders)}"
    holders = email_holders(row.get("email"), name=name, exclude_ids=ids)
    if holders:
        warnings["email"] = f"Also the email of {_holders_text(holders)}"
    return warnings


def get_candidate_detail(cid: str) -> dict | None:
    """Return the Candidates-page representation, including legacy clone proofs.

    Profile candidates can have older interview-slot rows with resumes or payment
    proofs attached. The list view collapses those rows, so the edit/detail API
    must use the same collapse or its proof count will disagree with the table.
    """
    source = get_candidate(cid)
    if not source:
        return None
    if _normalise_service_type(source.get("service_type"), source) == "round_wise":
        return source
    profile_rows = [
        row
        for row in (_load().get("candidates") or [])
        if _normalise_service_type(row.get("service_type"), row) != "round_wise"
    ]
    phones_by_name = _phones_by_name_key(profile_rows)
    key = _profile_group_key(source, phones_by_name)
    if not key:
        return source
    rows = [
        _with_computed(row)
        for row in profile_rows
        if _profile_group_key(row, phones_by_name) == key
    ]
    collapsed = _collapse_profile_candidates(rows)
    return collapsed[0] if collapsed else source


def candidate_identity_ids(cid: str, *, include_name_matches: bool = True) -> list[str]:
    """Return every legacy row id belonging to one displayed candidate.

    Mailboxes may have been connected before duplicate profile rows were
    collapsed in the candidate list. Include exact canonical-name profile rows
    as well as explicit, phone, email, and database identity links so all Gmail
    accounts for that one person remain visible.

    Booking safety gates disable name-only matching: distinct people may have
    the same name. Display grouping keeps its existing compatibility default.
    """
    linked_ids = {str(cid)}
    try:
        from core.db.connection import get_connection, use_postgres
        if use_postgres():
            with get_connection() as conn, conn.cursor() as cur:
                cur.execute("""SELECT canonical_candidate_id FROM candidate_identity_links
                  WHERE alias_candidate_id=%s""",(str(cid),))
                found=cur.fetchone()
                if found:
                    cur.execute("""SELECT alias_candidate_id FROM candidate_identity_links
                      WHERE canonical_candidate_id=%s ORDER BY alias_candidate_id""",(str(found[0]),))
                    linked_ids.update(str(row[0]) for row in cur.fetchall())
    except Exception:
        pass
    rows = _load().get("candidates") or []
    source = next((row for row in rows if str(row.get("id")) == str(cid)), None)
    if not source:
        return sorted(linked_ids)
    phone_key = candidate_phone_identity(source.get("phone"))
    email_key = str(source.get("email") or "").strip().casefold()
    explicit = str(source.get("canonical_candidate_id") or source.get("profile_candidate_id") or "").strip()
    source_is_profile = _normalise_service_type(source.get("service_type"), source) != "round_wise"
    source_name_key = _normalise_candidate_name_key(canonical_candidate_name(source.get("name") or ""))
    for row in rows:
        row_id=str(row.get("id") or "")
        if not row_id:continue
        row_phone=candidate_phone_identity(row.get("phone"))
        row_email=str(row.get("email") or "").strip().casefold()
        row_explicit=str(row.get("canonical_candidate_id") or row.get("profile_candidate_id") or "").strip()
        row_is_profile = _normalise_service_type(row.get("service_type"), row) != "round_wise"
        row_name_key = _normalise_candidate_name_key(canonical_candidate_name(row.get("name") or ""))
        if (
            row_id in linked_ids
            or (phone_key and row_phone==phone_key)
            or (email_key and '@' in email_key and row_email==email_key)
            or (explicit and (row_id==explicit or row_explicit==explicit))
            or row_explicit==str(cid)
            or (include_name_matches and source_is_profile and row_is_profile and source_name_key and row_name_key==source_name_key)
        ):
            linked_ids.add(row_id)
    return sorted(linked_ids)


def canonical_candidate_identity_id(cid: str) -> str:
    """Resolve a legacy slot/profile id to the candidate currently shown in lists."""
    aliases = set(candidate_identity_ids(cid))
    current = next(
        (row for row in list_candidates() if str(row.get("id")) in aliases),
        None,
    )
    return str(current.get("id")) if current else str(cid)


_CANONICAL_IDS_MEMO: tuple | None = None


@reads_one_snapshot
def canonical_candidate_identity_ids(candidate_ids: list[str]) -> dict[str, str]:
    """Resolve many mailbox candidate ids without one DB connection per id.

    Mailbox overview is polled while sync jobs are active.  Calling the scalar
    resolver for every mailbox repeated both the identity-link query and the
    candidate-list collapse, turning one dashboard request into an N+1 DB
    workload.  This preserves the scalar resolver's matching rules while
    loading links, source candidates and visible candidates once.
    """
    requested = list(dict.fromkeys(str(value) for value in candidate_ids if value))
    if not requested:
        return {}

    links: list[tuple[str, str]] = []
    try:
        from core.db.connection import get_connection, use_postgres
        if use_postgres():
            with get_connection() as conn, conn.cursor() as cur:
                cur.execute(
                    """SELECT alias_candidate_id,canonical_candidate_id
                      FROM candidate_identity_links"""
                )
                links = [(str(alias), str(canonical)) for alias, canonical in cur.fetchall()]
    except Exception:
        links = []

    canonical_by_alias = {alias: canonical for alias, canonical in links}
    aliases_by_canonical: dict[str, set[str]] = {}
    for alias, canonical in links:
        aliases_by_canonical.setdefault(canonical, set()).add(alias)

    # Polled with the mailbox overview: the answer only changes with the
    # candidate store or the identity links, so one snapshot answers once.
    global _CANONICAL_IDS_MEMO
    snapshot = _load()
    memo_key = (tuple(requested), tuple(links))
    memo = _CANONICAL_IDS_MEMO
    if memo is not None and memo[0] is snapshot and memo[1] == memo_key:
        return dict(memo[2])
    rows = list(snapshot.get("candidates") or [])
    rows_by_id = {str(row.get("id")): row for row in rows if row.get("id")}
    visible_rows = list_candidates()
    resolved: dict[str, str] = {}

    for cid in requested:
        linked_ids = {cid}
        linked_canonical = canonical_by_alias.get(cid)
        if linked_canonical:
            linked_ids.add(linked_canonical)
            linked_ids.update(aliases_by_canonical.get(linked_canonical, set()))

        source = rows_by_id.get(cid)
        if source:
            phone_key = candidate_phone_identity(source.get("phone"))
            email_key = str(source.get("email") or "").strip().casefold()
            explicit = str(
                source.get("canonical_candidate_id")
                or source.get("profile_candidate_id")
                or ""
            ).strip()
            source_is_profile = (
                _normalise_service_type(source.get("service_type"), source)
                != "round_wise"
            )
            source_name_key = _normalise_candidate_name_key(
                canonical_candidate_name(source.get("name") or "")
            )
            for row in rows:
                row_id = str(row.get("id") or "")
                if not row_id:
                    continue
                row_phone = candidate_phone_identity(row.get("phone"))
                row_email = str(row.get("email") or "").strip().casefold()
                row_explicit = str(
                    row.get("canonical_candidate_id")
                    or row.get("profile_candidate_id")
                    or ""
                ).strip()
                row_is_profile = (
                    _normalise_service_type(row.get("service_type"), row)
                    != "round_wise"
                )
                row_name_key = _normalise_candidate_name_key(
                    canonical_candidate_name(row.get("name") or "")
                )
                if (
                    row_id in linked_ids
                    or (phone_key and row_phone == phone_key)
                    or (email_key and "@" in email_key and row_email == email_key)
                    or (explicit and (row_id == explicit or row_explicit == explicit))
                    or row_explicit == cid
                    or (
                        source_is_profile
                        and row_is_profile
                        and source_name_key
                        and row_name_key == source_name_key
                    )
                ):
                    linked_ids.add(row_id)

        current = next(
            (row for row in visible_rows if str(row.get("id")) in linked_ids),
            None,
        )
        resolved[cid] = str(current.get("id")) if current else cid
    _CANONICAL_IDS_MEMO = (snapshot, memo_key, dict(resolved))
    return resolved


def find_by_telegram(slot: str, user_id: int) -> dict | None:
    """Find a candidate row linked to a Telegram DM thread."""
    slot = (slot or "").strip()
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    if not slot or uid <= 0:
        return None
    for row in _load().get("candidates") or []:
        if (row.get("telegram_slot") or "").strip() != slot:
            continue
        try:
            row_uid = int(row.get("telegram_user_id") or 0)
        except (TypeError, ValueError):
            row_uid = 0
        if row_uid == uid:
            return _with_computed(row)
    return None


def create_candidate(record: dict, *, allow_slot_without_rules: bool = False) -> dict:
    data = _load()
    row = _normalise(record)
    is_dropped = row.get("stage") == "dropped"
    if not is_dropped and not allow_slot_without_rules and _normalise_service_type(row.get("service_type"), row) != "round_wise":
        key = _normalise_candidate_name_key(row.get("name") or "")
        phone_key = candidate_phone_identity(row.get("phone"))
        duplicate = next(
            (
                existing for existing in (data.get("candidates") or [])
                if existing.get("stage") == "in_progress"
                and _normalise_service_type(existing.get("service_type"), existing) != "round_wise"
                and (
                    candidate_phone_identity(existing.get("phone")) == phone_key
                    if phone_key else _normalise_candidate_name_key(existing.get("name") or "") == key
                )
            ),
            None,
        )
        if (phone_key or key) and duplicate:
            raise ValueError(
                f"An active profile already exists for phone {row.get('phone') or row.get('name')}. "
                f"Open and update {duplicate.get('name') or 'the existing candidate'} instead."
            )
    _refuse_far_future_date(row.get("date"))
    if not is_dropped and row.get("slot_confirmed") and not allow_slot_without_rules:
        reason = slot_confirm_block_reason(row)
        if reason:
            raise ValueError(reason)
    data.setdefault("candidates", []).append(row)
    _save(data)
    return _with_computed(row)


def _validate_interview_slot_times(start: str, end: str) -> None:
    slot_start = _clean_str(start)
    slot_end = _clean_str(end)
    if not slot_start:
        raise ValueError("Interview start time is required")
    if not slot_end:
        raise ValueError("Interview end time is required")
    for label, value in (("start", slot_start), ("end", slot_end)):
        if _interview_time_sort_key(value)[0] >= 24 * 60:
            raise ValueError(f"Interview {label} time must be a time of day, like 15:00 or 3:00 PM")
    if _interview_time_sort_key(slot_end)[0] <= _interview_time_sort_key(slot_start)[0]:
        raise ValueError("End time must be after start time")


def create_interview_slot(
    *,
    name: str,
    date: str,
    time: str,
    time_end: str = "",
    technology: str = "",
    reference: str = "",
    phone: str = "",
    notes: str = "",
    interview_round: str = "",
    interview_attendee: str = "",
) -> dict:
    """Minimal ops shortcut — name, date, time (+ optional tech/ref). Slot is confirmed immediately."""
    name = canonical_candidate_name(_clean_str(name))
    if not name:
        raise ValueError("Candidate name is required")
    day = _clean_str(date)[:10]
    if len(day) != 10:
        raise ValueError("Interview date is required (YYYY-MM-DD)")
    _refuse_far_future_date(day)
    slot_time = _clean_str(time)
    _validate_interview_slot_times(slot_time, time_end)
    attendee = normalise_interview_attendee_name(interview_attendee) if interview_attendee else infer_interview_attendee(technology, name)
    tech = canonical_technology(_clean_str(technology))
    if tech in {"", "Unspecified"} and candidate_defaults_to_tool_attendee(name):
        tech = TOOL_PROFILE_CANDIDATE_TECHNOLOGY
    record = {
        "name": name,
        "date": day,
        "time": slot_time,
        "time_end": _clean_str(time_end),
        "technology": tech,
        "reference": _canonical_reference_name(_clean_str(reference)),
        "phone": _clean_str(phone),
        "notes": _clean_str(notes),
        "interview_attendee": attendee,
        "interview_round": bookable_interview_round(interview_round),
        "interview_booking_source": "candidate_booked",
        "service_type": "round_wise",
        "interview_scope": "external",
        "stage": "in_progress",
        "task": "in_progress",
        "slot_confirmed": True,
        "slots_group_posted": True,
    }
    created = create_candidate(record, allow_slot_without_rules=True)
    return record_interview_round_evidence(str(created.get("id") or "")) or created


def _candidate_has_confirmed_slot(row: dict) -> bool:
    if not _coerce_bool(row.get("slot_confirmed")):
        return False
    day = _clean_str(row.get("date"))[:10]
    return len(day) == 10


def candidate_has_confirmed_slot(row: dict) -> bool:
    """Does this row really carry a confirmed slot?

    Public view of the same predicate the importer uses, so the booking
    boundary can refuse to report success for a row that never got one.
    """
    return _candidate_has_confirmed_slot(row)


def _duplicate_candidate_slot(
    source: dict,
    *,
    date: str,
    time: str,
    time_end: str = "",
    notes: str = "",
    interview_round: str = "",
    interview_attendee: str | None = None,
    interview_company: str = "",
    interview_role: str = "",
    interview_source_thread_id: str = "",
    interview_source_message_id: str = "",
    interview_source_timezone: str = "",
    interview_calendar_uid: str = "",
    interview_calendar_sequence: str = "",
    interview_booking_source: str = "candidate_booked",
    booking_type: str = "Interview",
    assessment_key: str = "",
) -> dict:
    """Clone an in-progress candidate so a second interview slot keeps prior rows."""
    existing_service = _normalise_service_type(source.get("service_type"), source)
    attendee = ""
    if interview_attendee is not None:
        attendee = normalise_interview_attendee_name(interview_attendee)
    else:
        attendee = row_interview_attendee(source)

    record = {
        "name": source.get("name"),
        "technology": source.get("technology"),
        "phone": source.get("phone"),
        "reference": source.get("reference"),
        "consultancy": source.get("consultancy"),
        "service_type": existing_service,
        "interview_scope": source.get("interview_scope")
        or ("external" if existing_service == "round_wise" else ""),
        "purpose": source.get("purpose"),
        "payment": source.get("payment"),
        "expected_payment": source.get("expected_payment"),
        "task": "in_progress",
        "stage": "in_progress",
        "date": date,
        "logged_date": _row_lead_date(source),
        "time": time,
        "time_end": _clean_str(time_end),
        "notes": _clean_str(notes),
        "interview_attendee": attendee,
        # The round is this booking's own: the person's previous interview
        # was another round, and copying it here was a guess (23 Nov).
        "interview_round": bookable_interview_round(interview_round),
        "interview_company": _clean_str(interview_company),
        "interview_role": _clean_str(interview_role),
        "interview_source_thread_id": _clean_str(interview_source_thread_id),
        "interview_calendar_uid": _clean_str(interview_calendar_uid),
        "interview_calendar_sequence": _clean_str(interview_calendar_sequence),
        "interview_source_message_id": _clean_str(interview_source_message_id),
        "interview_source_timezone": _clean_str(interview_source_timezone),
        "interview_booking_source": _clean_str(interview_booking_source).lower() or "candidate_booked",
        "booking_type": _clean_str(booking_type) or "Interview",
        "assessment_key": _clean_str(assessment_key),
        "slot_confirmed": True,
        "slots_group_posted": True,
        "interview_attendance_status": "",
        "interview_attended": False,
        "payment_proofs": list(source.get("payment_proofs") or []),
        "slot_screenshot_proofs": [],
        # A new interview starts with no evidence of its own; inheriting the
        # source row's pointer would make this booking cite another one's proof.
        "slot_screenshot_proof_id": "",
        "profile_photo": source.get("profile_photo"),
        "resumes": list(source.get("resumes") or []),
    }
    return create_candidate(record, allow_slot_without_rules=True)


def assign_interview_slot(
    *,
    candidate_id: str,
    date: str,
    time: str,
    time_end: str = "",
    notes: str = "",
    interview_round: str = "",
    interview_attendee: str | None = None,
    interview_company: str = "",
    interview_role: str = "",
    interview_source_thread_id: str = "",
    interview_source_message_id: str = "",
    interview_source_timezone: str = "",
    interview_calendar_uid: str = "",
    interview_calendar_sequence: str = "",
    interview_booking_source: str = "candidate_booked",
    booking_type: str = "Interview",
    assessment_key: str = "",
    invite_sha256: str = "",
) -> dict:
    """Schedule an existing candidate — first slot updates the record; later slots clone."""
    cid = _clean_str(candidate_id)
    if not cid:
        raise ValueError("Select a candidate")
    existing = get_candidate(cid)
    if not existing:
        raise ValueError("Candidate not found")
    day = _clean_str(date)[:10]
    if len(day) != 10:
        raise ValueError("Interview date is required (YYYY-MM-DD)")
    _refuse_far_future_date(day)
    slot_time = _clean_str(time)
    _validate_interview_slot_times(slot_time, time_end)
    with BOOKING_LOCK:
        # Every booking path reaches this write; one interview is held once.
        duplicate = find_duplicate_booking(
            cid, phone=_clean_str(existing.get("phone")), date=day, time=slot_time, time_end=time_end,
            interview_round=interview_round, company=interview_company, invite_sha256=invite_sha256,
            calendar_uid=interview_calendar_uid, source_message_id=interview_source_message_id,
            booking_type=booking_type,
        )
        if duplicate:
            raise DuplicateBookingError(duplicate)
        return _assign_interview_slot_unlocked(
            cid=cid, existing=existing, day=day, slot_time=slot_time, time_end=time_end, notes=notes,
            interview_round=interview_round, interview_attendee=interview_attendee,
            interview_company=interview_company, interview_role=interview_role,
            interview_source_thread_id=interview_source_thread_id,
            interview_source_message_id=interview_source_message_id,
            interview_source_timezone=interview_source_timezone,
            interview_calendar_uid=interview_calendar_uid,
            interview_calendar_sequence=interview_calendar_sequence,
            interview_booking_source=interview_booking_source,
            booking_type=booking_type, assessment_key=assessment_key,
        )


def _assign_interview_slot_unlocked(
    *, cid: str, existing: dict, day: str, slot_time: str, time_end: str, notes: str,
    interview_round: str, interview_attendee: str | None, interview_company: str,
    interview_role: str, interview_source_thread_id: str, interview_source_message_id: str,
    interview_source_timezone: str, interview_calendar_uid: str, interview_calendar_sequence: str,
    interview_booking_source: str, booking_type: str, assessment_key: str,
) -> dict:

    if _candidate_has_confirmed_slot(existing):
        clone = _duplicate_candidate_slot(
            existing,
            date=day,
            time=slot_time,
            time_end=time_end,
            notes=notes,
            interview_round=interview_round,
            interview_attendee=interview_attendee,
            interview_company=interview_company,
            interview_role=interview_role,
            interview_source_thread_id=interview_source_thread_id,
            interview_source_message_id=interview_source_message_id,
            interview_source_timezone=interview_source_timezone,
            # Without these the clone loses the calendar identity, so a later
            # revision cannot find it and a re-run books the event twice.
            interview_calendar_uid=interview_calendar_uid,
            interview_calendar_sequence=interview_calendar_sequence,
            interview_booking_source=interview_booking_source,
            # An assessment occupies the roster like an interview and must stay
            # distinguishable on it, so the type and the identity that makes a
            # reminder idempotent survive the clone.
            booking_type=booking_type,
            assessment_key=assessment_key,
        )
        # Report the slot only once storage actually holds it.
        assert_slot_persisted(
            str(clone.get("id") or ""), date=day, time=slot_time, time_end=time_end,
        )
        return record_interview_round_evidence(str(clone.get("id") or "")) or clone

    existing_service = _normalise_service_type(existing.get("service_type"), existing)
    patch: dict = {
        "time": slot_time,
        "time_end": _clean_str(time_end),
        "service_type": existing_service,
        "interview_scope": existing.get("interview_scope") or ("external" if existing_service == "round_wise" else ""),
        "stage": "in_progress",
        "task": "in_progress",
        "slot_confirmed": True,
        "slots_group_posted": True,
    }
    logged = _clean_str(existing.get("logged_date"))[:10]
    existing_day = _clean_str(existing.get("date"))[:10]
    if len(logged) != 10:
        # Preserve the original date before overwriting with slot day.
        # Use existing date if available, otherwise fall back to created_at.
        if len(existing_day) == 10:
            patch["logged_date"] = existing_day
        else:
            created = _clean_str(existing.get("created_at"))[:10]
            if len(created) == 10:
                patch["logged_date"] = created
    patch["date"] = day
    extra = sanitize_candidate_notes(_clean_str(notes))
    if extra:
        prev = _clean_str(existing.get("notes"))
        patch["notes"] = f"{prev}\n{extra}".strip() if prev else extra
    if interview_attendee is not None:
        patch["interview_attendee"] = normalise_interview_attendee_name(interview_attendee)
    else:
        patch["interview_attendee"] = row_interview_attendee(existing)
    rnd = bookable_interview_round(interview_round)
    if rnd:
        patch["interview_round"] = rnd
    patch.update({
        "interview_company": _clean_str(interview_company),
        "interview_role": _clean_str(interview_role),
        "interview_source_thread_id": _clean_str(interview_source_thread_id),
        "interview_calendar_uid": _clean_str(interview_calendar_uid),
        "interview_calendar_sequence": _clean_str(interview_calendar_sequence),
        "interview_source_message_id": _clean_str(interview_source_message_id),
        "interview_source_timezone": _clean_str(interview_source_timezone),
        "interview_booking_source": _clean_str(interview_booking_source).lower() or "candidate_booked",
        "booking_type": _clean_str(booking_type) or "Interview",
        "assessment_key": _clean_str(assessment_key),
    })
    booked = update_candidate(cid, patch, allow_slot_without_rules=True)
    # Report the slot only once storage actually holds it.
    assert_slot_persisted(cid, date=day, time=slot_time, time_end=time_end)
    return record_interview_round_evidence(cid) or booked


def update_interview_slot(
    *,
    candidate_id: str,
    date: str,
    time: str,
    time_end: str = "",
    notes: str = "",
    interview_round: str = "",
    technology: str | None = None,
    interview_attendee: str | None = None,
    interview_company: str | None = None,
    interview_role: str | None = None,
    interview_source_thread_id: str | None = None,
    interview_source_message_id: str | None = None,
    interview_source_timezone: str | None = None,
    interview_calendar_uid: str | None = None,
    interview_calendar_sequence: str | None = None,
    interview_booking_source: str | None = None,
) -> dict:
    """Reschedule an existing confirmed slot — updates date/time and optional notes."""
    cid = _clean_str(candidate_id)
    if not cid:
        raise ValueError("Candidate is required")
    existing = get_candidate(cid)
    if not existing:
        raise ValueError("Candidate not found")
    if not _coerce_bool(existing.get("slot_confirmed")):
        raise ValueError("This candidate has no confirmed interview slot")
    day = _clean_str(date)[:10]
    if len(day) != 10:
        raise ValueError("Interview date is required (YYYY-MM-DD)")
    _refuse_far_future_date(day)
    slot_time = _clean_str(time)
    _validate_interview_slot_times(slot_time, time_end)
    patch: dict = {
        "date": day,
        "time": slot_time,
        "time_end": _clean_str(time_end),
        "slot_confirmed": True,
        "slots_group_posted": True,
    }
    if notes is not None:
        patch["notes"] = sanitize_candidate_notes(_clean_str(notes))
    if technology is not None:
        tech = canonical_technology(_clean_str(technology))
        if tech == "Unspecified":
            raise ValueError("Interview technology is required")
        patch["technology"] = tech
    if interview_attendee is not None:
        patch["interview_attendee"] = normalise_interview_attendee_name(interview_attendee)
    elif candidate_defaults_to_tool_attendee(existing.get("name") or ""):
        patch["interview_attendee"] = "Tool"
    rnd = bookable_interview_round(interview_round)
    if rnd:
        patch["interview_round"] = rnd
    for key, value in (
        ("interview_company", interview_company),
        ("interview_role", interview_role),
        ("interview_source_thread_id", interview_source_thread_id),
        ("interview_source_message_id", interview_source_message_id),
        ("interview_source_timezone", interview_source_timezone),
        ("interview_calendar_uid", interview_calendar_uid),
        ("interview_calendar_sequence", interview_calendar_sequence),
        ("interview_booking_source", interview_booking_source),
    ):
        if value is not None:
            patch[key] = _clean_str(value)
    moved = (_clean_str(existing.get("date"))[:10] != day
             or _clean_str(existing.get("time")) != slot_time)
    rescheduled = update_candidate(cid, patch, allow_slot_without_rules=True)
    if moved:
        # The row now describes a different sitting, so the marker from the
        # last one would read as this one's outcome -- a live future booking
        # sitting in the Rescheduled tab, out of Upcoming. It moves to the
        # row's own history instead, and the booking goes back to pending.
        rescheduled = _carry_sitting_into_history(cid, previous=existing) or rescheduled
    # A reschedule that did not survive the write must not read as rescheduled.
    assert_slot_persisted(cid, date=day, time=slot_time, time_end=time_end)
    return record_interview_round_evidence(cid) or rescheduled


def _carry_sitting_into_history(cid: str, *, previous: dict) -> dict | None:
    """Record what the row held before the move, then clear the marker."""
    data = _load()
    rows = data.get("candidates") or []
    for index, raw in enumerate(rows):
        if str(raw.get("id")) != _clean_str(cid):
            continue
        row = dict(raw)
        status = row_interview_attendance_status(previous)
        remark = _clean_str(previous.get("interview_attendance_remark"))
        if status or remark:
            row["interview_previous_sittings"] = [
                *(row.get("interview_previous_sittings") or []),
                {
                    "date": _clean_str(previous.get("date"))[:10],
                    "time": _clean_str(previous.get("time")),
                    "time_end": _clean_str(previous.get("time_end")),
                    "interview_attendance_status": status,
                    "interview_attendance_remark": remark,
                    "recorded_by": _clean_str(previous.get("interview_attended_by")),
                    "moved_at": _now_iso(),
                },
            ]
        row["interview_attendance_status"] = ""
        row["interview_attended"] = False
        row["interview_attendance_remark"] = ""
        row["interview_attended_at"] = ""
        row["interview_attended_by"] = ""
        # It is the live booking again, so it is nobody's predecessor.
        row["superseded_by_booking_id"] = ""
        row["superseded_at"] = ""
        row["updated_at"] = _now_iso()
        rows[index] = row
        data["candidates"] = rows
        _save(data)
        return _with_computed(row)
    return None


def cancel_confirmed_interview_slot_by_name(
    name: str,
    *,
    date: str = "",
    time: str = "",
    source: str = "public-upload",
    slot_image: bytes | None = None,
    slot_image_name: str = "",
    slot_image_mime: str = "",
) -> tuple[dict, str]:
    """Cancel a booked slot for a profile candidate matched by name (optional date/time hints)."""
    canon = canonical_candidate_name(_clean_str(name))
    if not canon:
        raise ValueError("Candidate name is required")

    rows = list_candidates(stage="all", month="all")
    key = _normalise_candidate_name_key(canon)
    confirmed = [
        r for r in rows
        if _normalise_candidate_name_key(r.get("name") or "") == key
        and _candidate_has_confirmed_slot(r)
    ]
    if not confirmed:
        raise ValueError(f"No booked interview slot found for {canon}.")

    day = _clean_str(date)[:10]
    slot_time = _clean_str(time)[:5]
    target: dict | None = None
    if day and slot_time:
        target = _find_existing_slot_row(rows, canon, day, slot_time)
    if target is None and day:
        same_day = [r for r in confirmed if (r.get("date") or "")[:10] == day]
        if len(same_day) == 1:
            target = same_day[0]
        elif slot_time:
            for row in same_day:
                if (_clean_str(row.get("time") or "")[:5]) == slot_time:
                    target = row
                    break
    if target is None and len(confirmed) == 1:
        target = confirmed[0]
    if target is None:
        raise ValueError(
            f"{canon} has multiple booked slots — upload a screenshot that clearly shows the date and time being cancelled."
        )

    row = cancel_interview_slot(candidate_id=str(target["id"]))
    if slot_image and row.get("id"):
        attach_public_slot_screenshot(
            str(row["id"]),
            data=slot_image,
            original_name=slot_image_name or "slot-cancellation.jpg",
            mime_type=slot_image_mime or "image/jpeg",
            source=f"Cancellation screenshot · {source}",
        )
        row = get_candidate(str(row["id"])) or row
    return row, "cancelled"


def _pick_confirmed_slot_for_name(
    name: str,
    *,
    date: str = "",
    time: str = "",
    prefer_ended: bool = False,
) -> dict:
    """Resolve one confirmed slot row for cancel / reschedule / session-complete."""
    canon = canonical_candidate_name(_clean_str(name))
    if not canon:
        raise ValueError("Candidate name is required")

    rows = list_candidates(stage="all", month="all")
    key = _normalise_candidate_name_key(canon)
    confirmed = [
        r for r in rows
        if _normalise_candidate_name_key(r.get("name") or "") == key
        and _candidate_has_confirmed_slot(r)
    ]
    if not confirmed:
        raise ValueError(f"No booked interview slot found for {canon}.")

    day = _clean_str(date)[:10]
    slot_time = _clean_str(time)[:5]
    target: dict | None = None
    if day and slot_time:
        target = _find_existing_slot_row(rows, canon, day, slot_time)
    if target is None and day:
        same_day = [r for r in confirmed if (r.get("date") or "")[:10] == day]
        if len(same_day) == 1:
            target = same_day[0]
        elif slot_time:
            for row in same_day:
                if (_clean_str(row.get("time") or "")[:5]) == slot_time:
                    target = row
                    break
    if target is None and len(confirmed) == 1:
        target = confirmed[0]
    if target is None and prefer_ended:
        ended = [
            r for r in confirmed
            if not _interview_slot_still_upcoming(
                (r.get("date") or "")[:10],
                r.get("time") or "",
                r.get("time_end") or "",
            )
        ]
        if len(ended) == 1:
            target = ended[0]
        elif ended:
            ended.sort(key=_slot_chronological_sort_key)
            target = ended[-1]
    if target is None:
        raise ValueError(
            f"{canon} has multiple booked slots — pick the slot on submit-slot or include date/time in the screenshot."
        )
    return target


def reschedule_confirmed_interview_slot_by_name(
    name: str,
    *,
    date: str,
    time: str,
    time_end: str = "",
    interview_round: str = "",
    notes: str = "",
    source: str = "public-upload",
    slot_image: bytes | None = None,
    slot_image_name: str = "",
    slot_image_mime: str = "",
) -> tuple[dict, str]:
    """Move an existing booked slot to a new date/time from a reschedule screenshot."""
    canon = canonical_candidate_name(_clean_str(name))
    if not canon:
        raise ValueError("Candidate name is required")

    slot_time = _clean_str(time)
    if not slot_time:
        raise ValueError("New interview time is required")

    target = _pick_confirmed_slot_for_name(canon)
    day = _clean_str(date)[:10]
    if len(day) != 10:
        day = (target.get("date") or "")[:10]
    if len(day) != 10:
        raise ValueError("Include the new date (e.g. tomorrow) or use submit-slot with an invite screenshot.")
    _refuse_far_future_date(day, target.get("date"))

    slot_end = _default_slot_time_end(slot_time, time_end)
    _validate_interview_slot_times(slot_time, slot_end)

    _resolve_public_slot_conflicts(
        candidate_name=canon,
        date=day,
        time=slot_time,
        time_end=slot_end,
        exclude_candidate_id=str(target["id"]),
    )
    note = sanitize_candidate_notes(_clean_str(notes))
    row = update_interview_slot(
        candidate_id=str(target["id"]),
        date=day,
        time=slot_time,
        time_end=slot_end,
        notes=note,
        interview_round=interview_round or normalise_interview_round(target.get("interview_round")),
    )
    if slot_image and row.get("id"):
        attach_public_slot_screenshot(
            str(row["id"]),
            data=slot_image,
            original_name=slot_image_name or "slot-reschedule.jpg",
            mime_type=slot_image_mime or "image/jpeg",
            source=f"Reschedule screenshot · {source}",
        )
        row = get_candidate(str(row["id"])) or row
    return row, "rescheduled"


def mark_session_complete_by_name(
    name: str,
    *,
    date: str = "",
    time: str = "",
    source: str = "public-upload",
    slot_image: bytes | None = None,
    slot_image_name: str = "",
    slot_image_mime: str = "",
) -> tuple[dict, str]:
    """Mark attended from a Session complete screenshot."""
    canon = canonical_candidate_name(_clean_str(name))
    target = _pick_confirmed_slot_for_name(
        canon,
        date=date,
        time=time,
        prefer_ended=True,
    )
    row = set_interview_attendance(
        str(target["id"]),
        status="attended",
        remark="Session complete screenshot",
        by="submit-slot",
    )
    if not row:
        raise ValueError("Could not update attendance for this candidate.")
    if slot_image and row.get("id"):
        attach_public_slot_screenshot(
            str(row["id"]),
            data=slot_image,
            original_name=slot_image_name or "session-complete.jpg",
            mime_type=slot_image_mime or "image/jpeg",
            source=f"Session complete · {source}",
        )
        row = get_candidate(str(row["id"])) or row
    return row, "attended"


def cancel_interview_slot(*, candidate_id: str) -> dict:
    """Remove a confirmed slot from the roster without deleting the candidate.

    Every route that takes a slot off the roster comes through here -- the
    candidates screen, the low-priority conflict bump, and the auto-booking
    cancel classification -- so this is where a mail alert still claiming that
    booking has to be told. Without it the alert went on reporting "Auto
    Booked" for a slot Confirmed Slots and Daily Ops no longer showed.
    """
    cid = _clean_str(candidate_id)
    if not cid:
        raise ValueError("Candidate is required")
    data = _load()
    rows = data.get("candidates") or []
    for i, r in enumerate(rows):
        if r.get("id") != cid:
            continue
        r = dict(r)
        r["date"] = ""
        r["time"] = ""
        r["time_end"] = ""
        r["slot_confirmed"] = False
        r["slot_confirmed_at"] = ""
        r["interview_attendance_status"] = ""
        r["interview_attended"] = False
        r["interview_attendance_remark"] = ""
        r["interview_attended_at"] = ""
        r["interview_attended_by"] = ""
        r["updated_at"] = _now_iso()
        rows[i] = r
        data["candidates"] = rows
        _save(data)
        # After the write, never before: a mail claim is only wrong once the
        # slot is actually gone. A failure here must not undo the cancellation,
        # so it is logged and the read path catches what it missed.
        try:
            from core import recruitment_mail_store

            recruitment_mail_store.release_booking_claims(cid, reason="slot_cancelled")
        except Exception:
            logging.getLogger(__name__).exception(
                "Could not release mail booking claims for %s", cid
            )
        return _with_computed(r)
    raise ValueError("Candidate not found")


def _default_slot_time_end(start: str, end: str = "") -> str:
    """Use parsed end, or start + 30 minutes when end is missing or invalid."""
    start = _clean_str(start)
    end = _clean_str(end)
    # Parse via the roster sort key so 12-hour input ("12:30 PM") works too.
    start_min = _interview_time_sort_key(start)[0]
    if end and end != start and _interview_time_sort_key(end)[0] > start_min:
        return end
    if start_min >= 24 * 60:  # blank or unparseable start — nothing to derive from
        return start
    total = start_min + 30
    return f"{(total // 60) % 24:02d}:{total % 60:02d}"


def _find_existing_slot_row(rows: list[dict], name: str, date: str, time: str) -> dict | None:
    canon = canonical_candidate_name(name)
    key = _normalise_candidate_name_key(canon)
    day = _clean_str(date)[:10]
    slot_time = _clean_str(time)[:5]
    for row in rows:
        if _normalise_candidate_name_key(row.get("name") or "") != key:
            continue
        if (row.get("date") or "")[:10] != day:
            continue
        if (_clean_str(row.get("time") or "")[:5]) != slot_time:
            continue
        return row
    return None


def all_booking_rows() -> list[dict]:
    """Every stored row, read fresh and uncollapsed.

    `list_candidates` shows one row per profile candidate -- the newest -- so a
    check that reads it cannot see that person's other bookings. The Gmail
    path stopped reading it for that reason (`_candidate_slots`); the booking
    form's same-booking checks read it until now.
    """
    return [
        _with_computed(row)
        for row in (_load(force=True).get("candidates") or [])
        if isinstance(row, dict)
    ]


def _same_slot_booking(name: str, date: str, time: str) -> dict | None:
    """The row a booking for this name, day and start time is the same booking as.

    Three things differ from `_find_existing_slot_row`, which other callers
    keep using unchanged. Every stored row is read, not one per profile
    candidate. Clock times are compared as clock times: rows are stored as
    24-hour HH:MM while the form submits "02:15 PM", and comparing the first
    five characters never matched, so a second booking of a slot fell through
    to the conflict check and was refused as somebody else's. And a booking that
    has ended -- cancelled, rescheduled, released, superseded -- keeps its
    schedule as history; it is not the booking a new request is for. A row
    with no confirmed slot still matches, so the caller can put the slot on it.
    """
    key = _normalise_candidate_name_key(canonical_candidate_name(name))
    day = _clean_str(date)[:10]
    start = normalise_interview_clock(time)
    if not key or len(day) != 10 or not start:
        return None
    for row in all_booking_rows():
        if _normalise_candidate_name_key(row.get("name") or "") != key:
            continue
        if _clean_str(row.get("date"))[:10] != day:
            continue
        if normalise_interview_clock(row.get("time") or "") != start:
            continue
        if _candidate_has_confirmed_slot(row) and not slot_still_stands(row):
            continue
        return row
    return None


# ── One booking per interview (12 Oct) ─────────────────────────────────────
#
# Every path that books -- the booking form, Daily Ops, the Gmail and
# assessment automation, a retry of any of them -- asks one question before it
# writes, under BOOKING_LOCK: does this person already hold this interview?
# On 9 Oct one candidate's 4:00 pm interview was booked twice, three minutes
# apart, from the same invite screenshot: the form knew a repeat only by its
# own form token. A person may hold any number of different interviews, at the
# same hour too; what may not happen is one interview held twice.


class DuplicateBookingError(ValueError):
    """A booking asked for an interview this person already holds."""

    def __init__(self, existing: dict, *, moving: bool = False):
        self.existing = dict(existing or {})
        who = self.existing.get("name") or "this candidate"
        when = f"{str(self.existing.get('date') or '')[:10]} at {self.existing.get('time') or ''}"
        super().__init__(
            f"{who} already holds this interview on {when}. Moving this booking there would book it "
            "twice -- cancel one of them instead."
            if moving else
            f"Already booked: {who} has this interview on {when}. Nothing new was created."
        )


_COMPANY_NOISE = frozenset({"pvt", "private", "ltd", "limited", "llp", "inc", "co", "company", "the", "india"})


def _company_key(name) -> str:
    words = [w for w in re.split(r"[^a-z0-9]+", _clean_str(name).lower()) if w and w not in _COMPANY_NOISE]
    return " ".join(words)


def _spelt_alike(a: str, b: str) -> bool:
    """One word typed two ways ("HEXWARE" for "Hexaware"): long enough to tell,
    and at most a letter or two apart. Short names ("TCS", "HCL") never are."""
    if a == b:
        return True
    if min(len(a), len(b)) < 5:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def _companies_differ(a, b) -> bool:
    """Both named, and not the same company.

    "Evoke" and "Evoke Technologies Pvt Ltd" are one; so are a name and its
    misspelling ("HEXWARE" and "Hexaware Technologies", 11 Dec 2026: the hand
    booking's spelling made one interview two). Two different names stay two.
    """
    ka, kb = _company_key(a), _company_key(b)
    if not ka or not kb:
        return False
    if ka == kb or ka.startswith(kb + " ") or kb.startswith(ka + " "):
        return False
    wa, wb = ka.split(), kb.split()
    shorter, longer = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    # Every word of the shorter name spelt alike, in order, at the start of the longer.
    if all(_spelt_alike(x, y) for x, y in zip(shorter, longer)):
        return False
    return True


_invite_digests: dict[tuple, str] = {}


def booking_invite_fingerprints(row: dict) -> set[str]:
    """The sha256 of each invite screenshot stored on this booking.

    Recorded on the attachment since 12 Oct; for older ones the stored file is
    read once and remembered by path, size and modification time.
    """
    out: set[str] = set()
    cid = _clean_str(row.get("id"))
    for shot in row.get("slot_screenshot_proofs") or []:
        if not isinstance(shot, dict):
            continue
        digest = _clean_str(shot.get("sha256")).lower()
        if not digest and cid and shot.get("filename"):
            path = os.path.join(_attachment_dir(cid, AttachmentType.SLOT_SCREENSHOT_PROOF), str(shot["filename"]))
            try:
                stat = os.stat(path)
                key = (path, stat.st_size, int(stat.st_mtime))
                digest = _invite_digests.get(key, "")
                if not digest:
                    with open(path, "rb") as handle:
                        digest = hashlib.sha256(handle.read()).hexdigest()
                    _invite_digests[key] = digest
            except OSError:
                digest = ""
        if digest:
            out.add(digest)
    return out


def _booking_descriptor(row: dict) -> dict:
    return {
        "calendar_uid": _clean_str(row.get("interview_calendar_uid")),
        "source_message_id": _clean_str(row.get("interview_source_message_id")),
        "invites": booking_invite_fingerprints(row),
        "booking_type": _clean_str(row.get("booking_type")) or "Interview",
        "end": normalise_interview_clock(row.get("time_end") or ""),
        "round": normalise_interview_round(row.get("interview_round")),
        "company": _clean_str(row.get("interview_company")),
    }


def same_interview(a: dict, b: dict) -> bool:
    """Whether two bookings of one person, at one day and start, are one interview.

    The strongest evidence both sides carry decides:
      1. One invitation -- the same calendar event, source mail or invite
         screenshot -- is one interview, whatever else differs.
      2. Two calendar events that both name themselves and differ are two
         interviews (the Gmail path's long-standing rule).
      3. Anything both sides state that differs -- booking type, end time,
         round, company -- makes them two interviews.
      4. Otherwise nothing tells them apart: one interview.
    A field one side leaves blank never tells two interviews apart, and never
    joins them either beyond what the rest of the evidence says.
    """
    def same_text(x, y) -> bool:
        return bool(x) and bool(y) and x.casefold() == y.casefold()

    if same_text(a["calendar_uid"], b["calendar_uid"]) or same_text(a["source_message_id"], b["source_message_id"]):
        return True
    if a["invites"] and b["invites"] and a["invites"] & b["invites"]:
        return True
    if a["calendar_uid"] and b["calendar_uid"]:
        return False
    if a["booking_type"].casefold() != b["booking_type"].casefold():
        return False
    if a["end"] and b["end"] and a["end"] != b["end"]:
        return False
    if a["round"] and b["round"] and a["round"] != b["round"]:
        return False
    if _companies_differ(a["company"], b["company"]):
        return False
    return True


def _phone_key(value) -> str:
    digits = re.sub(r"\D", "", str(value or ""))[-10:]
    return digits if len(digits) == 10 else ""


def _shares_invite(a: dict, b: dict) -> bool:
    def same_text(x, y) -> bool:
        return bool(x) and bool(y) and x.casefold() == y.casefold()
    return (same_text(a["calendar_uid"], b["calendar_uid"])
            or same_text(a["source_message_id"], b["source_message_id"])
            or bool(a["invites"] and b["invites"] and a["invites"] & b["invites"]))


def _name_link_corroborated(a: dict, b: dict) -> bool:
    """Two bookings tied only by a full name: is the interview itself the same?

    A name alone never makes two bookings one person's (distinct people share
    names), so something about the interview has to say so as well: one
    invitation, or both naming the same company, or both stating the same end
    time. `same_interview` must still hold on top of this.
    """
    if _shares_invite(a, b):
        return True
    if _company_key(a["company"]) and _company_key(b["company"]) and not _companies_differ(a["company"], b["company"]):
        return True
    return bool(a["end"]) and a["end"] == b["end"]


def _full_name_key(name) -> str:
    """A canonical full name, or "" for one word (too common to identify anyone)."""
    key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
    return key if len(key.split()) >= 2 else ""


def _identities_conflict(a: dict, b: dict) -> bool:
    """Both rows carry a phone, or an email, and they are not the same."""
    pa, pb = _phone_key(a.get("phone")), _phone_key(b.get("phone"))
    if pa and pb and pa != pb:
        return True
    ea, eb = _clean_str(a.get("email")).casefold(), _clean_str(b.get("email")).casefold()
    return bool(ea and eb and ea != eb)


def find_duplicate_booking(
    candidate_id: str = "",
    *,
    phone: str = "",
    date: str,
    time: str,
    time_end: str = "",
    interview_round: str = "",
    company: str = "",
    invite_sha256: str = "",
    calendar_uid: str = "",
    source_message_id: str = "",
    booking_type: str = "Interview",
    exclude_ids=(),
    invite_fingerprints=(),
    name: str = "",
) -> dict | None:
    """The standing booking that this request would duplicate, or None.

    The person is every row linked to `candidate_id` by identity (phone,
    email, explicit link -- never a name alone), plus every row holding
    `phone`. Only bookings still standing on the same day at the same start are
    compared, and `same_interview` decides. Call it under BOOKING_LOCK.
    """
    day = _clean_str(date)[:10]
    start = normalise_interview_clock(time)
    if len(day) != 10 or not start:
        return None
    cid = _clean_str(candidate_id)
    family = set(candidate_identity_ids(cid, include_name_matches=False)) | {cid} if cid else set()
    family.discard("")
    phone_key = _phone_key(phone)
    if not family and not phone_key and _clean_str(name):
        # A profile candidate the form names without an id or a number: the
        # name is the identity that path books by, so it is the one checked.
        name_key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
        family = {
            str(row.get("id")) for row in all_booking_rows()
            if name_key and _normalise_candidate_name_key(row.get("name") or "") == name_key
        }
    excluded = {_clean_str(x) for x in exclude_ids or ()}
    wanted = {
        "calendar_uid": _clean_str(calendar_uid),
        "source_message_id": _clean_str(source_message_id),
        "invites": ({_clean_str(invite_sha256).lower()} if _clean_str(invite_sha256) else set())
        | {_clean_str(x).lower() for x in invite_fingerprints or () if _clean_str(x)},
        "booking_type": _clean_str(booking_type) or "Interview",
        "end": normalise_interview_clock(time_end or ""),
        "round": normalise_interview_round(interview_round),
        "company": _clean_str(company),
    }
    # Who is asking, for the rows linked to them by name alone (below).
    asker = next((row for row in all_booking_rows() if cid and str(row.get("id") or "") == cid), None) or {}
    asker = {"name": _clean_str(name) or asker.get("name"), "phone": _clean_str(phone) or asker.get("phone"),
             "email": asker.get("email")}
    asker_name = _full_name_key(asker["name"])
    candidates = []
    for row in all_booking_rows():
        rid = str(row.get("id") or "")
        if rid in excluded or not slot_still_stands(row):
            continue
        if _clean_str(row.get("date"))[:10] != day or normalise_interview_clock(row.get("time") or "") != start:
            continue
        if rid in family or (phone_key and _phone_key(row.get("phone")) == phone_key):
            candidates.append((row, False))
        elif asker_name and _full_name_key(row.get("name")) == asker_name and not _identities_conflict(asker, row):
            # The same full name, nothing on either side saying it is someone
            # else, at this very day and start (11 Dec 2026: a hand booking and
            # the AI booking of one interview, held by two rows of one person
            # that no phone or identity link joined).
            candidates.append((row, True))
    candidates.sort(key=lambda pair: _clean_str(pair[0].get("created_at")))
    for row, by_name_only in candidates:
        theirs = _booking_descriptor(row)
        if same_interview(wanted, theirs) and (not by_name_only or _name_link_corroborated(wanted, theirs)):
            return row
    return None


def same_standing_booking(
    candidate_id: str,
    *,
    date: str,
    time: str,
    time_end: str = "",
    interview_round: str = "",
    **evidence,
) -> dict | None:
    """The interview this person already holds at exactly this date and time.

    Kept for its callers; the rule is `find_duplicate_booking`'s.
    """
    return find_duplicate_booking(
        candidate_id, date=date, time=time, time_end=time_end,
        interview_round=interview_round, **evidence,
    )


def bookings_hold_one_interview(a: dict, b: dict, da: dict | None = None, db: dict | None = None) -> bool:
    """Do two standing bookings at one day and start hold one person's one interview?

    One person: the same phone; or, neither carrying a phone, the same name (the
    screens' long-standing grouping); or the same full name with no phone or
    email saying otherwise, when the interview itself corroborates it. Then
    `same_interview` decides, so a genuinely different interview at the same
    hour -- another company, round, end time or calendar event -- is never one.
    """
    da = da or _booking_descriptor(a)
    db = db or _booking_descriptor(b)
    if not same_interview(da, db):
        return False
    pa, pb = _phone_key(a.get("phone")), _phone_key(b.get("phone"))
    if pa and pb:
        return pa == pb
    if _identities_conflict(a, b):
        return False
    name_a = _normalise_candidate_name_key(a.get("name") or "")
    if not name_a or name_a != _normalise_candidate_name_key(b.get("name") or ""):
        return False
    if not pa and not pb:
        return True
    return bool(_full_name_key(a.get("name"))) and _name_link_corroborated(da, db)


def annotate_duplicate_bookings(rows: list[dict]) -> list[dict]:
    """Mark the rows that hold one interview twice, for the screens to flag.

    Rows of one person (phone, else name), standing, at one day and start are
    compared by `same_interview`; every row of a group of two or more gets
    `duplicate_count` (the group's size), `duplicate_rank` (1 for the
    earliest-created) and `duplicate_of` (the earliest row's id) on the 2nd and
    later. Genuinely different interviews at one hour are left unmarked.
    Nothing is written.
    """
    groups: dict[tuple, list[int]] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not slot_still_stands(row):
            continue
        start = normalise_interview_clock(row.get("time") or "")
        day = _clean_str(row.get("date"))[:10]
        if start and len(day) == 10:
            groups.setdefault((day, start), []).append(index)
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda i: _clean_str(rows[i].get("created_at")))
        descriptors = {i: _booking_descriptor(rows[i]) for i in members}
        parent = {i: i for i in members}

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for x, i in enumerate(members):
            for j in members[x + 1:]:
                if bookings_hold_one_interview(rows[i], rows[j], descriptors[i], descriptors[j]):
                    parent[find(j)] = find(i)
        clusters: dict[int, list[int]] = {}
        for i in members:
            clusters.setdefault(find(i), []).append(i)
        for cluster in clusters.values():
            if len(cluster) < 2:
                continue
            cluster.sort(key=lambda i: _clean_str(rows[i].get("created_at")))
            first_id = _clean_str(rows[cluster[0]].get("id"))
            for rank, i in enumerate(cluster, start=1):
                rows[i]["duplicate_count"] = len(cluster)
                rows[i]["duplicate_rank"] = rank
                if rank > 1:
                    rows[i]["duplicate_of"] = first_id
    return rows


#: Outcomes an operator recorded for a sitting; a merge never invents one.
_RECORDED_OUTCOMES = frozenset({"attended", "not_attended", TECHNICAL_ISSUE_STATUS, "re_service"})

#: Filled on the kept booking from its duplicate only where the kept one is blank.
_MERGE_FILL_FIELDS = (
    "interview_round", "interview_company", "interview_role", "interview_attendee", "phone", "email",
    "interview_calendar_uid", "interview_calendar_sequence", "interview_source_message_id",
    "interview_source_thread_id", "interview_source_timezone", "assessment_key",
)


class DuplicateMergeRefused(ValueError):
    """Reconciling these two bookings needs the owner's decision."""


def _proof_key(proof: dict) -> str:
    return _clean_str(proof.get("sha256") or proof.get("utr_number") or proof.get("id"))


def duplicate_merge_refusal(keep: dict, duplicate: dict) -> str:
    """Why these two bookings cannot be merged without the owner, or ""."""
    if not keep or not duplicate or str(keep.get("id")) == str(duplicate.get("id")):
        return "not two bookings"
    if _clean_str(keep.get("duplicate_of_booking_id")):
        return "the booking to keep is itself a reconciled duplicate"
    if not bookings_hold_one_interview(keep, duplicate):
        return "not one interview by the shared booking rule"
    kept_outcome = row_interview_attendance_status(keep)
    copy_outcome = row_interview_attendance_status(duplicate)
    if copy_outcome in _RECORDED_OUTCOMES and copy_outcome != kept_outcome:
        return f"the copy carries its own outcome ({copy_outcome}); keep that one or decide between them"
    if copy_outcome and copy_outcome not in _RECORDED_OUTCOMES:
        return f"the copy is marked {copy_outcome}"
    kept_payments = {_proof_key(p) for p in keep.get("payment_proofs") or [] if isinstance(p, dict)}
    own = {_proof_key(p) for p in duplicate.get("payment_proofs") or [] if isinstance(p, dict)} - {""}
    if own - kept_payments:
        return "the copy holds a payment the kept booking does not"
    return ""


def reconcile_duplicate_booking(keep_id: str, duplicate_id: str, *, by: str) -> dict:
    """Make one canonical booking of an interview booked twice. Nothing is deleted.

    The kept booking keeps its own attendance, feedback, payments, notes and
    screenshots; from the copy it gains only what it lacks -- blank details,
    the copy's notes (marked as such) and any invite screenshot it does not
    already hold -- and a `merged_duplicate_bookings` entry naming the copy.
    The copy keeps every field it had and gains `duplicate_of_booking_id` (and
    the superseded pointer), so it stops holding the hour, leaves every roster
    and counter, and still shows in the person's history. Refused, writing
    nothing, when the two are not one interview by the shared rule or when the
    copy holds an outcome or a payment of its own (`duplicate_merge_refusal`).
    Re-running it is a no-op.
    """
    keep_id, duplicate_id, by = _clean_str(keep_id), _clean_str(duplicate_id), _clean_str(by) or "reconciliation"
    with BOOKING_LOCK:
        keep, duplicate = get_candidate(keep_id), get_candidate(duplicate_id)
        if duplicate and _clean_str(duplicate.get("duplicate_of_booking_id")) == keep_id:
            return keep
        if keep and duplicate and _clean_str(duplicate.get("duplicate_of_booking_id")):
            raise DuplicateMergeRefused("the copy is already reconciled into another booking")
        reason = duplicate_merge_refusal(keep or {}, duplicate or {})
        if reason:
            raise DuplicateMergeRefused(reason)
        at = _now_iso()

        held = booking_invite_fingerprints(keep)
        copied: list[dict] = []
        for shot in duplicate.get("slot_screenshot_proofs") or []:
            if not isinstance(shot, dict):
                continue
            digest = _clean_str(shot.get("sha256")).lower()
            if digest and digest in held:
                continue
            entry = {**shot, "merged_from_booking_id": duplicate_id}
            name = _clean_str(shot.get("filename"))
            if name and not shot.get("storage_key"):
                source = os.path.join(_attachment_dir(duplicate_id, AttachmentType.SLOT_SCREENSHOT_PROOF), name)
                if os.path.isfile(source):
                    target_dir = _attachment_dir(keep_id, AttachmentType.SLOT_SCREENSHOT_PROOF)
                    os.makedirs(target_dir, exist_ok=True)
                    target = os.path.join(target_dir, name)
                    if not os.path.exists(target):
                        shutil.copy2(source, target)
                else:
                    # The file stays where it is; the record says whose it is.
                    entry["candidate_id"] = duplicate_id
            copied.append(entry)
            if digest:
                held.add(digest)

        def kept_patch(row: dict) -> dict:
            patch: dict = {}
            for key in _MERGE_FILL_FIELDS:
                if not _clean_str(row.get(key)) and _clean_str(duplicate.get(key)):
                    patch[key] = duplicate.get(key)
            copy_notes = sanitize_candidate_notes(_clean_str(duplicate.get("notes")))
            if copy_notes and copy_notes not in _clean_str(row.get("notes")):
                label = (f"[From the duplicate booking {duplicate_id} "
                         f"({interview_booking_source(duplicate) or 'booking'}, created "
                         f"{_clean_str(duplicate.get('created_at'))[:16]})]")
                patch["notes"] = f"{_clean_str(row.get('notes'))}\n{label} {copy_notes}".strip()
            if copied:
                patch["slot_screenshot_proofs"] = list(row.get("slot_screenshot_proofs") or []) + copied
            merged = list(row.get("merged_duplicate_bookings") or [])
            if not any(str(m.get("booking_id")) == duplicate_id for m in merged if isinstance(m, dict)):
                merged.append({
                    "booking_id": duplicate_id, "at": at, "by": by,
                    "source": interview_booking_source(duplicate),
                    "created_at": _clean_str(duplicate.get("created_at")),
                    "attendance_status": row_interview_attendance_status(duplicate),
                })
            patch["merged_duplicate_bookings"] = merged
            return patch

        kept = _patch_row_fields(keep_id, kept_patch)
        if not kept:
            raise RuntimeError("the kept booking could not be updated; nothing was changed on the copy")
        marked = _patch_row_fields(duplicate_id, {
            "duplicate_of_booking_id": keep_id,
            "duplicate_reconciled_at": at,
            "duplicate_reconciled_by": by,
            "superseded_by_booking_id": _clean_str(duplicate.get("superseded_by_booking_id")) or keep_id,
            "superseded_at": _clean_str(duplicate.get("superseded_at")) or at,
        })
        if not marked:
            raise RuntimeError("the copy could not be marked; the kept booking has the merge recorded")
        return get_candidate(keep_id) or kept


# What an interview invite knows that a booking made by hand does not.
INVITE_IDENTITY_FIELDS = (
    "interview_calendar_uid",
    "interview_calendar_sequence",
    "interview_source_message_id",
    "interview_source_thread_id",
    "interview_source_timezone",
    "interview_company",
    "interview_role",
)


def link_invite_to_slot(candidate_id: str, **identity: str) -> dict:
    """Record on a booking the invite that turned out to describe it.

    Only fields the row leaves empty are filled: what the team entered is never
    overwritten, and the booking keeps its own source. With the calendar event
    and the source mail on it, that invite's later reschedule or cancellation
    finds this booking instead of none.
    """
    cid = _clean_str(candidate_id)
    current = get_candidate(cid)
    if not current:
        raise ValueError("Candidate not found")

    def missing(row: dict) -> dict:
        return {
            key: _clean_str(value)
            for key, value in identity.items()
            if key in INVITE_IDENTITY_FIELDS
            and _clean_str(value)
            and not _clean_str(row.get(key))
        }

    if not missing(current):
        return current
    return _patch_row_fields(cid, missing) or current


def _find_assignable_profile_row(rows: list[dict], name: str) -> dict | None:
    """Profile row without a confirmed slot — must have a scheduled interview date."""
    key = _normalise_candidate_name_key(canonical_candidate_name(name))
    matches: list[dict] = []
    for row in rows:
        if _normalise_candidate_name_key(row.get("name") or "") != key:
            continue
        if _normalise_service_type(row.get("service_type"), row) == "round_wise":
            continue
        if _candidate_has_confirmed_slot(row):
            continue
        matches.append(row)
    if not matches:
        return None
    return matches[0]


def attach_public_slot_screenshot(
    candidate_id: str,
    *,
    data: bytes,
    original_name: str = "",
    mime_type: str = "",
    source: str = "public-upload",
) -> dict | None:
    """Save the candidate's slot confirmation screenshot on their roster row."""
    cid = _clean_str(candidate_id)
    if not cid or not data:
        return None
    caption = f"Interview slot screenshot · {source}"[:200]
    entry = add_slot_screenshot_proof(
        cid,
        data=data,
        original_name=original_name or "slot-screenshot.jpg",
        mime_type=mime_type or "image/jpeg",
        note=caption,
        metadata={
            "source_module": "slot_booking",
            "source_endpoint": "/candidates/{cid}/slot-screenshot",
            "upload_context": source,
            "booking_id": cid,
        },
    )
    if not entry:
        return None
    # Only the evidence pointer moves. The booking's own fields are not part of
    # this write at all, so attaching a screenshot cannot regress a slot that
    # was confirmed moments earlier.
    _patch_row_fields(cid, {"slot_screenshot_proof_id": entry["id"]})
    return entry


def _finish_public_slot_import(
    row: dict,
    action: str,
    *,
    technology: str = "",
    phone: str = "",
    interview_round: str = "",
    slot_image: bytes | None = None,
    slot_image_name: str = "",
    slot_image_mime: str = "",
    source: str = "public-upload",
) -> tuple[dict, str]:
    tech = canonical_technology(_clean_str(technology))
    if tech and tech not in {"", "Unspecified"}:
        existing = row_candidate_technology(row) or (row.get("technology") or "")
        if not str(existing).strip() or str(existing).strip() in {"", "Unspecified"}:
            row = update_candidate(str(row["id"]), {"technology": tech}, allow_slot_without_rules=True)
    normalized_phone = _clean_str(phone)
    if normalized_phone and row.get("id"):
        row = update_candidate(
            str(row["id"]),
            {"phone": normalized_phone},
            allow_slot_without_rules=True,
        )
    rnd = bookable_interview_round(interview_round)
    if rnd and row.get("id"):
        row = update_candidate(
            str(row["id"]),
            {"interview_round": rnd},
            allow_slot_without_rules=True,
        )
    if slot_image and row.get("id"):
        attach_public_slot_screenshot(
            str(row["id"]),
            data=slot_image,
            original_name=slot_image_name,
            mime_type=slot_image_mime,
            source=source,
        )
        row = get_candidate(str(row["id"])) or row
    return row, action


def normalise_interview_company(value: str | None) -> str:
    """A company name as typed on the booking form: one line, spaces collapsed, 120 chars."""
    return " ".join(str(value or "").split())[:120]


def set_interview_company(candidate_id: str, company: str, *, expected: str) -> dict:
    """Write one booking's company and nothing else, if it still holds `expected`.

    AI Mail Review's write (`core.interview_company_review`). The check runs on
    the row as freshly read, inside the write, so an answer never lands on a
    company someone recorded in the meantime.
    """
    def change(row: dict) -> dict:
        held = _clean_str(row.get("interview_company"))
        if held != _clean_str(expected):
            raise ValueError(f"This booking now records {held or 'no company'}. Nothing was changed.")
        return {"interview_company": normalise_interview_company(company)}

    row = _patch_row_fields(_clean_str(candidate_id), change)
    if row is None:
        raise LookupError("This interview booking was not found.")
    return row


def normalise_interview_detail(value: str | None, limit: int = 60) -> str:
    """A short booking detail (platform, time zone) as typed: one line, spaces collapsed."""
    return " ".join(str(value or "").split())[:limit]


def normalise_meeting_link(value: str | None) -> tuple[str, bool]:
    """(link, ok). Empty is fine; anything else must be one complete http(s) web address."""
    from urllib.parse import urlsplit

    text = str(value or "").strip()
    if not text:
        return "", True
    if len(text) > 600 or any(ch.isspace() for ch in text):
        return "", False
    try:
        parts = urlsplit(text)
    except ValueError:
        return "", False
    if parts.scheme not in ("http", "https") or not parts.hostname or "." not in parts.hostname:
        return "", False
    return text, True


def import_confirmed_interview_slot(**kwargs) -> tuple[dict, str]:
    """Book the slot, then record whether it consumed a Re-Service grant.

    The grant is resolved before booking because the booking itself may create
    a fresh round row; stamping the provenance afterwards lets the completed
    interview burn the benefit on whichever row originally carried it.

    `interview_company`, when the form gave one, is stamped onto the booked
    row afterwards the same way: one targeted field, so none of the booking
    paths change, and a blank never clears a company already recorded (by the
    mail pipeline, say). The meeting platform, link and time zone read off the
    invite (or typed) are stamped in the same write, on the same terms.
    """
    company = normalise_interview_company(kwargs.pop("interview_company", ""))
    time_evidence = kwargs.pop("interview_time_evidence", None)
    details = {
        "interview_platform": normalise_interview_detail(kwargs.pop("interview_platform", "")),
        "interview_meeting_link": normalise_meeting_link(kwargs.pop("interview_meeting_link", ""))[0],
        "interview_timezone": normalise_interview_detail(kwargs.pop("interview_timezone", ""), 40),
        # The invite's own time and zone beside the IST booking (P0, 7 Dec 2026).
        "interview_time_evidence": dict(time_evidence) if isinstance(time_evidence, dict) and time_evidence else None,
    }
    grant = find_re_service_grant(
        name=_clean_str(kwargs.get("name") or ""),
        phone=_clean_str(kwargs.get("phone") or ""),
        interview_round=_clean_str(kwargs.get("interview_round") or ""),
        candidate_id=_clean_str(kwargs.get("candidate_id") or ""),
    )
    row, action = _import_confirmed_interview_slot(**kwargs, duplicate_company=company)
    if grant and isinstance(row, dict) and row.get("id"):
        row = _mark_re_service_booking(
            str(row["id"]), grant_row_id=str(grant.get("id") or "")
        ) or row
    stamp = {"interview_company": company, **details} if company else dict(details)
    stamp = {key: value for key, value in stamp.items() if value and isinstance(row, dict) and _clean_str(row.get(key)) != value}
    if stamp and isinstance(row, dict) and row.get("id"):
        row = _patch_row_fields(str(row["id"]), stamp) or row
    return row, action


def record_interview_time_evidence(cid: str, evidence: dict) -> dict | None:
    """Keep the invite's own time and zone beside a booked slot.

    `evidence` is `IstConversion.evidence()` from `services.interview_timezones`:
    the source's date, clock, zone and words, and the IST values they became.
    It is stored as `interview_time_evidence` so Daily Ops can show what the
    invite said, and an audit can recompute the conversion. A targeted patch,
    for the same reason the Re-Service stamp is one: a whole-store write here
    would carry a pre-booking snapshot back over the slot just booked.
    """
    if not isinstance(evidence, dict) or not evidence:
        return None
    return _patch_row_fields(_clean_str(cid), {"interview_time_evidence": dict(evidence)})


def _mark_re_service_booking(cid: str, *, grant_row_id: str) -> dict | None:
    """Stamp Re-Service provenance straight onto the stored row.

    This deliberately bypasses update_candidate(): the normaliser there rebuilds
    rows from known columns, which would silently drop the marker and leave the
    one-time benefit unconsumable.

    It runs immediately after a booking, so it uses the targeted row patch for
    the same reason the evidence attachment does — a whole-store write here
    would carry a pre-booking snapshot back over the slot it just stamped.
    """
    return _patch_row_fields(
        cid,
        {"re_service_booking": True, "re_service_grant_row_id": grant_row_id},
    )


def _import_confirmed_interview_slot(
    *,
    name: str,
    date: str,
    time: str,
    time_end: str = "",
    notes: str = "",
    technology: str = "",
    phone: str = "",
    interview_round: str = "",
    service_type: str = "round_wise",
    source: str = "public-upload",
    payment_proof_id: str | None = None,
    pending_payment_proof: tuple[str, dict] | None = None,
    pending_payment_proofs: list[tuple[str, dict]] | None = None,
    payment_reuse: dict | None = None,
    candidate_id: str = "",
    idempotency_key: str = "",
    slot_image: bytes | None = None,
    slot_image_name: str = "",
    slot_image_mime: str = "",
    duplicate_company: str = "",
) -> tuple[dict, str]:
    """Create or assign a confirmed interview slot for a profile candidate."""
    canon = canonical_candidate_name(_clean_str(name))
    if not canon:
        raise ValueError("Candidate name is required")
    if excluded_from_public_slot_booking(canon):
        raise ValueError(f"{canon} is no longer booking interview slots.")

    is_round_wise = _normalise_service_type(service_type, {}) == "round_wise"
    booking_key = _clean_str(idempotency_key)
    if booking_key:
        # Only a row that actually carries the confirmed slot may satisfy the
        # retry. The key is written to the candidate row before the slot is
        # applied, so a confirm that was blocked afterwards leaves the key on a
        # row with no date, no time and slot_confirmed false. Matching on the
        # key alone then returned that row as a success for every later attempt
        # at the same slot — the caller saw "confirmed" while nothing was ever
        # booked, and the slot could never be re-booked because the poisoned key
        # short-circuited each retry.
        #
        # For the same reason a booking that has since been cancelled or
        # released is not the answer to this request: replaying it reported
        # "confirmed" for an interview that stays cancelled. And the rows are
        # every stored row, not the list view, which shows one row per profile
        # candidate and so hid the booking a retry was looking for.
        previous = next(
            (
                row
                for row in all_booking_rows()
                if _clean_str(row.get("booking_idempotency_key")) == booking_key
                and slot_still_stands(row)
            ),
            None,
        )
        if previous:
            return previous, "skip_exists"
    # The same submission retried is answered above with its own booking. Any
    # other request for an interview this person already holds -- the same
    # invite sent again from a fresh page -- is refused here, before a row,
    # a payment or a notification is touched.
    duplicate = find_duplicate_booking(
        candidate_id, phone=phone, date=date, time=time, time_end=time_end,
        interview_round=interview_round, company=duplicate_company,
        invite_sha256=hashlib.sha256(slot_image).hexdigest() if slot_image else "",
        name=canon,
    )
    if duplicate:
        raise DuplicateBookingError(duplicate)
    re_service_grant = find_re_service_grant(
        name=canon,
        phone=phone,
        interview_round=interview_round,
        candidate_id=candidate_id,
    )
    # A split payment presents several proofs; one is simply the common case.
    payment_proofs = list(
        pending_payment_proofs
        if pending_payment_proofs is not None
        else ([pending_payment_proof] if pending_payment_proof else [])
    )
    pay_block = None
    if not payment_proofs and not re_service_grant:
        pay_block = slot_booking_payment_block_reason(
            canon,
            payment_proof_id=payment_proof_id,
            require_payment_proof=is_round_wise,
            phone=phone,
            interview_round=interview_round,
        )
    if pay_block:
        due = merged_balance_due_for_name(canon)
        if is_round_wise and due <= 0:
            due = baseline_for_service("round_wise")
        raise PaymentDueError(
            name=canon, balance_due=due, needs_proof=not payment_proof_id,
            message="" if is_round_wise else pay_block,
        )

    day = _clean_str(date)[:10]
    if len(day) != 10:
        raise ValueError("Interview date is required (YYYY-MM-DD)")
    _refuse_far_future_date(day)
    slot_time = _clean_str(time)
    slot_end = _default_slot_time_end(slot_time, time_end)
    _validate_interview_slot_times(slot_time, slot_end)

    tech = canonical_technology(_clean_str(technology))
    normalized_phone = _clean_str(phone) if is_round_wise else ""
    rnd = bookable_interview_round(interview_round)
    if "Candidate" in source and not rnd:
        raise ValueError("Select the interview round (L1, L2, etc.)")

    rows = list_candidates(stage="all", month="all")
    reuse = dict(payment_reuse or {})
    if is_round_wise and reuse.get("reuse_allowed"):
        previous_booking_id = _clean_str(reuse.get("previousBookingId"))
        reused_payment_id = _clean_str(reuse.get("reusedPaymentId"))
        previous_booking = next(
            (row for row in rows if _clean_str(row.get("id")) == previous_booking_id),
            None,
        )
        if not previous_booking or not reused_payment_id:
            from features.payment_fraud_detection import PAYMENT_REUSE_BLOCKED_MESSAGE
            raise ValueError(PAYMENT_REUSE_BLOCKED_MESSAGE)
        _resolve_public_slot_conflicts(
            candidate_name=canon,
            date=day,
            time=slot_time,
            time_end=slot_end,
            exclude_candidate_id=previous_booking_id,
        )
        note = sanitize_candidate_notes(_clean_str(notes))
        row = _duplicate_candidate_slot(
            previous_booking,
            date=day,
            time=slot_time,
            time_end=slot_end,
            notes=note,
            interview_round=rnd,
        )
        row = update_candidate(
            str(row["id"]),
            {
                "technology": tech,
                "phone": normalized_phone,
                "previousBookingId": previous_booking_id,
                "reusedPaymentId": reused_payment_id,
            },
            allow_slot_without_rules=True,
        )
        return _finish_public_slot_import(
            row,
            "rebooked_with_reused_payment",
            technology=tech,
            phone=normalized_phone,
            interview_round=rnd,
            slot_image=slot_image,
            slot_image_name=slot_image_name,
            slot_image_mime=slot_image_mime,
            source=source,
        )
    proof_owner = _payment_proof_owner_for_slot_name(canon, payment_proof_id)
    existing = _same_slot_booking(canon, day, slot_time)
    if existing and _candidate_has_confirmed_slot(existing):
        # The one booking rule has already answered above: this person does
        # not hold *this* interview. A booking standing at the same hour is
        # therefore a different one -- another company, round or invitation
        # -- and this request books beside it. It used to be taken for the
        # same booking, and its round overwritten with this request's.
        existing = None

    _resolve_public_slot_conflicts(
        candidate_name=canon,
        date=day,
        time=slot_time,
        time_end=slot_end,
    )

    note = sanitize_candidate_notes(_clean_str(notes))

    # A round-wise receipt belongs to one independent ledger row. Book that
    # exact row so an older round or profile balance cannot be reused.
    if is_round_wise and proof_owner:
        paid_row, _proof = proof_owner
        if not _candidate_has_confirmed_slot(paid_row):
            row = assign_interview_slot(
                candidate_id=paid_row["id"],
                date=day,
                time=slot_time,
                time_end=slot_end,
                notes=note,
                interview_round=rnd,
            )
            return _finish_public_slot_import(
                row,
                "assigned_round_payment",
                technology=tech,
                phone=normalized_phone,
                interview_round=rnd,
                slot_image=slot_image,
                slot_image_name=slot_image_name,
                slot_image_mime=slot_image_mime,
                source=source,
            )

    if existing and not _candidate_has_confirmed_slot(existing):
        row = assign_interview_slot(
            candidate_id=existing["id"],
            date=day,
            time=slot_time,
            time_end=slot_end,
            notes=note,
            interview_round=rnd,
        )
        return _finish_public_slot_import(
            row,
            "assigned",
            technology=tech,
            phone=normalized_phone,
            interview_round=rnd,
            slot_image=slot_image,
            slot_image_name=slot_image_name,
            slot_image_mime=slot_image_mime,
            source=source,
        )

    profile_row = _find_assignable_profile_row(rows, canon)
    if profile_row:
        row = assign_interview_slot(
            candidate_id=profile_row["id"],
            date=day,
            time=slot_time,
            time_end=slot_end,
            notes=note,
            interview_round=rnd,
        )
        return _finish_public_slot_import(
            row,
            "assigned_profile",
            technology=tech,
            phone=normalized_phone,
            interview_round=rnd,
            slot_image=slot_image,
            slot_image_name=slot_image_name,
            slot_image_mime=slot_image_mime,
            source=source,
        )

    occupied = next(
        (
            r for r in rows
            if _normalise_candidate_name_key(r.get("name") or "") == _normalise_candidate_name_key(canon)
            and _candidate_has_confirmed_slot(r)
        ),
        None,
    )
    if occupied:
        row = _duplicate_candidate_slot(
            occupied,
            date=day,
            time=slot_time,
            time_end=slot_end,
            notes=note,
            interview_round=rnd,
        )
        return _finish_public_slot_import(
            row,
            "cloned",
            technology=tech,
            phone=normalized_phone,
            interview_round=rnd,
            slot_image=slot_image,
            slot_image_name=slot_image_name,
            slot_image_mime=slot_image_mime,
            source=source,
        )

    # Round-wise candidates without a confirmed slot can still book new rounds.
    # Find any existing row by name and clone it for the new interview slot.
    if _normalise_service_type(service_type, {}) == "round_wise":
        any_match = next(
            (
                r for r in rows
                if _normalise_candidate_name_key(r.get("name") or "") == _normalise_candidate_name_key(canon)
            ),
            None,
        )
        if any_match:
            row = _duplicate_candidate_slot(
                any_match,
                date=day,
                time=slot_time,
                time_end=slot_end,
                notes=note,
                interview_round=rnd,
            )
            return _finish_public_slot_import(
                row,
                "cloned",
                technology=tech,
                phone=normalized_phone,
                interview_round=rnd,
                slot_image=slot_image,
                slot_image_name=slot_image_name,
                slot_image_mime=slot_image_mime,
                source=source,
            )

    # Never create a candidate or a confirmed Daily Ops slot from an unmatched
    # public/import name.  A real candidate must exist first; otherwise a
    # malformed upload can silently book someone who has no interview.
    # EXCEPTIONS: preset slot bookers (public_slot_booker_names()) and round-wise
    # bookings — round-wise clients type the name themselves per round, so a
    # first-time name must not be blocked.
    canon_key = _normalise_candidate_name_key(canon)
    is_preset = any(
        _normalise_candidate_name_key(n) == canon_key
        for n in public_slot_booker_names()
    )
    is_round_wise = _normalise_service_type(service_type, {}) == "round_wise"
    if is_preset or is_round_wise:
        # Auto-create the candidate record, then book the slot through the normal
        # assign path so it lands as a confirmed slot (slot_confirmed, booking
        # source, attendee) exactly like a booking for an existing candidate.
        auto_tech = tech or row_candidate_technology({"name": canon})
        # A booking made through the form names no referrer; it belongs to the
        # registry's default slot booker until someone sets another (owner, 24 Nov).
        auto_ref = default_slot_booker_reference()
        new_candidate = create_candidate({
            "name": canon,
            "technology": auto_tech or "Unspecified",
            "phone": normalized_phone,
            "reference": auto_ref,
            "stage": "in_progress",
            "service_type": service_type or "round_wise",
        })
        new_candidate = assign_interview_slot(
            candidate_id=new_candidate["id"],
            date=day,
            time=slot_time,
            time_end=slot_end,
            notes=note,
            interview_round=rnd,
            interview_booking_source="candidate_booked",
        )
        return _finish_public_slot_import(
            new_candidate,
            "auto_created",
            technology=auto_tech,
            phone=normalized_phone,
            interview_round=rnd,
            slot_image=slot_image,
            slot_image_name=slot_image_name,
            slot_image_mime=slot_image_mime,
            source=source,
        )

    raise ValueError(
        f"No existing candidate matched {canon}. Add/select the candidate before booking an interview slot."
    )


def finalize_public_booking_payment(
    row: dict,
    *,
    pending_payment_proof: tuple[str, dict] | None = None,
    pending_payment_proofs: list[tuple[str, dict]] | None = None,
    payment_reuse: dict | None = None,
    idempotency_key: str = "",
) -> dict:
    """Attach temporary payment evidence only after booking confirmation.

    A fee settled in instalments arrives as several proofs. Each is attached in
    turn and the recorded payment is then derived from everything on the row,
    so 2,000 + 1,000 + 2,000 is recorded as the 5,000 it is.
    """
    cid = _clean_str(row.get("id"))
    if not cid:
        raise ValueError("Confirmed candidate record is missing")

    booking_key = _clean_str(idempotency_key)
    current = get_candidate(cid) or row
    patch: dict = {}
    if booking_key and _clean_str(current.get("booking_idempotency_key")) != booking_key:
        patch["booking_idempotency_key"] = booking_key
    reuse = dict(payment_reuse or {})
    if reuse.get("reuse_allowed"):
        previous_booking_id = _clean_str(reuse.get("previousBookingId"))
        reused_payment_id = _clean_str(reuse.get("reusedPaymentId"))
        if not previous_booking_id or not reused_payment_id:
            from features.payment_fraud_detection import PAYMENT_REUSE_BLOCKED_MESSAGE
            raise ValueError(PAYMENT_REUSE_BLOCKED_MESSAGE)
        patch["previousBookingId"] = previous_booking_id
        patch["reusedPaymentId"] = reused_payment_id

    proofs = list(
        pending_payment_proofs
        if pending_payment_proofs is not None
        else ([pending_payment_proof] if pending_payment_proof else [])
    )
    # Linking money is all-or-nothing. A split payment that attaches its
    # first instalment and then fails on the second used to leave the first
    # one spent: the row kept a claim on a receipt for a booking that never
    # completed, and the payer could not retry with it.
    attached_now: list[str] = []
    try:
        for path, pending in proofs:
            pending_id = _clean_str(pending.get("id"))
            existing_proof = next(
                (
                    proof
                    for proof in (current.get("payment_proofs") or [])
                    if _clean_str(proof.get("pending_proof_id")) == pending_id
                ),
                None,
            )
            if not existing_proof:
                with open(path, "rb") as handle:
                    raw = handle.read()
                verification = dict(pending.get("verification") or {})
                fraud_check = dict(pending.get("fraud_check") or {})
                entry = add_payment_proof(
                    cid,
                    data=raw,
                    original_name=_clean_str(pending.get("original_name")) or "payment.jpg",
                    mime_type=_clean_str(pending.get("mime_type")) or "image/jpeg",
                    note=_clean_str(pending.get("note"))
                    or "Verified payment proof · submit-slot",
                    metadata={
                        "pending_proof_id": pending_id,
                        "sha256": pending.get("sha256") or fraud_check.get("sha256") or "",
                        "fraud_decision": fraud_check.get("decision") or "",
                        "fraud_reasons": fraud_check.get("reasons") or [],
                        "fraud_warnings": fraud_check.get("warnings") or [],
                        "utr_number": str(
                            verification.get("utr_number")
                            or verification.get("reference_number")
                            or verification.get("transaction_id")
                            or ""
                        ),
                        "transaction_id": verification.get("transaction_id") or "",
                        "payment_status": verification.get("status") or "",
                        "company_payment_verified": bool(
                            verification.get("company_payment_verified")
                        ),
                        "booking_eligible": bool(verification.get("booking_eligible")),
                        "verification_state": verification.get("verification_state") or "",
                        "receiver_name": verification.get("receiver_name") or "",
                        "receiver_upi_id": verification.get("receiver_upi_id") or "",
                        "receiver_phone": verification.get("receiver_phone") or "",
                        "receiver_account": verification.get("receiver_account") or "",
                        "receiver_type": verification.get("receiver_type") or "company",
                        "verified_amount": int(verification.get("amount") or 0),
                        "payment_scope": verification.get("payment_scope") or "",
                        "source_module": "public_slot_confirmation",
                    },
                )
                if not entry:
                    raise ValueError("Could not attach verified payment proof")
                attached_now.append(_clean_str(entry.get("id")))
                current = get_candidate(cid) or current

        if proofs:
            # The proofs decide the amount, not the invoice. Booking used to add
            # the amount *due* and clamp the running total to the expected figure,
            # so a candidate who paid ₹6,000 against a ₹5,000 minimum was recorded
            # as having paid ₹5,000. Expected is a floor, not a ceiling. Summing
            # over every attached proof is also what makes a split payment add up;
            # verified_proof_total counts one transaction once, however many times
            # its screenshot was uploaded.
            patch["payment"] = payment_receipts.verified_proof_total(
                partition_candidate_attachments(current)["payment_proofs"]
            )

        if patch:
            current = update_candidate(cid, patch, allow_slot_without_rules=True)
        if reuse.get("reuse_allowed"):
            previous = get_candidate(_clean_str(reuse.get("previousBookingId")))
            if not previous:
                from features.payment_fraud_detection import PAYMENT_REUSE_BLOCKED_MESSAGE
                raise ValueError(PAYMENT_REUSE_BLOCKED_MESSAGE)
            existing_rebooking_id = _clean_str(previous.get("paymentReusedByBookingId"))
            if existing_rebooking_id and existing_rebooking_id != cid:
                from features.payment_fraud_detection import PAYMENT_REUSE_BLOCKED_MESSAGE
                raise ValueError(PAYMENT_REUSE_BLOCKED_MESSAGE)
            update_candidate(
                str(previous["id"]),
                {"paymentReusedByBookingId": cid},
                allow_slot_without_rules=True,
            )
    except Exception:
        detach_booking_payment_proofs(cid, attached_now)
        raise
    return current


def detach_booking_payment_proofs(cid: str, proof_ids) -> dict | None:
    """Undo payment linkage for a booking that did not complete.

    Attaching a proof is what consumes a payment: the fraud check scans the
    payment evidence attached to candidate rows, so a receipt that reaches a
    row is spent from then on. A confirmation that attaches evidence and then
    fails leaves the payer unable to retry with the receipt they actually paid
    with -- refused, correctly by its own logic, as "already linked to an
    active or completed booking" for a booking that never happened.

    So the linkage has to be undoable for exactly as long as the booking is
    still in doubt. This removes the attachment records named by `proof_ids`
    and re-derives the recorded payment from what is left, which is what makes
    a failed attempt leave no trace on the money.

    The uploaded file itself is deliberately kept: it is evidence, it is
    already mirrored into the managed evidence store, and nothing reads an
    orphaned file. Only the row's claim on it goes.
    """
    target = _clean_str(cid)
    wanted = {_clean_str(pid) for pid in (proof_ids or []) if _clean_str(pid)}
    if not target or not wanted:
        return None

    def _detach(row: dict) -> dict:
        kept = [
            proof
            for proof in (row.get("payment_proofs") or [])
            if _clean_str(proof.get("id")) not in wanted
        ]
        return {"payment_proofs": kept}

    row = _patch_row_fields(target, _detach)
    if row is None:
        return None
    # The amount is derived from the evidence, so it has to be re-derived once
    # the evidence is gone -- otherwise the row keeps the money it no longer
    # has proof of.
    remaining = partition_candidate_attachments(row)["payment_proofs"]
    return update_candidate(
        target,
        {"payment": payment_receipts.verified_proof_total(remaining)},
        allow_slot_without_rules=True,
    ) or row


def _slot_picker_dedupe_key(row: dict) -> str:
    return _normalise_candidate_name_key(
        canonical_candidate_name((row.get("name") or "").strip())
    )


def _slot_picker_row_score(row: dict, *, prefer_react_js: bool = False) -> tuple:
    """Prefer React JS profile, then rows without a date, then contact/payment."""
    tech = _technology_key(row_candidate_technology(row) or "")
    react_js = 1 if prefer_react_js and tech == "react js" else 0
    has_date = 1 if (row.get("date") or "").strip() else 0
    has_phone = 1 if (row.get("phone") or "").strip() else 0
    payment = int(row.get("payment") or 0)
    return (react_js, 0 if has_date else 1, has_phone, payment)


def _public_slot_booking_excluded_keys() -> frozenset[str]:
    return frozenset(
        _normalise_candidate_name_key(canonical_candidate_name(n))
        for n in public_slot_booking_excluded()
    )


def excluded_from_public_slot_booking(name: str) -> bool:
    key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
    return key in _public_slot_booking_excluded_keys()


def _public_slot_url() -> str:
    base = (os.environ.get("OPERATIONS_PUBLIC_URL") or "").strip().rstrip("/")
    return f"{base}/submit-slot" if base else "the configured Operations submit-slot page"


def resolve_public_slot_candidate_from_hint(hint: str) -> tuple[str | None, str]:
    """Map WhatsApp display name / caption to a single public slot booker name."""
    raw = re.sub(r"^~\s*", "", _clean_str(hint))
    if not raw:
        return None, "Could not identify candidate — use the submit-slot link and pick your name."

    direct = canonical_candidate_name(raw)
    if direct and not excluded_from_public_slot_booking(direct):
        for preset in public_slot_booker_names():
            if _normalise_candidate_name_key(preset) == _normalise_candidate_name_key(direct):
                return canonical_candidate_name(preset), ""

    matches: list[str] = []
    lower = raw.lower()
    for hint_key, name_parts in _candidate_search_hints().items():
        if len(hint_key) >= 4 and hint_key in lower:
            for preset in public_slot_booker_names():
                if excluded_from_public_slot_booking(preset):
                    continue
                pk = _normalise_candidate_name_key(preset)
                if any(part in pk for part in name_parts):
                    matches.append(canonical_candidate_name(preset))
    for preset in public_slot_booker_names():
        if excluded_from_public_slot_booking(preset):
            continue
        if candidate_matches_search(preset, raw):
            matches.append(canonical_candidate_name(preset))
    uniq = []
    seen: set[str] = set()
    for name in matches:
        key = _normalise_candidate_name_key(name)
        if key and key not in seen:
            seen.add(key)
            uniq.append(name)
    if len(uniq) == 1:
        return uniq[0], ""
    if len(uniq) > 1:
        return None, (
            f"Multiple candidates match “{raw}”. "
            f"Book via {_public_slot_url()} and select your name."
        )
    return None, (
        f"Could not match “{raw}” to a candidate. "
        f"Use {_public_slot_url()} and pick your name from the list."
    )


@reads_one_snapshot
def interview_slot_picker_rows(
    *,
    reference: str | None = None,
    attendee_reference: str | None = None,
    channel: str | None = None,
    include_payment_state: bool = True,
) -> list[dict]:
    """In-progress candidates for the slot dropdown — one entry per profile name."""
    rows = list_candidates(stage="in_progress", month="all", reference=reference)
    ch = (channel or "").strip().lower()
    profile_channel = ch in {"", "profile", "profile_service"}
    if ch == "round_wise":
        rows = [
            r for r in rows
            if _normalise_service_type(r.get("service_type"), r) == "round_wise"
        ]
    elif profile_channel:
        rows = [
            r for r in rows
            if _normalise_service_type(r.get("service_type"), r) != "round_wise"
        ]
    viewer = (attendee_reference or "").strip()
    if viewer and _is_interview_attender_reference(viewer):
        key = viewer.lower()
        rows = [
            r for r in rows
            if _reference_key(row_interview_attendee(r)) == key
        ]

    best: dict[str, dict] = {}
    for row in rows:
        if excluded_from_public_slot_booking(row.get("name") or ""):
            continue
        dedupe = _slot_picker_dedupe_key(row)
        prev = best.get(dedupe)
        score = _slot_picker_row_score(row, prefer_react_js=profile_channel)
        if prev is None or score > _slot_picker_row_score(prev, prefer_react_js=profile_channel):
            best[dedupe] = row
    rows = list(best.values())
    rows.sort(key=lambda r: (r.get("name") or "").lower())
    out: list[dict] = []
    for r in rows:
        canon = canonical_candidate_name((r.get("name") or "").strip())
        entry = {
            "id": r.get("id"),
            "name": canon,
            "technology": row_candidate_technology(r) or r.get("technology") or "",
            "phone": r.get("phone") or "",
            "date": r.get("date") or "",
            "time": r.get("time") or "",
            "service_type": r.get("service_type") or "",
        }
        if include_payment_state:
            entry.update(_slot_picker_payment_state(canon))
        out.append(entry)
    out.sort(key=lambda r: (r.get("name") or "").lower())
    return out



def _slot_picker_payment_state(name: str) -> dict:
    due = merged_balance_due_for_name(name)
    lock = booking_payment_lock(name, due=due)
    return {
        "balance_due": due,
        "needs_payment_proof": bool(lock["blocked"]),
        "payment_blocked": bool(lock["blocked"]),
        "first_slot": bool(lock["first_slot"]),
        "payment_message": lock["message"] or lock["reminder"],
    }

def eligible_profile_slot_candidate(name: str, candidate_id: str = "") -> dict | None:
    """The subscribed Profile Service candidate a public booking is for, or None.

    Profile Service books an existing, subscribed candidate -- one the Book
    Interview Slot picker lists: on Candidates, profile service, In progress,
    not barred from public booking (interview_slot_picker_rows). A name that is
    not one of them is refused rather than matched loosely or created, so the
    form cannot make a duplicate candidate or book a client who is not
    subscribed (Selected, dropped, rejected, round-wise, or unknown). When the
    form sends the chosen candidate's id it must be that same person's row.
    """
    key = _normalise_candidate_name_key(canonical_candidate_name(_clean_str(name)))
    if not key:
        return None
    entry = next(
        (
            option for option in interview_slot_picker_rows(channel="profile", include_payment_state=False)
            if _normalise_candidate_name_key(option.get("name") or "") == key
        ),
        None,
    )
    if entry is None:
        return None
    cid = _clean_str(candidate_id)
    if cid and cid != _clean_str(entry.get("id")):
        row = get_candidate(cid)
        if not row or _normalise_candidate_name_key(canonical_candidate_name(row.get("name") or "")) != key:
            return None
    return {**entry, **_slot_picker_payment_state(entry["name"])}


def interview_candidate_filter_options(
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    channel: str | None = None,
    viewer_reference: str | None = None,
    filter_attendee: str | list[str] | None = None,
) -> list[dict]:
    """Unique candidate names for roster filters — same store rows as interview monitor."""
    start = (from_date or "").strip()[:10]
    end = (to_date or "").strip()[:10]
    if len(start) == 10 and len(end) == 10:
        rows = _interview_rows_for_range(start, end)
        rows = _filter_interview_rows(
            rows,
            viewer_reference=viewer_reference,
            filter_attendee=filter_attendee,
            filter_channel=channel,
        )
    else:
        rows = [
            _with_computed(raw)
            for raw in (_load().get("candidates") or [])
            if raw.get("stage") == "in_progress"
        ]
        rows = _filter_interview_rows(
            rows,
            viewer_reference=viewer_reference,
            filter_attendee=filter_attendee,
            filter_channel=channel,
        )

    seen: set[str] = set()
    options: list[dict] = []
    for row in rows:
        display = canonical_candidate_name((row.get("name") or "").strip())
        if not display:
            continue
        key = _normalise_candidate_name_key(display)
        if key in seen:
            continue
        seen.add(key)
        options.append({"value": display, "label": display})

    options.sort(key=lambda item: item["label"].lower())
    return options


def update_candidate(
    cid: str,
    patch: dict,
    *,
    allow_slot_without_rules: bool = False,
) -> dict | None:
    # A change of date or time can put a booking on an interview the person
    # already holds -- which is how one interview came to be booked twice on
    # 12 Oct: a booking stored on 10 Dec (the invite's 12/10 read the wrong
    # way round) was corrected to 12 Oct, where the re-submitted booking
    # already stood. Such a change is decided under the booking lock.
    if isinstance(patch, dict) and ("date" in patch or "time" in patch):
        with BOOKING_LOCK:
            return _update_candidate(cid, patch, allow_slot_without_rules=allow_slot_without_rules)
    return _update_candidate(cid, patch, allow_slot_without_rules=allow_slot_without_rules)


def _refuse_move_onto_held_interview(row: dict, patch: dict) -> None:
    """Raise when this standing booking's new day/start is an interview already held."""
    if not slot_still_stands(row):
        return
    new_day = _clean_str(patch.get("date") if "date" in patch else row.get("date"))[:10]
    new_time = _clean_str(patch.get("time") if "time" in patch else row.get("time"))
    if new_day == _clean_str(row.get("date"))[:10] and (
        normalise_interview_clock(new_time) == normalise_interview_clock(row.get("time") or "")
    ):
        return
    moved = {**row, **{k: patch[k] for k in ("time_end", "interview_round", "interview_company") if k in patch}}
    twin = find_duplicate_booking(
        _clean_str(row.get("id")), phone=_clean_str(row.get("phone")), date=new_day, time=new_time,
        time_end=_clean_str(moved.get("time_end")), interview_round=_clean_str(moved.get("interview_round")),
        company=_clean_str(moved.get("interview_company")),
        calendar_uid=_clean_str(row.get("interview_calendar_uid")),
        source_message_id=_clean_str(row.get("interview_source_message_id")),
        booking_type=_clean_str(row.get("booking_type")) or "Interview",
        invite_fingerprints=booking_invite_fingerprints(row),
        exclude_ids={_clean_str(row.get("id"))},
    )
    if twin:
        raise DuplicateBookingError(twin, moving=True)


def _same_profile_record_ids(row: dict, rows: list[dict]) -> set[str]:
    """The records a Save of `row` speaks for: that person's profile, as the
    Candidates table draws it (`_profile_group_key`), taken before the Save.

    This used to be every profile record sharing the row's phone *or* its name.
    11 Oct: a candidate's record had been given another person's number, and the
    Save that put his own number back copied his name, phone, email, stage,
    technology and referrer onto all 13 of that person's records -- her April
    and May interviews then showed in Daily Ops as his, and her verified payment
    proof, now on "his" profile, was deleted as a duplicate. A shared phone or a
    shared name is not one person; the table already keeps them apart, and a
    Save now writes to exactly the records the table shows as this profile.
    """
    profile_rows = [
        other for other in rows
        if other.get("id")
        and _normalise_service_type(other.get("service_type"), other) != "round_wise"
    ]
    phones_by_name = _phones_by_name_key(profile_rows)
    own_key = _profile_group_key(row, phones_by_name)
    if not own_key:
        return set()
    return {
        str(other.get("id"))
        for other in profile_rows
        if _profile_group_key(other, phones_by_name) == own_key
    }


def _update_candidate(
    cid: str,
    patch: dict,
    *,
    allow_slot_without_rules: bool = False,
) -> dict | None:
    data = _load()
    rows = data.get("candidates") or []
    for i, r in enumerate(rows):
        if r.get("id") == cid:
            if "date" in patch or "time" in patch:
                _refuse_move_onto_held_interview(r, patch)
            original_phone_key = candidate_phone_identity(r.get("phone"))
            profile_identity_ids = _same_profile_record_ids(r, rows)
            allowed_patch = {k: v for k, v in patch.items() if k in _ALLOWED_FIELDS}
            # A typed Received amount is not authoritative. Where verified proof
            # evidence exists the proofs decide the total, so a manual edit
            # cannot quietly disagree with them.
            #
            # But `has_proof_evidence` is true as soon as a proof is ATTACHED,
            # not once one is verified, and `verified_proof_total` counts only
            # verified ones. A row whose proofs are all pending or under review
            # therefore had its recorded amount forced to the verified total,
            # which is zero -- so uploading two genuine screenshots that the
            # engine could not confirm erased a recorded 20,000.
            #
            # `recalculate_received_total` already refuses that exact reduction,
            # in those words: on a row that was never under proof control a
            # shortfall almost always means the payment predates proof capture,
            # and reducing the total would delete real money. The same rule
            # applies here. Proofs still win when they raise the figure, and
            # they win outright once the row is genuinely proof-controlled.
            if "payment" in allowed_patch:
                existing_proofs = partition_candidate_attachments(r)["payment_proofs"]
                if payment_receipts.has_proof_evidence(existing_proofs):
                    proof_total = payment_receipts.verified_proof_total(existing_proofs)
                    recorded = int(r.get("payment") or 0)
                    controlled = _coerce_bool(r.get("payment_proof_controlled"))
                    if controlled or proof_total > 0:
                        # Proofs speak. They may raise the total freely; they may
                        # lower it only once the row is genuinely proof-
                        # controlled, because on any other row a shortfall
                        # almost always means the payment predates proof
                        # capture and reducing it would delete real money --
                        # the rule recalculate_received_total already applies.
                        allowed_patch["payment"] = (
                            proof_total
                            if controlled or proof_total >= recorded
                            else recorded
                        )
                    else:
                        # Every attached proof is pending, queued, under review
                        # or refused. A verified total of zero is not a
                        # statement that zero rupees arrived; it is the absence
                        # of a statement, so the proofs decide nothing here.
                        #
                        # The submitted figure is accepted only where it does
                        # not reduce what is on record. Letting it reduce is
                        # what erased a recorded 20,000, and leaving that open
                        # to any caller -- not only the edit form -- is what
                        # made the erasure possible in the first place. A
                        # genuine reduction needs the proofs adjudicated, which
                        # puts the row under proof control and lets the branch
                        # above apply it.
                        typed = int(allowed_patch.get("payment") or 0)
                        allowed_patch["payment"] = max(typed, recorded)
            preview = _normalise(allowed_patch, existing=r)
            _refuse_far_future_date(preview.get("date"), r.get("date"))
            is_dropped = preview.get("stage") == "dropped"
            phone_key = candidate_phone_identity(preview.get("phone"))
            name_key = _normalise_candidate_name_key(preview.get("name") or "")
            if not is_dropped and phone_key and _normalise_service_type(preview.get("service_type"), preview) != "round_wise":
                conflict = next(
                    (
                        other for other in rows
                        if other.get("id") != cid
                        and other.get("stage") == "in_progress"
                        and _normalise_service_type(other.get("service_type"), other) != "round_wise"
                        and candidate_phone_identity(other.get("phone")) == phone_key
                        and _normalise_candidate_name_key(other.get("name") or "") != name_key
                    ),
                    None,
                )
                # Renaming an existing profile must not conflict with its own
                # legacy slot clones, which intentionally share the same phone.
                same_existing_identity = bool(
                    original_phone_key and phone_key == original_phone_key
                )
                if conflict and not same_existing_identity:
                    raise ValueError(
                        f"Phone {preview.get('phone')} already belongs to active candidate {conflict.get('name')}."
                    )
            if not is_dropped and preview.get("slot_confirmed") and not _coerce_bool(r.get("slot_confirmed")):
                if not allow_slot_without_rules:
                    reason = slot_confirm_block_reason(_with_computed(preview))
                    if reason:
                        raise ValueError(reason)
            rows[i] = _normalise_keeping_stored(allowed_patch, existing=r)
            # Profile-service slot clones represent one commercial agreement.
            # Keep shared financial fields identical so list-page consolidation
            # cannot resurrect an older, higher value after an edit.
            shared_keys = {
                "name", "stage", "phone", "email", "technology",
                "payment", "expected_payment", "follow_up", "reference",
                "consultancy", "bgv_certificates", "ctc_percentage",
                "placement_ctc", "placement_fee_received",
            }
            shared_patch = {k: rows[i].get(k) for k in shared_keys if k in allowed_patch}
            if shared_patch and _normalise_service_type(rows[i].get("service_type"), rows[i]) != "round_wise":
                for j, clone in enumerate(rows):
                    if j == i or _normalise_service_type(clone.get("service_type"), clone) == "round_wise":
                        continue
                    if str(clone.get("id")) not in profile_identity_ids:
                        continue
                    rows[j] = _normalise_keeping_stored(shared_patch, existing=clone)
            data["candidates"] = rows
            _save(data)
            return _with_computed(rows[i])
    return None


def delete_candidate(cid: str) -> bool:
    data = _load()
    before = data.get("candidates") or []
    after = [r for r in before if r.get("id") != cid]
    if len(after) == len(before):
        return False
    data["candidates"] = after
    _save(data)
    return True


def _row_month(row: dict) -> str:
    """Extract a 'YYYY-MM' bucket from a row's lead date. Empty string if the
    date is missing or unparseable — those rows go into the 'undated' bin
    and only show up when month filter is 'all'."""
    raw = _row_lead_date(row)
    if not raw:
        return ""
    # Already normalised on insert (YYYY-MM-DD) so a slice is enough.
    if len(raw) >= 7 and raw[4] == "-":
        return raw[:7]
    return ""


def _row_display_month(row: dict) -> str:
    """Month the candidate was registered (logged_date).

    Slot booking must NOT move a candidate to a different month.
    Uses logged_date (when the lead was first added) as the canonical month.
    Falls back to date only if logged_date is not available.
    """
    logged = _clean_str(row.get("logged_date"))[:10]
    if len(logged) >= 7 and logged[4] == "-":
        return logged[:7]
    # Fallback to date if logged_date missing
    visible = _clean_str(row.get("date"))[:10]
    if len(visible) >= 7 and visible[4] == "-":
        return visible[:7]
    return ""


def _row_in_month(row: dict, month: str) -> bool:
    """Match only the visible display date (the 'date' column in the table).

    The month filter should show/hide rows based on what the user sees
    in the Date column — not internal logged_date metadata.
    """
    if not month or month == "all":
        return True
    return _row_display_month(row) == month


def _handler_reference_options(
    all_rows: list[dict],
    *,
    month: str | None,
    scope_key: str | None = None,
) -> list[dict]:
    """All distinct referrers for handler filter dropdowns.

    Includes handlers with zero candidates in the active month so admins can
    still pick any referrer while a month filter is applied."""
    month_rows = all_rows
    if month and month != "all":
        month_rows = [r for r in all_rows if _row_in_month(r, month)]

    # The filter badge must describe the same consolidated profile rows that
    # the Candidates table renders.  Counting raw interview-slot duplicates
    # here made labels such as "Referrer One · 4" disagree with a 3-row table.
    month_rows = _collapse_profile_candidates(month_rows)

    month_counts: dict[str, int] = {}
    for r in month_rows:
        ref_raw = (r.get("reference") or "").strip()
        if not ref_raw or ref_raw.lower() == "unknown":
            continue
        name = _canonical_reference_name(ref_raw)
        key = _reference_key(name)
        month_counts[key] = month_counts.get(key, 0) + 1

    display_names: dict[str, str] = {}
    total_counts: dict[str, int] = {}
    for preset in handler_reference_presets():
        name = _canonical_reference_name(preset)
        if not name:
            continue
        key = _reference_key(name)
        display_names[key] = name
        total_counts.setdefault(key, 0)
    for r in _collapse_profile_candidates(all_rows):
        ref_raw = (r.get("reference") or "").strip()
        if not ref_raw or ref_raw.lower() == "unknown":
            continue
        name = _canonical_reference_name(ref_raw)
        key = _reference_key(name)
        display_names[key] = _prefer_reference_display(display_names.get(key, name), ref_raw)
        total_counts[key] = total_counts.get(key, 0) + 1

    keys = list(display_names.keys())
    if scope_key:
        keys = [k for k in keys if k == scope_key]

    options = [
        {
            "name": display_names[key],
            "month_count": month_counts.get(key, 0),
            "total_count": total_counts.get(key, 0),
        }
        for key in keys
    ]
    options.sort(
        key=lambda item: (
            -item["month_count"],
            -item["total_count"],
            item["name"].lower(),
        ),
    )
    return options


def available_months(rows: list[dict] | None = None) -> list[dict]:
    """Return YYYY-MM buckets, sorted newest first. Each entry has
    {value, label, count, is_current}.

    The current calendar month is ALWAYS included at the top of the list,
    even when it has zero candidates — that way the operator can switch
    to "this month" right after adding a new row without having to
    refresh the page. Same goes for the previous month (helps with
    end-of-month edge cases when working across timezones)."""
    if rows is None:
        rows = list_candidates()
    counts: dict[str, int] = {}
    for r in rows:
        m = _row_display_month(r)
        if m:
            counts[m] = counts.get(m, 0) + 1

    # Ensure current month + last month are present even when empty.
    today = datetime.now(timezone.utc)
    current = today.strftime("%Y-%m")
    counts.setdefault(current, 0)

    prev_year = today.year if today.month > 1 else today.year - 1
    prev_month = today.month - 1 if today.month > 1 else 12
    counts.setdefault(f"{prev_year:04d}-{prev_month:02d}", 0)

    sorted_months = sorted(counts.keys(), reverse=True)
    out = []
    month_names = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    for m in sorted_months:
        try:
            year, mo = m.split("-")
            label = f"{month_names[int(mo) - 1]} {year}"
        except (ValueError, IndexError):
            label = m
        out.append({
            "value": m,
            "label": label,
            "count": counts[m],
            "is_current": m == current,
        })
    return out


def _month_add(month: str, delta: int) -> str:
    year, mon = (int(part) for part in month[:7].split("-"))
    index = year * 12 + (mon - 1) + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _salary_months_before(records: list[dict], target_month: str) -> list[str]:
    """Every calendar month from the earliest salary start up to ``target_month`` (exclusive)."""
    starts = sorted(
        str(r.get("active_from") or "")[:7]
        for r in records
        if re.fullmatch(r"\d{4}-\d{2}", str(r.get("active_from") or "")[:7])
    )
    if not starts or starts[0] >= target_month:
        return []
    months: list[str] = []
    month = starts[0]
    while month < target_month and len(months) < 600:
        months.append(month)
        month = _month_add(month, 1)
    return months


def _carry_forward_balances(
    target_month: str,
    scope_key: str | None = None,
    service_type_filter: str | None = None,
) -> dict[str, dict]:
    """Compute cumulative candidate earnings and payouts made for each handler
    across ALL months strictly BEFORE `target_month`.

    Returns {handler_key: {"prior_commission": int, "prior_paid": int}}

    This is READ-ONLY — no writes, no data mutations.
    """
    if not target_month or target_month == "all":
        return {}

    # ── Cumulative commission and complimentary amounts from prior months ──
    store_data = _load()
    all_rows = [_with_computed(r) for r in (store_data.get("candidates") or [])]
    if service_type_filter and service_type_filter != "all":
        all_rows = [r for r in all_rows if _normalise_service_type(r.get("service_type"), r) == service_type_filter]

    # Only consider candidates from months strictly before target_month
    prior_rows = [r for r in all_rows if _row_display_month(r) and _row_display_month(r) < target_month]
    # Exclude April & May 2026 — those months are treated as fully settled
    prior_rows = [r for r in prior_rows if _row_display_month(r) not in ("2026-04", "2026-05")]
    # Deduplicate using the same logic as stats
    prior_rows = _stats_rows_deduped(prior_rows)

    # Which prior months actually moved each handler's balance. The UI states a
    # reason for the opening balance, and "carried from June" is only honest if
    # it names the months that really contributed.
    prior_months: dict[str, set[str]] = {}

    def _note_month(key: str, month_value: str | None) -> None:
        if key and month_value:
            prior_months.setdefault(key, set()).add(month_value)

    # Profile-closure complimentary is earned differently from ordinary
    # commission — it can even come from another handler's candidate — so it is
    # tracked separately. A carried balance that turns out to be an unpaid
    # closure complimentary should say so rather than read as generic arrears.
    prior_complimentary: dict[str, int] = {}
    prior_complimentary_count: dict[str, int] = {}

    prior_commission: dict[str, int] = {}
    for r in prior_rows:
        for ref_key, handler_share in handler_earning_allocations(r).items():
            if scope_key and ref_key != scope_key:
                continue
            prior_commission[ref_key] = prior_commission.get(ref_key, 0) + handler_share
            if handler_share:
                _note_month(ref_key, _row_display_month(r))

        closure_admin_key = _reference_key(profile_closure_admin_reference())
        row_reference = _reference_key(r.get("reference") or "")
        for comp_key, comp_amount in (
            (closure_admin_key, admin_complimentary_amount(r)),
            (row_reference, referrer_complimentary_amount(r)),
        ):
            if not comp_amount or not comp_key or comp_key == "unknown":
                continue
            if scope_key and comp_key != scope_key:
                continue
            prior_complimentary[comp_key] = (
                prior_complimentary.get(comp_key, 0) + comp_amount
            )
            prior_complimentary_count[comp_key] = (
                prior_complimentary_count.get(comp_key, 0) + 1
            )
            # Credit the month the profile actually closed, so the reason shown
            # against an opening balance names the closure month rather than
            # the month the lead happened to be registered in.
            _note_month(comp_key, _row_closure_month(r))

    # Every source below subtracts from — or adds to — a real payable balance.
    # If one cannot be read, the arithmetic still completes and still looks
    # confident, which is how a missing store once turned into overstated money
    # on screen. Record the failure instead of absorbing it.
    unreconciled_sources: list[str] = []

    # ── Cumulative salary from prior months ──
    prior_salary: dict[str, int] = {}
    try:
        from features import handler_salaries as _hs
        if not _hs.store_available():
            raise AccountingSourceUnavailable("handler_salaries")
        # Salary is owed for every calendar month a record covers, whether or
        # not anyone registered a candidate that month. Walking only the months
        # that had candidates dropped a salaried month with none from every
        # later opening balance, so the ledger stopped chaining.
        prior_month_set = _salary_months_before(_hs.list_salaries(), target_month)
        for pm in prior_month_set:
            if pm >= target_month:
                continue
            # Skip April & May 2026 — treated as settled
            if pm in ("2026-04", "2026-05"):
                continue
            sal = _hs.salary_owed_by_handler(month=pm)
            for key, sbucket in sal.items():
                if scope_key and key != scope_key:
                    continue
                owed_here = int(sbucket.get("owed") or 0)
                prior_salary[key] = prior_salary.get(key, 0) + owed_here
                if owed_here:
                    _note_month(key, pm)
    except Exception as exc:
        unreconciled_sources.append("handler_salaries")
        _log.error(
            "carry-forward: salary source unavailable, balances are unreconciled (%s)",
            exc.__class__.__name__,
        )

    # ── Cumulative payouts from prior months ──
    prior_paid: dict[str, int] = {}
    try:
        from features import handler_expenses as _he
        if not _he.store_available():
            raise AccountingSourceUnavailable("handler_expenses")
        # Get ALL expenses, then filter to months < target_month
        all_expenses = _he.list_expenses()
        for exp in all_expenses:
            exp_month = (exp.get("date") or "")[:7] if len(exp.get("date") or "") >= 7 else ""
            if not exp_month or exp_month >= target_month:
                continue
            # Skip April & May 2026 — treated as settled
            if exp_month in ("2026-04", "2026-05"):
                continue
            ref = (exp.get("reference") or "").strip()
            if not ref:
                continue
            key = ref.lower()
            if scope_key and key != scope_key:
                continue
            amount = int(exp.get("amount") or 0)
            prior_paid[key] = prior_paid.get(key, 0) + amount
            if amount:
                _note_month(key, exp_month)
    except Exception as exc:
        unreconciled_sources.append("handler_expenses")
        _log.error(
            "carry-forward: payout source unavailable, balances are unreconciled (%s)",
            exc.__class__.__name__,
        )

    # Sponsored candidate payments received by a referrer are recovered from
    # that referrer's future commission.
    prior_recoveries: dict[str, int] = {}
    try:
        from features.payment_verification_engine import ledger_available, ledger_entries
        if not ledger_available():
            raise AccountingSourceUnavailable("payment_verification_ledger")
        for entry in ledger_entries(action="referrer_recovery"):
            entry_month = str(entry.get("payment_date") or entry.get("created_at") or "")[:7]
            if not entry_month or entry_month >= target_month or entry_month in ("2026-04", "2026-05"):
                continue
            key = _reference_key(entry.get("referrer") or entry.get("receiver_registry_name") or "")
            if not key or (scope_key and key != scope_key):
                continue
            recovered_here = int(entry.get("amount") or 0)
            prior_recoveries[key] = prior_recoveries.get(key, 0) + recovered_here
            if recovered_here:
                _note_month(key, entry_month)
    except Exception as exc:
        unreconciled_sources.append("payment_verification_ledger")
        _log.error(
            "carry-forward: recovery ledger unavailable, balances are unreconciled (%s)",
            exc.__class__.__name__,
        )

    unreconciled_sources = sorted(set(unreconciled_sources))

    # Merge into result
    all_keys = (
        set(prior_commission.keys())
        | set(prior_salary.keys())
        | set(prior_paid.keys())
        | set(prior_recoveries.keys())
    )
    result: dict[str, dict] = {}
    for key in all_keys:
        comm = prior_commission.get(key, 0)
        sal = prior_salary.get(key, 0)
        paid = prior_paid.get(key, 0)
        recovery = prior_recoveries.get(key, 0)
        # For April & May 2026, prior months are considered settled
        # so don't carry anything forward from those months
        result[key] = {
            "prior_commission": comm,
            "prior_salary": sal,
            "prior_owed": comm + sal,
            "prior_paid": paid,
            "prior_recoveries": recovery,
            "prior_balance": (comm + sal) - paid - recovery,
            "prior_months": sorted(prior_months.get(key) or ()),
            # Part of prior_commission, not on top of it.
            "prior_complimentary": prior_complimentary.get(key, 0),
            "prior_complimentary_count": prior_complimentary_count.get(key, 0),
            # True when a source this figure depends on could not be read, so
            # the balance is arithmetically complete but factually incomplete.
            "unreconciled": bool(unreconciled_sources),
            "unreconciled_sources": list(unreconciled_sources),
        }
    return result


@reads_one_snapshot
def stats(
    month: str | None = None,
    reference: str | None = None,
    *,
    service_type: str | None = None,
    _all_rows: list[dict] | None = None,
    _skip_pending_works: bool = False,
) -> dict:
    """Quick KPIs for the dashboard header.

    `month` is either:
      - None / "" / "all" → compute over ALL candidates (no filter)
      - 'YYYY-MM' (e.g. '2025-03') → only count candidates whose `date`
        falls in that calendar month.

    `reference` when set limits every aggregate to one handler/referrer —
    used so referrers never see other people's revenue.

    `service_type` filters by service channel: 'profile_service' or 'round_wise'.
    """
    scope_key: str | None = None
    if reference and str(reference).strip().lower() not in ("", "all"):
        scope_key = _reference_key(str(reference).strip())

    store_data = _load()
    if _all_rows is not None:
        unscoped_all_rows = list(_all_rows)
    else:
        unscoped_all_rows = [
            _with_computed(r) for r in (store_data.get("candidates") or [])
        ]
    unscoped_all_rows = test_record_exclusions.without_test_records(unscoped_all_rows)
    all_rows = list(unscoped_all_rows)
    if scope_key:
        all_rows = [
            r for r in all_rows
            if _reference_key(r.get("reference") or "") == scope_key
        ]
    # Apply service_type filter before computing stats
    if service_type and service_type != "all":
        all_rows = [r for r in all_rows if _normalise_service_type(r.get("service_type"), r) == service_type]

    if month and month != "all":
        # Use list_candidates (the exact same function the breakdown modal calls)
        # to ensure the stat card revenue matches the breakdown total exactly.
        rows = list_candidates(month=month, reference=reference, service_type=service_type,
                               include_test_records=False)
    else:
        rows = _stats_rows_deduped(all_rows)

    # Referrer lifecycle: exclude a departed referrer's candidates from the
    # CURRENT/active earnings view and from any month at or after their
    # inactive-effective month, while leaving earlier months untouched. A
    # specific `month` is judged against that month; the unscoped/"all" view is
    # judged against the current month (passed as None). A per-referrer scoped
    # view (`reference` set) is left alone so a departed referrer can still open
    # their own historical earnings.
    if not scope_key:
        if month and month != "all":
            rows = _drop_inactive_referrer_rows(rows, month)
        else:
            # All-time is history, not a current view: a former member's
            # months before they left stay in it, and only rows dated in or
            # after their leaving month drop out. Judging every row against
            # the current month removed their commission but kept their
            # payouts, which turned settled history into a false recovery.
            rows = _drop_rows_after_leaving(rows)

    # The closure admin's complimentary amount is earned on every completed
    # profile, including profiles referred by someone else. Keep those rows
    # out of scoped candidate/revenue data and import only the ₹5k allocation.
    admin_extra_rows: list[dict] = []
    if scope_key == _reference_key(profile_closure_admin_reference()):
        if month and month != "all":
            admin_source_rows = list_candidates(
                month=month,
                reference=None,
                service_type=service_type,
                include_test_records=False,
            )
        else:
            admin_source_rows = _stats_rows_deduped(unscoped_all_rows)
            if service_type and service_type != "all":
                admin_source_rows = [
                    row for row in admin_source_rows
                    if _normalise_service_type(row.get("service_type"), row) == service_type
                ]
        admin_extra_rows = [
            row for row in admin_source_rows
            if _reference_key(row.get("reference") or "") != scope_key
        ]

    total = len(rows)
    by_stage = {s: 0 for s in VALID_STAGES}
    # Of by_stage["completed"], the profile-wise ones the page calls Selected.
    selected_count = 0
    revenue = 0
    revenue_by_tech: dict[str, int] = {}
    company_by_tech: dict[str, int] = {}
    company_revenue = 0
    company_revenue_completed = 0
    referral_commission = 0
    completed_revenue = 0
    expected_total = 0
    pending_total = 0
    pending_count = 0
    pending_no_remark = 0  # rows that still owe money AND have no follow-up note yet
    consultancy_count   = 0
    consultancy_revenue = 0
    direct_count        = 0
    direct_revenue      = 0

    perf: dict[str, dict] = {}
    _service_type_param = service_type  # preserve original param before loop overwrites it
    for r in rows:
        st = r.get("stage") or "in_progress"
        by_stage[st] = by_stage.get(st, 0) + 1
        selected = candidate_is_selected(r)
        selected_count += int(selected)
        amt = int(r.get("payment") or 0)
        is_consultancy = bool(r.get("consultancy"))
        service_type = _normalise_service_type(r.get("service_type"), r)
        interview_scope = _normalise_interview_scope(r.get("interview_scope"), r)
        expected = effective_expected_payment(r)
        balance = max(0, expected - amt)
        # Base commission stays at 50% of eligible cash. Closed profile-service
        # rows add ₹5k to the referrer and ₹5k to the closure admin.
        base_commission = referrer_commission_amount(r)
        referrer_bonus = referrer_complimentary_amount(r)
        admin_bonus = admin_complimentary_amount(r)
        handler_share = base_commission + referrer_bonus + admin_bonus
        company_share = amt - handler_share
        revenue += amt
        referral_commission += handler_share
        company_revenue += company_share
        expected_total += expected
        if is_consultancy:
            consultancy_count   += 1
            consultancy_revenue += amt
        else:
            direct_count   += 1
            direct_revenue += amt
        tech = (r.get("technology") or "Unspecified").strip() or "Unspecified"
        revenue_by_tech[tech] = revenue_by_tech.get(tech, 0) + amt
        company_by_tech[tech] = company_by_tech.get(tech, 0) + company_share
        if st == "completed":
            completed_revenue += amt
            company_revenue_completed += company_share

        ref_raw = (r.get("reference") or "Unknown").strip() or "Unknown"
        ref_key = _reference_key(ref_raw)
        bucket = perf.get(ref_key)
        if bucket is None:
            bucket = {
                "ref_key": ref_key,
                "name": _canonical_reference_name(ref_raw) if ref_raw != "Unknown" else "Unknown",
                "count": 0, "completed": 0, "in_progress": 0,
                "fail": 0, "dropped": 0, "revenue_total": 0, "revenue_completed": 0,
                "pending_total": 0, "pending_count": 0,
                "auto_earnings_total": 0, "auto_earnings_completed": 0,
                "base_commission_total": 0,
                "referrer_complimentary_total": 0,
                "admin_complimentary_total": 0,
                "referrer_complimentary_count": 0,
                "admin_complimentary_count": 0,
                "company_revenue_total": 0, "company_revenue_completed": 0,
                "consultancy_count": 0,
            }
            perf[ref_key] = bucket
        else:
            bucket["name"] = _prefer_reference_display(bucket["name"], ref_raw)
        bucket["count"] += 1
        if st in bucket:
            bucket[st] += 1
        bucket["selected"] = bucket.get("selected", 0) + int(selected)
        bucket["revenue_total"] += amt
        bucket["company_revenue_total"] += company_share
        referrer_earnings = base_commission + referrer_bonus
        bucket["auto_earnings_total"] += referrer_earnings
        bucket["base_commission_total"] += base_commission
        bucket["referrer_complimentary_total"] += referrer_bonus
        if referrer_bonus:
            bucket["referrer_complimentary_count"] += 1
        if is_consultancy:
            bucket["consultancy_count"] += 1
        if st == "completed":
            bucket["revenue_completed"] += amt
            bucket["company_revenue_completed"] += company_share
            bucket["auto_earnings_completed"] += referrer_earnings

        if admin_bonus and (not scope_key or scope_key == _reference_key(profile_closure_admin_reference())):
            admin_key = _reference_key(profile_closure_admin_reference())
            admin_bucket = perf.get(admin_key)
            if admin_bucket is None:
                admin_bucket = {
                    "ref_key": admin_key,
                    "name": profile_closure_admin_reference(),
                    "count": 0, "completed": 0, "in_progress": 0,
                    "fail": 0, "dropped": 0,
                    "revenue_total": 0, "revenue_completed": 0,
                    "pending_total": 0, "pending_count": 0,
                    "auto_earnings_total": 0, "auto_earnings_completed": 0,
                    "base_commission_total": 0,
                    "referrer_complimentary_total": 0,
                    "admin_complimentary_total": 0,
                    "referrer_complimentary_count": 0,
                    "admin_complimentary_count": 0,
                    "company_revenue_total": 0, "company_revenue_completed": 0,
                    "consultancy_count": 0,
                }
                perf[admin_key] = admin_bucket
            admin_bucket["auto_earnings_total"] += admin_bonus
            admin_bucket["admin_complimentary_total"] += admin_bonus
            admin_bucket["admin_complimentary_count"] += 1
            admin_bucket["auto_earnings_completed"] += admin_bonus

    # A closure-admin-scoped request intentionally excludes other handlers' candidate
    # rows. Import only the closure admin's allocation from those rows so private
    # candidate/revenue details remain out of the scoped response.
    if admin_extra_rows:
        admin_key = _reference_key(profile_closure_admin_reference())
        admin_bucket = perf.get(admin_key)
        if admin_bucket is None:
            admin_bucket = {
                "ref_key": admin_key,
                "name": profile_closure_admin_reference(),
                "count": 0, "completed": 0, "in_progress": 0,
                "fail": 0, "dropped": 0,
                "revenue_total": 0, "revenue_completed": 0,
                "pending_total": 0, "pending_count": 0,
                "auto_earnings_total": 0, "auto_earnings_completed": 0,
                "base_commission_total": 0,
                "referrer_complimentary_total": 0,
                "admin_complimentary_total": 0,
                "referrer_complimentary_count": 0,
                "admin_complimentary_count": 0,
                "company_revenue_total": 0, "company_revenue_completed": 0,
                "consultancy_count": 0,
            }
            perf[admin_key] = admin_bucket
        for row in admin_extra_rows:
            admin_bonus = admin_complimentary_amount(row)
            if not admin_bonus:
                continue
            admin_bucket["auto_earnings_total"] += admin_bonus
            admin_bucket["auto_earnings_completed"] += admin_bonus
            admin_bucket["admin_complimentary_total"] += admin_bonus
            admin_bucket["admin_complimentary_count"] += 1

    pending_total, pending_count, pending_no_remark, pending_by_ref = (
        _pending_collections_from_rows(rows)
    )
    for ref_key, pb in pending_by_ref.items():
        bucket = perf.get(ref_key)
        if bucket is not None:
            bucket["pending_total"] = pb["pending_total"]
            bucket["pending_count"] = pb["pending_count"]

    # Join in the handler_expenses ledger — which now represents money the
    # operator has ALREADY PAID OUT (commission disbursements, travel,
    # food, etc.). The handler's earnings are auto-computed above from the
    # 50% rule, so the ledger is no longer split into "earning vs
    # deduction" — every row is a payout against what they're owed.
    try:
        from features import handler_expenses as _he
        expense_summary = _he.summary_by_handler(
            month=month if month and month != "all" else None,
        )
    except Exception:
        expense_summary = {}
    if scope_key:
        expense_summary = {
            k: v for k, v in expense_summary.items()
            if k == scope_key or _reference_matches_scope(v.get("name") or k, scope_key)
        }

    try:
        from features.payment_verification_engine import recovery_summary_by_referrer
        recovery_summary = recovery_summary_by_referrer(
            month=month if month and month != "all" else None,
        )
        # That helper keys on referrer.lower(); the carry-forward keys through
        # _reference_key(), which resolves registry aliases. The mismatch made a
        # recovery recorded under an alias invisible in the month it happened
        # while still reducing the next month's opening balance, so the two
        # months disagreed by the recovery amount. Re-key here so a recovery is
        # counted once, in its own month, against the canonical handler.
        merged: dict[str, dict] = {}
        for raw_key, bucket in recovery_summary.items():
            key = _reference_key(bucket.get("name") or raw_key)
            target = merged.get(key)
            if target is None:
                merged[key] = dict(bucket)
                continue
            for field in (
                "total",
                "count",
                "commission_already_received",
                "recoverable_company_share",
            ):
                target[field] = int(target.get(field) or 0) + int(bucket.get(field) or 0)
        recovery_summary = merged
    except Exception:
        recovery_summary = {}
    if scope_key:
        recovery_summary = {
            k: v for k, v in recovery_summary.items()
            if k == scope_key or _reference_matches_scope(v.get("name") or k, scope_key)
        }

    # Join in the per-handler salary store. A handler can be on a hybrid
    # pay model: a fixed monthly salary (this) PLUS 50% commission on
    # their candidates' payments (computed above). Handlers with a
    # salary but no candidates this period still need to appear in
    # top_performers — we add a bucket for them below.
    try:
        from features import handler_salaries as _hs
        salary_summary = _hs.salary_owed_by_handler(
            month=month if month and month != "all" else None,
        )
    except Exception:
        salary_summary = {}
    if scope_key:
        salary_summary = {
            k: v for k, v in salary_summary.items()
            if k == scope_key or _reference_matches_scope(v.get("name") or k, scope_key)
        }

    # Make sure every salaried handler has a perf bucket, even those who
    # didn't refer anyone this period (otherwise their salary obligation
    # would silently disappear from the Top Performers panel).
    for key, sbucket in salary_summary.items():
        ref = sbucket.get("name") or key
        if _payout_excluded_handler(ref):
            continue
        if not _reference_matches_scope(ref, scope_key):
            continue
        ref_key = _reference_key(ref)
        if ref_key not in perf:
            perf[ref_key] = {
                "ref_key": ref_key,
                "name": _canonical_reference_name(ref) or ref,
                "count": 0, "completed": 0, "in_progress": 0,
                "fail": 0, "dropped": 0, "revenue_total": 0, "revenue_completed": 0,
                "pending_total": 0, "pending_count": 0,
                "auto_earnings_total": 0, "auto_earnings_completed": 0,
                "base_commission_total": 0,
                "referrer_complimentary_total": 0,
                "admin_complimentary_total": 0,
                "referrer_complimentary_count": 0,
                "admin_complimentary_count": 0,
                "company_revenue_total": 0, "company_revenue_completed": 0,
                "consultancy_count": 0,
            }
        else:
            perf[ref_key]["name"] = _prefer_reference_display(perf[ref_key]["name"], ref)

    total_handler_commission    = 0
    total_handler_base_commission = 0
    total_handler_referrer_complimentary = 0
    total_handler_admin_complimentary = 0
    total_handler_salary        = 0
    total_handler_paid_out      = 0
    total_handler_recoveries    = 0
    total_commission_already_received = 0
    total_company_share_recoverable = 0

    # Probed independently of the carry-forward so the warning still reaches
    # the client when there are no prior-month rows to attach it to.
    _unreconciled_sources = unavailable_accounting_sources()
    if _unreconciled_sources:
        _log.error(
            "earnings for %s are unreconciled — unreadable accounting stores: %s",
            month or "all", ", ".join(_unreconciled_sources),
        )

    # ── Carry-forward: compute cumulative balances from prior months ──
    carry_fwd: dict[str, dict] = {}
    if month and month != "all":
        carry_fwd = _carry_forward_balances(
            target_month=month,
            scope_key=scope_key,
            service_type_filter=_service_type_param if _service_type_param and _service_type_param != "all" else None,
        )
        # Make sure every handler with a non-zero carry-forward balance
        # has a perf bucket, even those with no candidates this month.
        for key, cf_data in carry_fwd.items():
            prior_bal = int(cf_data.get("prior_balance") or 0)
            if prior_bal == 0:
                continue
            if _payout_excluded_handler(key):
                continue
            ref_key = key  # already lowercased
            if ref_key not in perf:
                perf[ref_key] = {
                    "ref_key": ref_key,
                    "name": _canonical_reference_name(key) or key.title(),
                    "count": 0, "completed": 0, "in_progress": 0,
                    "fail": 0, "dropped": 0, "revenue_total": 0, "revenue_completed": 0,
                    "pending_total": 0, "pending_count": 0,
                    "auto_earnings_total": 0, "auto_earnings_completed": 0,
                    "base_commission_total": 0,
                    "referrer_complimentary_total": 0,
                    "admin_complimentary_total": 0,
                    "referrer_complimentary_count": 0,
                    "admin_complimentary_count": 0,
                    "company_revenue_total": 0, "company_revenue_completed": 0,
                    "consultancy_count": 0,
                }

    for p in perf.values():
        p["conversion_pct"] = (
            round((p["completed"] / p["count"]) * 100) if p["count"] else 0
        )
        key = (p.get("ref_key") or _reference_key(p.get("name"))).strip().lower()
        exp_bucket    = expense_summary.get(key, {})
        salary_bucket = salary_summary.get(key, {})
        recovery_bucket = recovery_summary.get(key, {})

        commission = int(p["auto_earnings_total"])
        base_commission = int(p.get("base_commission_total") or 0)
        referrer_complimentary = int(p.get("referrer_complimentary_total") or 0)
        admin_complimentary = int(p.get("admin_complimentary_total") or 0)
        complimentary = referrer_complimentary + admin_complimentary
        salary     = int(salary_bucket.get("owed") or 0)
        owed       = commission + salary
        paid_out   = int(exp_bucket.get("total") or 0)
        recoveries = int(recovery_bucket.get("total") or 0)
        commission_already_received = int(
            recovery_bucket.get("commission_already_received") or 0
        )
        company_share_recoverable = int(
            recovery_bucket.get("recoverable_company_share") or 0
        )

        # ── Carry-forward: only the NET BALANCE from prior months ──
        cf = carry_fwd.get(key, {})
        prior_balance = int(cf.get("prior_balance") or 0)

        # Salary-side fields — show THIS month's values only.
        p["commission_total"]  = commission
        p["complimentary_total"] = complimentary
        p["salary_total"]      = salary
        p["salary_monthly"]    = int(salary_bucket.get("monthly_salary") or 0)
        p["salary_active"]     = bool(salary_bucket.get("monthly_salary"))

        # Owed = commission + salary (THIS month only).
        p["auto_earnings_total"] = owed

        # Paid out = THIS month's payouts only.
        p["paid_out_total"]    = paid_out
        p["paid_out_count"]    = int(exp_bucket.get("count") or 0)
        p["recoveries_total"]  = recoveries
        p["recoveries_count"]  = int(recovery_bucket.get("count") or 0)
        p["commission_already_received_directly"] = commission_already_received
        p["recoverable_company_share"] = company_share_recoverable
        p["approved_expenses_total"] = paid_out
        p["month_end_commission_payout"] = commission - recoveries - paid_out

        # Month-end payout = commission/salary - recoveries - approved expenses.
        p["net_payable"]       = (owed - recoveries - paid_out) + prior_balance
        p["cash_payout"]       = max(0, p["net_payable"])
        p["carry_forward_receivable"] = max(0, -p["net_payable"])
        p["commission_pct"]    = HANDLER_COMMISSION_PCT

        # Carry-forward detail fields so the UI can state WHY an opening
        # balance exists instead of showing a bare figure.
        p["prior_balance"]     = prior_balance
        p["prior_commission"]  = int(cf.get("prior_commission") or 0)
        p["prior_salary"]      = int(cf.get("prior_salary") or 0)
        p["prior_owed"]        = int(cf.get("prior_owed") or 0)
        p["prior_paid"]        = int(cf.get("prior_paid") or 0)
        p["prior_recoveries"]  = int(cf.get("prior_recoveries") or 0)
        p["prior_months"]      = list(cf.get("prior_months") or [])
        p["prior_complimentary"] = int(cf.get("prior_complimentary") or 0)
        p["prior_complimentary_count"] = int(cf.get("prior_complimentary_count") or 0)
        p["unreconciled"] = bool(_unreconciled_sources)
        p["unreconciled_sources"] = list(_unreconciled_sources)

        # ── April & May 2026: treat as fully settled for all handlers ──
        if month in ("2026-04", "2026-05"):
            p["net_payable"] = 0
            p["prior_balance"] = 0
            p["cash_payout"] = 0
            p["carry_forward_receivable"] = 0
            # No balance is carried, so there is nothing to explain either.
            p["prior_commission"] = 0
            p["prior_salary"] = 0
            p["prior_owed"] = 0
            p["prior_paid"] = 0
            p["prior_recoveries"] = 0
            p["prior_months"] = []
            p["prior_complimentary"] = 0
            p["prior_complimentary_count"] = 0

        # Backwards-compat aliases so older client bundles keep rendering
        # something sensible until the next refresh:
        p["earnings_total"]    = owed
        p["deductions_total"]  = paid_out + recoveries
        p["net_earning"]       = (owed - recoveries - paid_out) + prior_balance
        p["expenses_total"]    = paid_out
        p["expenses_count"]    = int(exp_bucket.get("count") or 0)
        p["net_completed"]     = int(p.get("revenue_completed") or 0) - paid_out

        if _payout_excluded_handler(key) or _payout_excluded_handler(p.get("name") or ""):
            p["payout_excluded"] = True
            p["commission_total"] = 0
            p["base_commission_total"] = 0
            p["referrer_complimentary_total"] = 0
            p["admin_complimentary_total"] = 0
            p["complimentary_total"] = 0
            p["referrer_complimentary_count"] = 0
            p["admin_complimentary_count"] = 0
            p["salary_total"] = 0
            p["salary_monthly"] = 0
            p["salary_active"] = False
            p["auto_earnings_total"] = 0
            p["paid_out_total"] = 0
            p["paid_out_count"] = 0
            p["recoveries_total"] = 0
            p["recoveries_count"] = 0
            p["commission_already_received_directly"] = 0
            p["recoverable_company_share"] = 0
            p["approved_expenses_total"] = 0
            p["month_end_commission_payout"] = 0
            p["net_payable"] = 0
            p["cash_payout"] = 0
            p["carry_forward_receivable"] = 0
            p["prior_balance"] = 0
            p["prior_commission"] = 0
            p["prior_salary"] = 0
            p["prior_owed"] = 0
            p["prior_paid"] = 0
            p["prior_recoveries"] = 0
            p["prior_months"] = []
            p["prior_complimentary"] = 0
            p["prior_complimentary_count"] = 0
            p["earnings_total"] = 0
            p["deductions_total"] = 0
            p["net_earning"] = 0
            p["expenses_total"] = 0
            p["expenses_count"] = 0
            continue

        total_handler_commission += commission
        total_handler_base_commission += base_commission
        total_handler_referrer_complimentary += referrer_complimentary
        total_handler_admin_complimentary += admin_complimentary
        total_handler_salary     += salary
        total_handler_paid_out   += paid_out
        total_handler_recoveries += recoveries
        total_commission_already_received += commission_already_received
        total_company_share_recoverable += company_share_recoverable

    total_handler_auto_earnings = total_handler_commission + total_handler_salary
    # Sum of all handlers' prior balances for the global net payout
    total_prior_balance = sum(int(p.get("prior_balance") or 0) for p in perf.values() if not p.get("payout_excluded"))

    # ── All-time: the balance is the running ledger's, not a lifetime sum ──
    # Lifetime earned minus lifetime paid also counts April and May 2026,
    # which the ledger treats as settled outside it (no payouts were recorded
    # for them). So the all-time balance is the ledger's closing balance at the
    # end of the current month -- the same figure the current month shows --
    # and the gap is reported, not hidden, as settled before the ledger.
    total_settled_before_ledger = 0
    if not month or month == "all":
        try:
            from features import referrer_registry as _rr
            _closing_month = _month_add(_rr._current_month(), 1)
        except Exception:
            _closing_month = _month_add(datetime.now(timezone.utc).strftime("%Y-%m"), 1)
        ledger = _carry_forward_balances(
            target_month=_closing_month,
            scope_key=scope_key,
            service_type_filter=_service_type_param if _service_type_param and _service_type_param != "all" else None,
        )
        for key, cf_data in ledger.items():
            if int(cf_data.get("prior_balance") or 0) and key not in perf and not _payout_excluded_handler(key):
                # A balance is never dropped for want of a row in this view.
                perf[key] = {
                    "ref_key": key,
                    "name": _canonical_reference_name(key) or key.title(),
                    "count": 0, "completed": 0, "in_progress": 0,
                    "fail": 0, "dropped": 0, "revenue_total": 0, "revenue_completed": 0,
                    "pending_total": 0, "pending_count": 0,
                    "auto_earnings_total": 0, "auto_earnings_completed": 0,
                    "commission_total": 0, "base_commission_total": 0,
                    "referrer_complimentary_total": 0, "admin_complimentary_total": 0,
                    "referrer_complimentary_count": 0, "admin_complimentary_count": 0,
                    "complimentary_total": 0, "salary_total": 0, "salary_monthly": 0,
                    "salary_active": False, "paid_out_total": 0, "paid_out_count": 0,
                    "recoveries_total": 0, "recoveries_count": 0, "prior_balance": 0,
                    "company_revenue_total": 0, "company_revenue_completed": 0,
                    "consultancy_count": 0, "conversion_pct": 0,
                }
        for p in perf.values():
            if p.get("payout_excluded"):
                continue
            key = (p.get("ref_key") or _reference_key(p.get("name"))).strip().lower()
            lifetime_net = (
                int(p.get("auto_earnings_total") or 0)
                - int(p.get("recoveries_total") or 0)
                - int(p.get("paid_out_total") or 0)
            )
            closing = int((ledger.get(key) or {}).get("prior_balance") or 0)
            settled = lifetime_net - closing
            p["settled_before_ledger"] = settled
            p["net_payable"] = closing
            p["net_earning"] = closing
            p["cash_payout"] = max(0, closing)
            p["carry_forward_receivable"] = max(0, -closing)
            total_settled_before_ledger += settled

    # ── April & May 2026: force global handler payout to settled ──
    if month in ("2026-04", "2026-05"):
        total_handler_auto_earnings = total_handler_paid_out

    top_tech = sorted(company_by_tech.items(), key=lambda kv: kv[1], reverse=True)[:5]
    top_performers = sorted(
        perf.values(),
        key=lambda b: (b["revenue_completed"], b["revenue_total"], b["count"]),
        reverse=True,
    )
    if scope_key:
        top_performers = [
            p for p in top_performers
            if (p.get("ref_key") or _reference_key(p.get("name") or "")) == scope_key
        ]

    # Label, never filter: whether each person is on the team now. A member
    # who has left still has history and may still be owed money, so their
    # row stays exactly as computed; the page only says they are former.
    # Judged against today, whatever month is being viewed.
    _team_index, _team_month = _lifecycle_index()
    for p in top_performers:
        fields = _team_index.get(" ".join(str(p.get("name") or "").strip().lower().split())) or {}
        former = not _reference_active_now(
            p.get("name") or "", None, index=_team_index, current_month=_team_month,
        )
        p["team_status"] = "former" if former else "active"
        p["team_inactive_from"] = (fields.get("inactive_effective_month") or None) if former else None

    result = {
        "total": total,
        "by_stage": by_stage,
        "selected_count": selected_count,
        "revenue_total": revenue,
        "revenue_completed": completed_revenue,
        # Company revenue = client cash in minus commission and complimentary amounts.
        "client_collections_total": revenue,
        "referral_commission_total": referral_commission,
        "company_revenue_total": company_revenue,
        "company_revenue_completed": company_revenue_completed,
        "expected_total": expected_total,
        "pending_total": pending_total,
        "pending_count": pending_count,
        "pending_no_remark": pending_no_remark,
        "default_expected_payment":           DEFAULT_EXPECTED_PAYMENT,
        "consultancy_expected_payment":       CONSULTANCY_EXPECTED_PAYMENT,
        # Channel split — direct (₹20k baseline) vs consultancy (₹15k baseline)
        "consultancy_count":   consultancy_count,
        "consultancy_revenue": consultancy_revenue,
        "direct_count":        direct_count,
        "direct_revenue":      direct_revenue,
        # Handler-payout view (new model):
        #   owed  = 50% commissions + completed-profile complimentary amounts
        #   paid  = sum of every handler_expenses ledger row
        #   net   = owed − paid (positive = operator still owes the handler)
        "commission_pct":               HANDLER_COMMISSION_PCT,
        "handler_auto_earnings_total":  total_handler_auto_earnings,
        "handler_commission_total":     total_handler_commission,
        "handler_base_commission_total": total_handler_base_commission,
        "handler_referrer_complimentary_total": total_handler_referrer_complimentary,
        "handler_admin_complimentary_total": total_handler_admin_complimentary,
        "handler_complimentary_total": (
            total_handler_referrer_complimentary + total_handler_admin_complimentary
        ),
        "handler_salary_total":         total_handler_salary,
        "handler_paid_out_total":       total_handler_paid_out,
        "handler_recoveries_total":      total_handler_recoveries,
        "commission_already_received_directly_total": total_commission_already_received,
        "recoverable_company_share_total": total_company_share_recoverable,
        "handler_approved_expenses_total": total_handler_paid_out,
        "month_end_commission_payout":   total_handler_commission - total_handler_recoveries - total_handler_paid_out,
        "net_handler_payout":           (total_handler_auto_earnings - total_handler_recoveries - total_handler_paid_out) + total_prior_balance - total_settled_before_ledger,
        "handler_cash_payout": max(
            0,
            (total_handler_auto_earnings - total_handler_recoveries - total_handler_paid_out)
            + total_prior_balance - total_settled_before_ledger,
        ),
        "handler_carry_forward_receivable": max(
            0,
            -(
                (total_handler_auto_earnings - total_handler_recoveries - total_handler_paid_out)
                + total_prior_balance - total_settled_before_ledger
            ),
        ),
        # All-time only: earned minus paid for months the ledger counts as
        # settled outside it (April and May 2026). Zero for a month view.
        "handler_settled_before_ledger_total": total_settled_before_ledger,
        # When a required accounting store cannot be read, every payable figure
        # above is arithmetically sound and factually incomplete. Say so, so no
        # caller presents it as a settled amount owed.
        "earnings_unreconciled": bool(_unreconciled_sources),
        "earnings_unreconciled_sources": _unreconciled_sources,
        # Backwards-compat fields (older client builds expect these names).
        "handler_earnings_total":   total_handler_auto_earnings,
        "handler_deductions_total": total_handler_paid_out + total_handler_recoveries,
        "handler_expenses_total":   total_handler_paid_out,
        "net_completed":            completed_revenue - total_handler_paid_out,
        "month": month or "all",
        # Distinct months across ALL rows (so the picker doesn't change as
        # the user navigates between months).
        "available_months": available_months(all_rows),
        "top_technologies": [{"name": k, "revenue": v} for k, v in top_tech],
        "top_technologies_gross": [
            {"name": k, "revenue": v}
            for k, v in sorted(revenue_by_tech.items(), key=lambda kv: kv[1], reverse=True)[:5]
        ],
        # Kept for backwards-compat with anything still consuming the old
        # by-count list; new UI uses `top_performers`.
        "top_references": [
            {"name": p["name"], "count": p["count"]}
            for p in sorted(perf.values(), key=lambda b: b["count"], reverse=True)[:5]
        ],
        "top_performers": top_performers,
        # Build selector counts from the same final, merged records returned
        # by /candidates.  Raw stats rows can retain an old referrer on a
        # duplicate profile, which makes a badge disagree with the table.
        "handler_references": _handler_reference_options(
            list_candidates(month="all", include_test_records=False),
            month=None,
            scope_key=scope_key,
        ),
        "updated_at": store_data.get("updated_at"),
    }
    if _skip_pending_works:
        return result
    _pw = pending_works(reference=reference)
    return _attach_pending_work_stats(result, _pw)


@reads_one_snapshot
def bootstrap_data(
    *,
    stage: str | None = None,
    task: str | None = None,
    search: str | None = None,
    month: str | None = None,
    pending_only: bool = False,
    reference: str | None = None,
    include_global_stats: bool = False,
    designation: str | list[str] | None = None,
    classification_status: str | list[str] | None = None,
) -> dict:
    """Single-pass list + stats for the Candidates page (one DB read, one enrich pass)."""
    scope_key: str | None = None
    if reference and str(reference).strip().lower() not in ("", "all"):
        scope_key = _reference_key(str(reference).strip())

    store_data = _load()
    all_rows = test_record_exclusions.without_test_records(
        _with_computed(r) for r in (store_data.get("candidates") or [])
    )
    scoped_rows = all_rows
    if scope_key:
        scoped_rows = [
            r for r in all_rows
            if _reference_key(r.get("reference") or "") == scope_key
        ]

    list_rows = _apply_list_filters(
        scoped_rows,
        stage=stage,
        task=task,
        search=search,
        month=month,
        pending_only=pending_only,
        reference=reference,
        designation=designation,
        classification_status=classification_status,
    )
    # Designation counts for the overview: every record in this month and
    # scope, whatever the stage or designation filter, so a chip keeps showing
    # what choosing it would give. Records and unique people (by phone).
    from features import candidate_classification

    designation_rows = _apply_list_filters(scoped_rows, month=month, reference=reference)
    stats_payload = stats(
        month=month,
        reference=reference,
        _all_rows=scoped_rows,
        _skip_pending_works=True,
    )
    # Consolidate legacy profile clones before applying the active-stage filter.
    # Otherwise an old in-progress clone keeps a newly dropped candidate in the
    # Pending works banner.
    pw = _pending_works_core(
        _in_progress_rows(_collapse_profile_candidates(scoped_rows), None),
    )
    stats_payload = _attach_pending_work_stats(stats_payload, pw)

    payload: dict = {
        "candidates": [_slim_list_row(r) for r in list_rows],
        "count": len(list_rows),
        "stats": stats_payload,
        "designation_summary": candidate_classification.summary(designation_rows),
    }
    if include_global_stats:
        global_stats = stats(
            month=month,
            reference=None,
            _all_rows=all_rows,
            _skip_pending_works=True,
        )
        pw_global = _pending_works_core(
            _in_progress_rows(_collapse_profile_candidates(all_rows), None),
        )
        payload["global_stats"] = _attach_pending_work_stats(global_stats, pw_global)
    return payload


# ── Payment-proof helpers ───────────────────────────────────────────────────

def _proof_dir(cid: str) -> str:
    return os.path.join(PROOFS_DIR, cid)


def _attachment_dir(cid: str, attachment_type: AttachmentType) -> str:
    return os.path.join(PROOFS_DIR, cid, attachment_type.value)


def _proof_file_present(row_id: str, proof: dict) -> bool:
    """Is the image behind this proof record still stored?

    A record says an upload happened; it does not say the file survived. The
    files written before the 25 Aug 2026 server move were never carried over,
    so their records remain with nothing behind them. A slot row's copy of a
    proof points at the row that owns the file, so both are looked in, and so is
    the flat layout older uploads used. A durable evidence-store key counts.
    """
    if not isinstance(proof, dict):
        return False
    if proof.get("storage_key"):
        return True
    name = str(proof.get("filename") or "")
    if not name:
        return False
    owners = {str(row_id or ""), str(proof.get("candidate_id") or "")} - {""}
    for owner in owners:
        folders = [_proof_dir(owner)] + [
            _attachment_dir(owner, kind)
            for kind in (AttachmentType.PAYMENT_PROOF, AttachmentType.SLOT_SCREENSHOT_PROOF)
        ]
        if any(os.path.isfile(os.path.join(folder, name)) for folder in folders):
            return True
    return False


def _ext_from_mime(mime: str, fallback_name: str = "") -> str:
    mime = (mime or "").lower().split(";")[0].strip()
    if mime in _ALLOWED_MIME:
        return _ALLOWED_MIME[mime]
    # Last-resort guess from the filename extension.
    if fallback_name and "." in fallback_name:
        ext = fallback_name.rsplit(".", 1)[-1].lower()
        if ext in {"jpg", "jpeg", "png", "webp", "gif", "heic", "heif"}:
            return "jpeg" if ext == "jpeg" else ext
    return ""


def _store_typed_attachment(
              cid: str, *, attachment_type: AttachmentType | str,
              data: bytes, original_name: str, mime_type: str,
              note: str = "", metadata: dict | None = None) -> dict | None:
    """Persist one explicitly typed candidate attachment."""
    kind = parse_attachment_type(attachment_type)
    if not data:
        raise ValueError("Empty upload")
    if len(data) > MAX_PROOF_BYTES:
        raise ValueError(f"File too large (max {MAX_PROOF_BYTES // (1024*1024)} MB)")
    ext = _ext_from_mime(mime_type, original_name)
    if not ext:
        raise ValueError("Only image files (jpg / png / webp / gif / heic) are allowed")

    # Refuse an unknown candidate before writing a file that nothing would own.
    # The row is read again at write time, so this is only an early exit.
    if not any(
        r.get("id") == cid for r in (_load().get("candidates") or [])
    ):
        return None

    pid = uuid.uuid4().hex[:12]
    filename = f"{pid}.{ext}"
    folder = _attachment_dir(cid, kind)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    # Write atomically so we never serve a half-flushed screenshot.
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)

    entry = {
        "id":            pid,
        "filename":      filename,
        "original_name": (original_name or filename)[:160],
        "mime_type":     mime_type or f"image/{ext}",
        "size":          len(data),
        "note":          _clean_str(note)[:200],
        "uploaded_at":   _now_iso(),
        "attachment_type": kind.value,
        "url":           f"/candidates/{cid}/attachments/{kind.value}/{pid}",
        # The file's own fingerprint: an invite screenshot uploaded twice is
        # recognised as one invitation (12 Oct). Metadata may still override it.
        "sha256":        hashlib.sha256(data).hexdigest(),
    }
    if metadata:
        for key in (
            "sha256", "utr_number", "transaction_id", "payment_status",
            "fraud_decision", "fraud_reasons", "fraud_warnings", "fraud_checked_at",
            "company_payment_verified", "receiver_name", "receiver_upi_id",
            "receiver_phone", "verified_amount", "receiver_account",
            "vision_amount", "ocr_amount", "amount_mismatch_reason",
            "receiver_type", "ledger_entry_id", "ledger_action",
            "ledger_status", "source_module", "booking_eligible",
            "verification_state", "payment_id", "evidence_id",
            "reason_codes", "deterministic_reasons",
            "entitlement_id", "payment_scope",
            "booking_id", "source_endpoint", "upload_context",
            "pending_proof_id",
        ):
            if key in metadata:
                entry[key] = metadata[key]
    field = ATTACHMENT_FIELDS[kind]

    def _attach(row: dict) -> dict:
        if kind == AttachmentType.PROFILE_PHOTO:
            value = entry
        else:
            value = list(row.get(field) or []) + [entry]
        return {field: value, "attachment_schema_version": 2}

    # Storing an attachment used to rewrite every row in the store from one
    # in-memory snapshot. On the booking path that snapshot could predate the
    # slot being booked, so saving the evidence cleared the very booking it was
    # evidence for. The write is now confined to this row and these keys.
    if _patch_row_fields(cid, _attach) is None:
        return None
    if kind == AttachmentType.PAYMENT_PROOF:
        # Mirror payment evidence into the managed store so both upload paths
        # share one durable, checksum-verified home for financial evidence.
        try:
            from features import payment_evidence_store
            payment_evidence_store.store(
                data,
                mime_type=mime_type,
                original_filename=original_name,
                candidate_id=cid,
                proof_id=str(entry.get("id") or ""),
                upload_source="candidate_payment_proof",
                transaction_reference=str(entry.get("utr_number") or ""),
            )
        except Exception:
            logging.getLogger(__name__).exception(
                "Could not mirror candidate payment evidence"
            )
        recalculate_received_total(
            cid,
            trigger="proof_added",
            proof_change="added",
            proof_id=str(entry.get("id") or ""),
            reason=f"Payment proof {entry.get('id')} uploaded.",
        )
    return entry


def correct_proof_amount(
    cid: str,
    pid: str,
    *,
    corrected_amount: int,
    reason: str,
    reviewer: str,
    extractor_version: str = "",
) -> dict | None:
    """Replace a proof's extracted amount, keeping the superseded one on record.

    The old reading is appended to the proof rather than overwritten, so the
    evidence trail shows what was believed, what it became, and why. Re-running
    with the same amount is a no-op, so a repeated repair cannot inflate a
    total or stack history entries.
    """
    corrected_amount = int(corrected_amount)
    if corrected_amount <= 0:
        raise ValueError("A corrected amount must be positive")
    cdata = _load()
    rows = cdata.get("candidates") or []
    idx = next((i for i, r in enumerate(rows) if r.get("id") == cid), None)
    if idx is None:
        return None
    # Uploads that predate typed attachments still sit in the legacy `proofs`
    # list. `partition_candidate_attachments` surfaces both, so a repair that
    # only searched `payment_proofs` would silently miss exactly the historical
    # records most likely to need correcting.
    field = "payment_proofs"
    proofs = list(rows[idx].get("payment_proofs") or [])
    position = next((i for i, p in enumerate(proofs) if str(p.get("id")) == pid), None)
    if position is None:
        legacy = list(rows[idx].get("proofs") or [])
        position = next(
            (i for i, p in enumerate(legacy) if str(p.get("id")) == pid), None
        )
        if position is None:
            return None
        field, proofs = "proofs", legacy
    proof = dict(proofs[position])
    previous = int(proof.get("verified_amount") or 0)
    if previous == corrected_amount:
        return dict(proof)
    history = list(proof.get("amount_corrections") or [])
    history.append({
        "corrected_at": _now_iso(),
        "previous_amount": previous,
        "new_amount": corrected_amount,
        "previous_verification_state": proof.get("verification_state"),
        "reviewer": reviewer,
        "reason": reason,
        "extractor_version": extractor_version,
    })
    proof["amount_corrections"] = history
    proof["verified_amount"] = corrected_amount
    proof["amount_source"] = "literal_text_correction"
    proofs[position] = proof
    rows[idx][field] = proofs
    rows[idx]["updated_at"] = _now_iso()
    cdata["candidates"] = rows
    _save(cdata)
    return dict(proof)


def clear_false_duplicate(
    cid: str, pid: str, *, reason: str, reviewer: str
) -> dict | None:
    """Release a proof wrongly flagged as a duplicate of another candidate's.

    A screenshot first uploaded against the wrong profile used to stay latched
    to that profile even after the attempt there was rejected and the profile
    deleted, leaving the candidate who actually paid stuck at zero. The engine
    no longer creates that state, but rows already carrying it need releasing.

    The claim is checked rather than taken on trust: the release happens only
    when no payment anywhere in the ledger actually credited this transaction to
    someone else. A real double-spend still refuses.
    """
    from features.payment_verification_engine import (
        _credited_payment,
        _load_ledger,
        _norm_text,
    )

    if not str(reason or "").strip() or not str(reviewer or "").strip():
        raise ValueError("Clearing a duplicate needs both a reviewer and a reason")

    cdata = _load()
    rows = cdata.get("candidates") or []
    idx, field, located = _locate_proof(rows, cid, pid)
    if idx is None or located is None:
        return None
    proofs, position = located
    proof = dict(proofs[position])
    if str(proof.get("verification_state") or "").upper() != "DUPLICATE_PAYMENT":
        return dict(proof)

    references = {
        _norm_text(proof.get(key)).replace(" ", "")
        for key in ("utr_number", "transaction_id", "reference_number")
        if _norm_text(proof.get(key)).replace(" ", "")
    }
    for payment in _load_ledger().get("payments") or []:
        if not _credited_payment(payment):
            continue
        if str(payment.get("source_entity_id") or "") == str(cid):
            continue
        held = {
            str(value or "")
            for value in (payment.get("transaction_references") or {}).values()
        }
        if references & held:
            raise ValueError(
                f"Proof {pid} really is a duplicate: payment "
                f"{payment.get('payment_id')} already credited this transaction "
                f"to {payment.get('source_entity_id')}"
            )

    history = list(proof.get("duplicate_releases") or [])
    history.append({
        "released_at": _now_iso(),
        "previous_verification_state": "DUPLICATE_PAYMENT",
        # What the fixed engine produces for this evidence: the receiver
        # question is still open, so it credits nothing until answered.
        "new_verification_state": "INCOMPLETE_PAYMENT_EVIDENCE",
        "checked_references": sorted(references),
        "reviewer": reviewer,
        "reason": reason,
    })
    proof["duplicate_releases"] = history
    proof["verification_state"] = "INCOMPLETE_PAYMENT_EVIDENCE"
    proof["ledger_status"] = "unposted"
    proofs[position] = proof
    rows[idx][field] = proofs
    rows[idx]["updated_at"] = _now_iso()
    cdata["candidates"] = rows
    _save(cdata)
    return dict(proof)


CONFIRMABLE_RECEIVER_TYPES = {
    "company": "VERIFIED_COMPANY_PAYMENT",
    "referrer": "VERIFIED_REFERRER_PAYMENT",
}

# Only a proof the engine declined for want of a stable receiver identifier may
# be confirmed this way. Anything rejected, failed, duplicated or unreadable was
# refused for a different reason, and a confirmation of *who* was paid says
# nothing about those.
RECEIVER_CONFIRMABLE_STATES = {
    "INCOMPLETE_PAYMENT_EVIDENCE",
    "UNKNOWN_RECEIVER",
    "PENDING_MANUAL_REVIEW",
}


def confirm_proof_receiver(
    cid: str,
    pid: str,
    *,
    receiver_type: str,
    receiver_name: str,
    reason: str,
    reviewer: str,
) -> dict | None:
    """Record an out-of-band confirmation of who received one payment.

    Payment apps redact the payee handle — PhonePe prints it as
    ``XXXXXX4573@ybl`` — so verification has no stable identifier to match and
    correctly refuses to credit on a name alone. Someone who owns the receiving
    account can settle that question; nothing else can.

    The confirmation is deliberately scoped to this one proof and is never
    written to the receiver registry, so it cannot make some future masked
    handle verify by itself. It does not touch the extracted amount either: it
    answers only who was paid, and the screenshot still says how much.
    """
    receiver_type = str(receiver_type or "").strip().lower()
    if receiver_type not in CONFIRMABLE_RECEIVER_TYPES:
        raise ValueError(
            f"receiver_type must be one of {sorted(CONFIRMABLE_RECEIVER_TYPES)}"
        )
    if not str(reason or "").strip() or not str(reviewer or "").strip():
        raise ValueError("A receiver confirmation needs both a reviewer and a reason")

    cdata = _load()
    rows = cdata.get("candidates") or []
    idx, field, located = _locate_proof(rows, cid, pid)
    if idx is None or located is None:
        return None
    proofs, position = located
    proof = dict(proofs[position])

    previous_state = str(proof.get("verification_state") or "").strip().upper()
    confirmed_state = CONFIRMABLE_RECEIVER_TYPES[receiver_type]
    if previous_state == confirmed_state:
        return dict(proof)
    if previous_state not in RECEIVER_CONFIRMABLE_STATES:
        raise ValueError(
            f"Proof {pid} is in {previous_state or 'no state'}, which was not a "
            "receiver question; re-adjudicate it before confirming a receiver"
        )
    if payment_receipts.file_availability(proof) in (
        payment_receipts.FILE_STATES_BLOCKING_VERIFICATION
    ):
        raise ValueError(
            f"Proof {pid} cannot be re-read, so its amount cannot be relied on"
        )

    history = list(proof.get("receiver_confirmations") or [])
    history.append({
        "confirmed_at": _now_iso(),
        "previous_verification_state": previous_state,
        "new_verification_state": confirmed_state,
        "receiver_type": receiver_type,
        "receiver_name": receiver_name,
        "reviewer": reviewer,
        "reason": reason,
        "is_original_system_capture": False,
    })
    proof["receiver_confirmations"] = history
    proof["verification_state"] = confirmed_state
    proof["receiver_type"] = receiver_type
    proof["receiver_confirmed_by"] = reviewer
    proof["receiver_match"] = "administrator_confirmation"
    proof["company_payment_verified"] = receiver_type == "company"
    # A confirmed receiver is a verified payment, and a verified payment is a
    # ledger credit. This used to stop at the row: two ₹10,000 receipts read
    # "verified" on the candidate while the ledger still held them unconfirmed
    # with no credit (12 Oct). Posted before the row is saved, so a ledger that
    # refuses leaves the proof exactly as it was.
    from features.payment_verification_engine import credit_confirmed_payment

    row = rows[idx]
    links = credit_confirmed_payment(
        proof,
        source_module="receiver_confirmation",
        candidate_id=cid,
        entity_name=_clean_str(row.get("name")),
        referrer_id=_clean_str(row.get("reference")),
        payment_scope=_clean_str(proof.get("payment_scope"))
        or ("ROUND" if row.get("service_type") == "round_wise" else "PROFILE"),
    )
    if links.get("duplicate_payment_id"):
        raise ValueError(
            f"Proof {pid}'s transaction is already credited as payment "
            f"{links['duplicate_payment_id']}; the receiver was not confirmed"
        )
    proof.update({key: value for key, value in links.items() if value})
    proofs[position] = proof
    rows[idx][field] = proofs
    rows[idx]["updated_at"] = _now_iso()
    cdata["candidates"] = rows
    _save(cdata)
    return dict(proof)


def _held_only_for_amount(proof: dict) -> bool:
    """True when a proof's single objection was that it did not cover the fee.

    Every other check the engine makes leaves its own reason code when it
    fails, so a proof whose only code is AMOUNT_INSUFFICIENT, paid to a
    registered company or referrer receiver, passed all of them.
    """
    if str(proof.get("verification_state") or "").strip().upper() != "PENDING_MANUAL_REVIEW":
        return False
    codes = [str(code or "").strip().upper() for code in proof.get("reason_codes") or []]
    if codes != ["AMOUNT_INSUFFICIENT"]:
        return False
    if str(proof.get("receiver_type") or "").strip().lower() not in CONFIRMABLE_RECEIVER_TYPES:
        return False
    if int(proof.get("verified_amount") or 0) <= 0:
        return False
    if str(proof.get("fraud_decision") or "").strip().lower() == "rejected":
        return False
    return payment_receipts.file_availability(proof) not in (
        payment_receipts.FILE_STATES_BLOCKING_VERIFICATION
    )


def verify_proofs_held_only_for_amount(reviewer: str = "system") -> list[dict]:
    """Verify the proofs held for review only because they were part payments.

    Until 29 Nov the Edit Candidate upload checked each screenshot against the
    whole outstanding fee, so a genuine instalment -- ₹8,000 of ₹20,000, paid
    to the company's own UPI -- was held as "does not cover the required
    ₹20,000" and counted for nothing. New uploads no longer do that; this
    applies the same rule to the proofs stored before the fix. Nothing is read
    again: the proof's own reading already passed every other check.

    The credit is posted first, through the one ledger writer, so a ledger that
    refuses or reports the transaction as credited elsewhere leaves the proof
    exactly as it was. Idempotent: a verified proof no longer qualifies.
    Returns one summary per proof verified.
    """
    from features.payment_verification_engine import credit_confirmed_payment

    held = [
        (_clean_str(row.get("id")), field, _clean_str(proof.get("id")))
        for row in (_load(force=True).get("candidates") or [])
        if isinstance(row, dict)
        for field in ("payment_proofs", "proofs")
        for proof in (row.get(field) or [])
        if isinstance(proof, dict) and proof.get("id") and _held_only_for_amount(proof)
    ]
    verified: list[dict] = []
    for cid, field, pid in held:
        row = next(
            (r for r in (_load(force=True).get("candidates") or [])
             if isinstance(r, dict) and _clean_str(r.get("id")) == cid),
            None,
        )
        original = next(
            (p for p in ((row or {}).get(field) or [])
             if isinstance(p, dict) and _clean_str(p.get("id")) == pid),
            None,
        )
        if row is None or original is None or not _held_only_for_amount(original):
            continue
        receiver_type = str(original.get("receiver_type")).strip().lower()
        state = CONFIRMABLE_RECEIVER_TYPES[receiver_type]
        proof = {
            **original,
            "verification_state": state,
            "reason_codes": [],
            "deterministic_reasons": [],
            "company_payment_verified": receiver_type == "company",
        }
        try:
            # Posted before the row changes, through the idempotent ledger
            # writer: an interrupted run re-posts onto the same entry.
            links = credit_confirmed_payment(
                proof,
                source_module="part_payment_release",
                candidate_id=cid,
                entity_name=_clean_str(row.get("name")),
                referrer_id=_clean_str(row.get("reference")),
                payment_scope=_clean_str(original.get("payment_scope"))
                or ("ROUND" if row.get("service_type") == "round_wise" else "PROFILE"),
            )
        except Exception:  # noqa: BLE001 - one proof must not stop the rest
            _log.exception("Could not credit part payment proof %s", pid)
            continue
        if not links or links.get("duplicate_payment_id") or not links.get("ledger_entry_id"):
            continue
        proof["part_payment_releases"] = [
            *(original.get("part_payment_releases") or []),
            {
                "released_at": _now_iso(),
                "previous_verification_state": "PENDING_MANUAL_REVIEW",
                "previous_reason_codes": ["AMOUNT_INSUFFICIENT"],
                "previous_reasons": list(original.get("deterministic_reasons") or []),
                "new_verification_state": state,
                "reviewer": reviewer,
                "reason": "A part payment is a complete payment; the fee is checked on the total.",
            },
        ]
        proof.update({key: value for key, value in links.items() if value})

        def _verify(current: dict, *, field=field, pid=pid, proof=proof) -> dict:
            proofs = list(current.get(field) or [])
            for position, existing in enumerate(proofs):
                if (
                    isinstance(existing, dict)
                    and _clean_str(existing.get("id")) == pid
                    and _held_only_for_amount(existing)
                ):
                    proofs[position] = proof
                    return {field: proofs}
            return {}

        if _patch_row_fields(cid, _verify) is None:
            continue
        stored = next(
            (p for p in (get_candidate(cid) or {}).get(field) or []
             if isinstance(p, dict) and _clean_str(p.get("id")) == pid),
            None,
        )
        if not stored or stored.get("verification_state") != state:
            continue
        verified.append({
            "candidate_id": cid,
            "proof_id": pid,
            "amount": int(proof.get("verified_amount") or 0),
            "verification_state": state,
        })
        recalculate_received_total(
            cid,
            trigger="part_payment_release",
            proof_change="verified",
            proof_id=pid,
            reviewer=reviewer,
            reason="A part payment held only for not covering the whole fee was verified.",
        )
    return verified


#: The only fields `link_proof_to_ledger` may write on a proof.
PROOF_LEDGER_LINK_FIELDS = (
    "ledger_entry_id", "payment_id", "evidence_id", "entitlement_id",
    "ledger_action", "ledger_status",
)


def link_proof_to_ledger(cid: str, pid: str, links: dict) -> dict | None:
    """Record on one proof the ledger rows that now credit it.

    Only the link fields are written; the amount, state and file are not
    touched. Returns the updated proof, or None when the row or proof is gone.
    """
    wanted = {
        key: _clean_str(links.get(key))
        for key in PROOF_LEDGER_LINK_FIELDS
        if _clean_str(links.get(key))
    }
    cdata = _load()
    rows = cdata.get("candidates") or []
    idx, field, located = _locate_proof(rows, cid, pid)
    if idx is None or located is None:
        return None
    proofs, position = located
    proof = {**proofs[position], **wanted}
    proofs[position] = proof
    rows[idx][field] = proofs
    rows[idx]["updated_at"] = _now_iso()
    cdata["candidates"] = rows
    _save(cdata)
    return dict(proof)


def _locate_proof(rows: list, cid: str, pid: str):
    """Find a proof in whichever list holds it, typed or legacy."""
    idx = next((i for i, r in enumerate(rows) if r.get("id") == cid), None)
    if idx is None:
        return None, None, None
    for field in ("payment_proofs", "proofs"):
        proofs = list(rows[idx].get(field) or [])
        position = next(
            (i for i, p in enumerate(proofs) if str(p.get("id")) == pid), None
        )
        if position is not None:
            return idx, field, (proofs, position)
    return idx, None, None


def set_proof_file_availability(
    cid: str, pid: str, file_state: str, reason: str, reviewer: str
) -> dict | None:
    """Record what happened to a proof's file, leaving its amount alone.

    A file going missing or being archived says nothing about whether the
    payment occurred, so this never touches the verified amount.
    """
    cdata = _load()
    rows = cdata.get("candidates") or []
    idx, field, found = _locate_proof(rows, cid, pid)
    if not found:
        return None
    proofs, position = found
    proof = dict(proofs[position])
    previous = proof.get("file_availability") or "AVAILABLE"
    if previous == file_state:
        return dict(proof)
    proof.setdefault("file_availability_history", []).append({
        "recorded_at": _now_iso(), "previous": previous, "new": file_state,
        "reviewer": reviewer, "reason": reason,
    })
    proof["file_availability"] = file_state
    proofs[position] = proof
    rows[idx][field] = proofs
    rows[idx]["updated_at"] = _now_iso()
    cdata["candidates"] = rows
    _save(cdata)
    return dict(proof)


def apply_replacement_proof(
    cid: str, pid: str, replacement: dict, reason: str, reviewer: str
) -> dict | None:
    """Point an existing proof record at freshly uploaded evidence.

    The proof keeps its id so everything referring to it still resolves, and the
    superseded capture is recorded rather than discarded — the fact that the
    original was lost is itself part of the audit trail.
    """
    cdata = _load()
    rows = cdata.get("candidates") or []
    idx, field, found = _locate_proof(rows, cid, pid)
    if not found:
        return None
    proofs, position = found
    proof = dict(proofs[position])
    proof.setdefault("replacement_history", []).append({
        "replaced_at": _now_iso(),
        "previous_checksum": proof.get("sha256"),
        "previous_filename": proof.get("original_name"),
        "previous_verified_amount": proof.get("verified_amount"),
        "previous_verification_state": proof.get("verification_state"),
        "new_checksum": replacement.get("sha256"),
        "reviewer": reviewer, "reason": reason,
    })
    for key, value in replacement.items():
        if value not in (None, ""):
            proof[key] = value
    proof["replaced_at"] = _now_iso()
    proofs[position] = proof
    rows[idx][field] = proofs
    rows[idx]["updated_at"] = _now_iso()
    cdata["candidates"] = rows
    _save(cdata)
    return dict(proof)


def recalculate_received_total(
    cid: str,
    *,
    trigger: str,
    reason: str,
    reviewer: str = "system",
    proof_change: str = "",
    proof_id: str = "",
) -> dict | None:
    """Re-derive one candidate's received total from their payment proofs.

    Called whenever proof evidence changes — added, replaced, rejected or
    deleted — so the stored figure never drifts from the evidence. Rows with no
    proof at all are left alone: their recorded amount is the only record of a
    payment made before proofs were captured.
    """
    cdata = _load()
    rows = cdata.get("candidates") or []
    idx = next((i for i, r in enumerate(rows) if r.get("id") == cid), None)
    if idx is None:
        return None
    row = rows[idx]
    proofs = partition_candidate_attachments(row)["payment_proofs"]
    if not payment_receipts.has_proof_evidence(proofs):
        return None
    previous = int(row.get("payment") or 0)
    new_total = payment_receipts.verified_proof_total(proofs)
    already_controlled = _coerce_bool(row.get("payment_proof_controlled"))
    if new_total < previous and not already_controlled:
        # Proofs total less than what is recorded. On a row that was never under
        # proof control this almost always means the earlier payments were made
        # before proofs were captured, so reducing the total here would delete
        # real money. Surface it for reconciliation instead.
        return None
    if new_total == previous:
        rows[idx]["payment_proof_controlled"] = True
        cdata["candidates"] = rows
        _save(cdata)
        return None
    unique = payment_receipts.unique_verified_proofs(proofs)
    rows[idx]["payment"] = new_total
    rows[idx]["payment_proof_controlled"] = True
    rows[idx]["updated_at"] = _now_iso()
    cdata["candidates"] = rows
    _save(cdata)
    from features import payment_recalculation_audit
    payment_recalculation_audit.record_recalculation(
        candidate_id=cid,
        candidate_name=str(row.get("name") or ""),
        previous_total=previous,
        new_total=new_total,
        trigger=trigger,
        proof_change=proof_change,
        proof_id=proof_id,
        reviewer=reviewer,
        reason=reason,
        proof_ids=[str(p.get("id") or "") for p in unique],
        utr=", ".join(
            str(p.get("utr_number") or "") for p in unique if p.get("utr_number")
        ),
        verified_amount=new_total,
    )
    return get_candidate(cid)


def add_proof(cid: str, *, attachment_type: AttachmentType | str | None = None,
              data: bytes, original_name: str, mime_type: str,
              note: str = "", metadata: dict | None = None) -> dict | None:
    """Deprecated compatibility path. A valid explicit type is mandatory."""
    return _store_typed_attachment(
        cid,
        attachment_type=parse_attachment_type(attachment_type),
        data=data,
        original_name=original_name,
        mime_type=mime_type,
        note=note,
        metadata=metadata,
    )


def add_payment_proof(cid: str, **kwargs) -> dict | None:
    return _store_typed_attachment(
        cid, attachment_type=AttachmentType.PAYMENT_PROOF, **kwargs
    )


def add_slot_screenshot_proof(cid: str, **kwargs) -> dict | None:
    return _store_typed_attachment(
        cid, attachment_type=AttachmentType.SLOT_SCREENSHOT_PROOF, **kwargs
    )


def set_profile_photo(cid: str, **kwargs) -> dict | None:
    return _store_typed_attachment(
        cid, attachment_type=AttachmentType.PROFILE_PHOTO, **kwargs
    )


def list_attachments(cid: str, attachment_type: AttachmentType | str) -> list[dict] | None:
    kind = parse_attachment_type(attachment_type)
    for r in _load().get("candidates") or []:
        if r.get("id") == cid:
            value = partition_candidate_attachments(r)[ATTACHMENT_FIELDS[kind]]
            if kind == AttachmentType.PROFILE_PHOTO:
                return [value] if value else []
            return list(value or [])
    return None


def list_proofs(cid: str) -> list[dict] | None:
    return list_attachments(cid, AttachmentType.PAYMENT_PROOF)


def get_attachment(cid: str, pid: str,
                   attachment_type: AttachmentType | str) -> tuple[str, dict] | None:
    """Locate the proof's on-disk path + metadata for serving. Returns
    (absolute_path, entry) or None when either id doesn't resolve."""
    kind = parse_attachment_type(attachment_type)
    for r in _load().get("candidates") or []:
        if r.get("id") != cid:
            continue
        for p in list_attachments(cid, kind) or []:
            if p.get("id") == pid:
                folder = _proof_dir(cid) if p.get("legacy_storage") else _attachment_dir(cid, kind)
                path = os.path.join(folder, p["filename"])
                if not os.path.exists(path):
                    return None
                return path, dict(p)
        return None
    return None


def get_proof(cid: str, pid: str) -> tuple[str, dict] | None:
    return get_attachment(cid, pid, AttachmentType.PAYMENT_PROOF)


def _release_credit_for_deleted_proof(cid: str, removed: dict) -> None:
    """Take back the ledger credit of a payment once no proof of it remains.

    The credit is looked for on every slot of the profile the proof was on,
    because the ledger names whichever slot uploaded it. It is kept while any
    row of the store still holds a proof of the same transaction. A failure here
    must never block removing a wrong attachment, so it is logged and swallowed.
    """
    try:
        from features import payment_verification_engine as pve

        refs = [
            str(removed.get(key) or "")
            for key in ("utr_number", "transaction_id", "reference_number")
            if str(removed.get(key) or "")
        ]
        if not refs:
            return
        wanted = {pve._norm_text(r).replace(" ", "") for r in refs}
        rows = _load().get("candidates") or []
        for row in rows:
            for proof in partition_candidate_attachments(row)["payment_proofs"]:
                held = {
                    pve._norm_text(proof.get(key)).replace(" ", "")
                    for key in ("utr_number", "transaction_id", "reference_number")
                }
                if wanted & (held - {""}):
                    return
        source = next((r for r in rows if r.get("id") == cid), None) or {}
        profile_rows = [
            r for r in rows
            if _normalise_service_type(r.get("service_type"), r) != "round_wise"
        ]
        key = _profile_group_key(source, _phones_by_name_key(profile_rows)) if source else ""
        entity_ids = {cid} | {
            str(r.get("id")) for r in profile_rows
            if key and _profile_group_key(r, _phones_by_name_key(profile_rows)) == key
        }
        pve.release_payment_credit(
            entity_ids=entity_ids,
            references=refs,
            actor="system",
            reason=f"Payment proof {removed.get('id')} deleted; no proof of this transaction remains.",
        )
    except Exception:  # noqa: BLE001 - never block deleting a wrong attachment
        import logging

        logging.getLogger(__name__).exception("could not release the credit of a deleted proof")


#: Images of deleted proofs are moved here (inside the folder that held them),
#: not erased: deleting a proof removes its record, never the evidence itself.
DELETED_PROOF_DIR = "_deleted"


def _set_aside_proof_file(path: str) -> str:
    """Move one proof image into its folder's `_deleted`; returns where it went."""
    folder, name = os.path.split(path)
    target_dir = os.path.join(folder, DELETED_PROOF_DIR)
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(target_dir, name)
    if os.path.exists(target):
        stem, ext = os.path.splitext(name)
        target = os.path.join(
            target_dir, f"{stem}.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}{ext}"
        )
    os.replace(path, target)
    return target


def _discard_proof_file(removed: dict, row_id: str, rows: list[dict]) -> list[str]:
    """Set a proof's image aside only when no row still holds a record of it.

    A profile's slot rows each carry a copy of the same proof, all pointing at
    the one file its owning row stored. Removing the proof from one row used to
    delete that file whatever the others held, leaving their copies with nothing
    behind them. The file goes only with the last record, and then into the
    folder's `_deleted` rather than away: nothing reads it there, and nothing is
    lost. Returns the paths it was moved to.
    """
    proof_id = str(removed.get("id") or "")
    if not proof_id:
        return []
    for row in rows:
        for proof in partition_candidate_attachments(row)["payment_proofs"]:
            if str(proof.get("id")) == proof_id:
                return []
    name = str(removed.get("filename") or "")
    if not name:
        return []
    moved: list[str] = []
    owners = {row_id, str(removed.get("candidate_id") or "")} - {""}
    for owner in owners:
        for folder in (
            _attachment_dir(owner, AttachmentType.PAYMENT_PROOF),
            _proof_dir(owner),
        ):
            path = os.path.join(folder, name)
            try:
                if os.path.isfile(path):
                    moved.append(_set_aside_proof_file(path))
            except OSError:
                pass
    return moved


def _without_payment_proof(row: dict, pid: str) -> tuple[dict, list[tuple[str, dict]]]:
    """This row's proof lists without payment proof `pid`, and what was taken.

    A payment proof is stored in `payment_proofs` or, for uploads made before
    typed attachments, in the legacy `proofs` list, where
    `partition_candidate_attachments` finds it and the editor shows it. Deleting
    used to look in the first list only, so a legacy record -- the uploads whose
    images were lost in the 25 Aug 2026 server move -- answered "Proof not
    found" however often it was deleted. A legacy record is taken only when it
    is a payment proof by the same test that lists it as one, or when it repeats
    a typed payment proof's id and would resurface the moment that one went.
    Returns ({field: remaining list}, [(field, removed record)]).
    """
    pid = str(pid or "")
    patch: dict = {}
    removed: list[tuple[str, dict]] = []
    if not pid or not isinstance(row, dict):
        return patch, removed
    typed = [p for p in (row.get("payment_proofs") or [])]
    kept = []
    for proof in typed:
        if isinstance(proof, dict) and str(proof.get("id")) == pid:
            removed.append(("payment_proofs", dict(proof)))
        else:
            kept.append(proof)
    typed_hit = bool(removed)
    if typed_hit:
        patch["payment_proofs"] = kept
    legacy = [p for p in (row.get("proofs") or [])]
    kept_legacy = []
    for proof in legacy:
        if (
            isinstance(proof, dict)
            and str(proof.get("id")) == pid
            and (
                typed_hit
                or classify_legacy_attachment(proof, row) == AttachmentType.PAYMENT_PROOF
            )
        ):
            removed.append(("proofs", dict(proof)))
        else:
            kept_legacy.append(proof)
    if len(kept_legacy) != len(legacy):
        patch["proofs"] = kept_legacy
    return patch, removed


def delete_proof(cid: str, pid: str) -> bool:
    """Remove one row's record of a proof, set its file aside, recalculate.

    Also searches slot-clone rows with the same name in case the proof was
    merged from another row. The record may be typed or legacy (see
    `_without_payment_proof`). The editor's delete goes through
    `delete_payment_proof`, which removes every copy and guards the money.
    """
    rows = _load(force=True).get("candidates") or []
    target_row = next((r for r in rows if r.get("id") == cid), None)
    if not target_row:
        return False
    name_key = _normalise_candidate_name_key(target_row.get("name") or "")
    # First the exact row, then rows with the same name (slot clones).
    candidates = [target_row] + [
        r for r in rows
        if r.get("id") != cid
        and _normalise_candidate_name_key(r.get("name") or "") == name_key
    ]
    for r in candidates:
        _patch, removed = _without_payment_proof(r, pid)
        if not removed:
            continue
        row_id = str(r["id"])
        if _patch_row_fields(row_id, lambda current: _without_payment_proof(current, pid)[0]) is None:
            return False
        record = removed[0][1]
        _discard_proof_file(record, row_id, _load(force=True).get("candidates") or [])
        _release_credit_for_deleted_proof(row_id, record)
        recalculate_received_total(
            row_id,
            trigger="proof_deleted",
            proof_change="deleted",
            proof_id=pid,
            reason=(
                f"Payment proof {pid} deleted."
                if row_id == cid
                else f"Payment proof {pid} deleted from slot-clone row."
            ),
        )
        return True
    return False


_PROOF_FILE_URL = re.compile(r"^/candidates/([^/]+)/(?:proofs|attachments/payment_proof)/")


def proof_deletion_audit_file() -> str:
    """Where `delete_payment_proof` keeps its append-only log: beside the store."""
    return os.environ.get("PAYMENT_PROOF_DELETION_AUDIT_FILE") or os.path.join(
        os.path.dirname(_FILE), "payment_proof_deletion_audit.json"
    )


def _proof_scope_rows(rows: list[dict], *row_ids: str) -> list[dict]:
    """The rows the editor shows as one candidate, for the rows it names.

    The named rows, every slot row of their profile (the grouping the editor's
    detail view uses), and same-name rows (the slot-clone search `delete_proof`
    has always made). Named rows come first.
    """
    wanted = [str(i) for i in row_ids if str(i or "")]
    by_id = {str(r.get("id") or ""): r for r in rows if isinstance(r, dict)}
    anchors = [by_id[i] for i in dict.fromkeys(wanted) if i in by_id]
    if not anchors:
        return []
    is_profile = lambda r: _normalise_service_type(r.get("service_type"), r) != "round_wise"  # noqa: E731
    profile_rows = [r for r in rows if isinstance(r, dict) and is_profile(r)]
    phones_by_name = _phones_by_name_key(profile_rows)
    group_keys = {
        _profile_group_key(a, phones_by_name) for a in anchors if is_profile(a)
    } - {""}
    name_keys = {_normalise_candidate_name_key(a.get("name") or "") for a in anchors} - {""}
    scope = list(anchors)
    for r in rows:
        if not isinstance(r, dict) or any(r is a for a in anchors):
            continue
        if group_keys and is_profile(r) and _profile_group_key(r, phones_by_name) in group_keys:
            scope.append(r)
        elif name_keys and _normalise_candidate_name_key(r.get("name") or "") in name_keys:
            scope.append(r)
    return scope


def _proof_image_available(copies: list[dict]) -> bool:
    """Can the editor show this proof's screenshot from any of its copies?

    Asked exactly as the editor asks: through the URL the record carries, served
    by `get_attachment`. A record whose state already says the file cannot be
    re-read is unavailable however the disk looks.
    """
    for proof in copies:
        if payment_receipts.file_availability(proof) in payment_receipts.FILE_STATES_BLOCKING_VERIFICATION:
            continue
        match = _PROOF_FILE_URL.match(str(proof.get("url") or ""))
        if match and get_attachment(
            match.group(1), str(proof.get("id") or ""), AttachmentType.PAYMENT_PROOF
        ):
            return True
    return False


def _verified_figures(proofs: list[dict]) -> dict:
    unique = payment_receipts.unique_verified_proofs(proofs)
    return {
        "verified_total": sum(payment_receipts.proof_amount(p) for p in unique),
        "verified_count": len(unique),
    }


def _proofs_by_id(rows: list[dict]) -> list[dict]:
    """The union of these rows' payment proofs, one per id, as the editor merges them."""
    seen: dict[str, dict] = {}
    for row in rows:
        for proof in partition_candidate_attachments(row)["payment_proofs"]:
            key = str(proof.get("id") or "")
            if key and key not in seen:
                seen[key] = proof
    return list(seen.values())


def delete_payment_proof(
    cid: str, pid: str, *, view: str = "", reviewer: str = "administrator"
) -> dict:
    """Delete one payment proof as the editor shows it.

    The editor shows a candidate's proofs from all its rows merged by id, and a
    profile's slot rows each carry a copy of a proof under the same id. Removing
    the copy on one row left the others, so the proof came back on the next
    read and the counts never moved. Every copy goes, typed or legacy.

    Money: a proof whose screenshot is still shown is deleted as before -- the
    received total is recalculated from the remaining verified proofs and the
    ledger credit is released once no proof of that transaction remains. A
    proof whose screenshot is gone is a record only: deleting it never
    recalculates and never touches the ledger, and it is refused outright if
    removing it would change a verified figure of the candidate or of any row
    that holds it, because then it is the only evidence of a verified payment
    (the amount, reference and receiver it recorded are that evidence).

    Every outcome but "not found" is written to the deletion audit, the
    original records whole, before anything is removed. Returns a dict whose
    `status` is "deleted", "refused", "not_found" or "failed".
    """
    from features import payment_proof_deletion_audit

    cid, pid, view = _clean_str(cid), _clean_str(pid), _clean_str(view)
    rows = _load(force=True).get("candidates") or []
    scope = _proof_scope_rows(rows, cid, view)
    holders: list[tuple[str, str, dict]] = []
    for row in scope:
        for field, record in _without_payment_proof(row, pid)[1]:
            holders.append((str(row.get("id") or ""), field, record))
    if not pid or not holders:
        return {"status": "not_found", "message": "Proof not found"}

    holder_ids = list(dict.fromkeys(row_id for row_id, _, _ in holders))
    record = next((rec for _, field, rec in holders if field == "payment_proofs"), holders[0][2])
    image_available = _proof_image_available([rec for _, _, rec in holders])
    orphaned = not image_available

    union = _proofs_by_id(scope)
    figures = {
        "candidate": {
            "before": _verified_figures(union),
            "after": _verified_figures([p for p in union if str(p.get("id")) != pid]),
        }
    }
    for row in scope:
        row_id = str(row.get("id") or "")
        if row_id not in holder_ids:
            continue
        own = partition_candidate_attachments(row)["payment_proofs"]
        figures[row_id] = {
            "before": _verified_figures(own),
            "after": _verified_figures([p for p in own if str(p.get("id")) != pid]),
        }
    unchanged = all(f["before"] == f["after"] for f in figures.values())

    audit_file = proof_deletion_audit_file()
    entry = {
        "proof_id": pid,
        "requested_candidate_id": cid,
        "view_candidate_id": view,
        "reviewer": _clean_str(reviewer) or "administrator",
        "screenshot_available": image_available,
        "verified_figures": figures,
        "copies": [
            {"row_id": row_id, "field": field, "record": rec}
            for row_id, field, rec in holders
        ],
    }
    if orphaned and not unchanged:
        stake = (
            figures["candidate"]["before"]["verified_total"]
            - figures["candidate"]["after"]["verified_total"]
        ) or max(
            (f["before"]["verified_total"] - f["after"]["verified_total"] for f in figures.values()),
            default=0,
        )
        amount = f"verified ₹{stake:,} payment" if stake > 0 else "verified payment"
        message = (
            f"This record is the only evidence of a {amount}, so it was kept: "
            "deleting it would change the received total. Its screenshot is "
            "unavailable; re-upload the screenshot to restore it."
        )
        payment_proof_deletion_audit.record(
            audit_file, {**entry, "outcome": "refused", "reason": message}
        )
        return {"status": "refused", "reason": "verified_payment_evidence", "message": message}

    logged = payment_proof_deletion_audit.record(
        audit_file,
        {
            **entry,
            "outcome": "deleted",
            "reason": (
                "Screenshot unavailable; record deleted without changing any payment figure."
                if orphaned
                else "Payment proof deleted; received total recalculated from the remaining verified proofs."
            ),
        },
    )
    failed = [
        row_id for row_id in holder_ids
        if _patch_row_fields(row_id, lambda current: _without_payment_proof(current, pid)[0]) is None
    ]
    if failed:
        payment_proof_deletion_audit.record(
            audit_file,
            {"proof_id": pid, "outcome": "incomplete", "failed_rows": failed,
             "deleted_entry_id": logged["entry_id"]},
        )
        return {
            "status": "failed",
            "message": "The proof could not be removed from every record. Try again.",
        }

    after = _load(force=True).get("candidates") or []
    set_aside: list[str] = []
    for row_id, _, rec in holders:
        set_aside.extend(_discard_proof_file(rec, row_id, after))
    if set_aside:
        payment_proof_deletion_audit.record(
            audit_file,
            {"proof_id": pid, "outcome": "file_set_aside", "paths": set_aside,
             "deleted_entry_id": logged["entry_id"]},
        )
    if not orphaned:
        _release_credit_for_deleted_proof(holder_ids[0], record)
        for row_id in holder_ids:
            recalculate_received_total(
                row_id,
                trigger="proof_deleted",
                proof_change="deleted",
                proof_id=pid,
                reviewer=_clean_str(reviewer) or "administrator",
                reason=f"Payment proof {pid} deleted.",
            )
    return {
        "status": "deleted",
        "proof_id": pid,
        "rows": holder_ids,
        "screenshot_available": image_available,
        "financially_unchanged": unchanged,
        "audit_entry_id": logged["entry_id"],
    }


def update_proof_note(cid: str, pid: str, note: str) -> dict | None:
    """Operator can tag a proof after upload (e.g. '₹10k UPI · 26 May')."""
    cdata = _load()
    rows = cdata.get("candidates") or []
    for r in rows:
        if r.get("id") != cid:
            continue
        for p in (r.get("payment_proofs") or []):
            if p.get("id") == pid:
                p["note"] = _clean_str(note)[:200]
                r["updated_at"] = _now_iso()
                cdata["candidates"] = rows
                _save(cdata)
                return dict(p)
        return None
    return None


# ── Resume helpers ────────────────────────────────────────────────────────────

def _resume_dir(cid: str) -> str:
    return os.path.join(RESUMES_DIR, cid)


#: Superseded resume files are moved here (inside the candidate's folder), not
#: deleted: they stay until the owner approves a clean-up.
SUPERSEDED_RESUME_DIR = "_superseded"


def _resume_file_path(row_id: str, item: dict) -> str:
    storage = _resume_storage_candidate_id(str(row_id), item)
    return os.path.join(_resume_dir(storage), str(item.get("filename") or ""))


def _resume_file_present(row_id: str, item: dict) -> bool:
    return bool(item.get("filename")) and os.path.isfile(_resume_file_path(row_id, item))


def active_resume(rows: list[dict]) -> dict | None:
    """The one resume shown for a person: the newest whose file is stored.

    A person has one current resume. Older versions, copies left on other slot
    rows and records whose file was lost (the 25 Aug server move) stay in the
    data as history but are never shown or counted."""
    best = None
    for row in rows:
        for item in row.get("resumes") or []:
            if not _resume_file_present(str(row.get("id") or ""), item):
                continue
            if best is None or str(item.get("uploaded_at") or "") > str(best.get("uploaded_at") or ""):
                best = dict(item)
    return best


def resume_missing_row_ids(ids) -> set[str]:
    """The slot rows whose person must have a resume and has none stored.

    The same rule as Pending Works' Missing Resume: Profile service only, one
    resume per person, counted across every slot row of that person. Round-wise
    bookings need no resume; an import stub is not a candidate. Daily Ops uses
    this to hold a status change until the resume is uploaded (owner, 29 Nov).
    """
    wanted = {str(i) for i in ids or () if str(i or "")}
    if not wanted:
        return set()
    profile_rows = [
        r for r in (_load().get("candidates") or [])
        if isinstance(r, dict)
        and _normalise_service_type(r.get("service_type"), r) != "round_wise"
    ]
    phones_by_name = _phones_by_name_key(profile_rows)
    key_by_id: dict[str, str] = {}
    groups: dict[str, list[dict]] = {}
    for row in profile_rows:
        rid = str(row.get("id") or "")
        key = _profile_group_key(row, phones_by_name) or f"__row__:{rid}"
        key_by_id[rid] = key
        groups.setdefault(key, []).append(row)
    has_resume: dict[str, bool] = {}
    missing: set[str] = set()
    for rid in wanted:
        key = key_by_id.get(rid)
        if key is None:
            continue
        row = next(r for r in groups[key] if str(r.get("id") or "") == rid)
        if _is_roster_placeholder(row):
            continue
        if key not in has_resume:
            has_resume[key] = active_resume(groups[key]) is not None
        if not has_resume[key]:
            missing.add(rid)
    return missing


def _annotate_resume_missing(rows: list[dict]) -> list[dict]:
    """Mark each roster row whose status change must wait for a resume."""
    missing = resume_missing_row_ids(r.get("id") for r in rows)
    for row in rows:
        row["resume_missing"] = str(row.get("id") or "") in missing
    return rows


def _set_active_resume(target: dict, rows: list[dict], history_count: int) -> None:
    active = active_resume(rows)
    target["active_resume"] = active
    target["latest_resume"] = active
    target["resume_count"] = 1 if active else 0
    target["resume_history_count"] = history_count


def _resume_digest(row_id: str, item: dict) -> str:
    if item.get("sha256"):
        return str(item["sha256"])
    try:
        with open(_resume_file_path(row_id, item), "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return ""


def reconcile_resume_metadata() -> int:
    """Restore metadata for resume files that survived an incomplete restore.

    Earlier deployments preserved the documents in ``candidates_resumes`` but
    dropped their JSON records.  Recreate a minimal version record only when a
    folder belongs to an existing candidate; unknown folders are left untouched
    rather than risk assigning a document to the wrong person.
    """
    if not os.path.isdir(RESUMES_DIR):
        return 0
    data = _load()
    changed = 0
    for row in data.get("candidates") or []:
        cid = _clean_str(row.get("id"))
        if not cid:
            continue
        folder = _resume_dir(cid)
        if not os.path.isdir(folder):
            continue
        entries = list(row.get("resumes") or [])
        known = {_clean_str(item.get("filename")) for item in entries}
        # A superseded version is history, not a file to bring back.
        known |= {_clean_str(item.get("filename")) for item in row.get("resume_history") or []}
        row_changed = False
        for filename in sorted(os.listdir(folder)):
            path = os.path.join(folder, filename)
            if not os.path.isfile(path) or filename in known:
                continue
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            mime = {
                "pdf": "application/pdf",
                "doc": "application/msword",
                "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "txt": "text/plain",
            }.get(ext)
            if not mime:
                continue
            entries.append({
                "id": filename.rsplit(".", 1)[0][:32],
                "filename": filename,
                "original_name": filename,
                "mime_type": mime,
                "size": os.path.getsize(path),
                "note": "",
                "uploaded_at": datetime.fromtimestamp(
                    os.path.getmtime(path), timezone.utc
                ).isoformat(),
                "url": f"/candidates/{cid}/resumes/{filename.rsplit('.', 1)[0][:32]}",
            })
            known.add(filename)
            changed += 1
            row_changed = True
        if row_changed:
            row["resumes"] = entries
    if changed:
        _save(data)
    return changed


def _resume_storage_candidate_id(candidate_id: str, entry: dict) -> str:
    """Find the folder that actually owns a stored resume file.

    Profile de-duplication can give a candidate a new visible ID while their
    older resume record keeps its original URL.  Keep that legacy folder link
    intact so existing files remain viewable instead of looking "missing".
    """
    stored = _clean_str(entry.get("storage_candidate_id"))
    if stored:
        return stored
    match = re.search(r"/candidates/([^/]+)/resumes/", _clean_str(entry.get("url")))
    return match.group(1) if match else candidate_id


def _ext_from_resume_mime(mime: str, fallback_name: str = "") -> str:
    mime = (mime or "").lower().split(";")[0].strip()
    if mime in _ALLOWED_RESUME_MIME:
        return _ALLOWED_RESUME_MIME[mime]
    if fallback_name and "." in fallback_name:
        ext = fallback_name.rsplit(".", 1)[-1].lower()
        if ext in {"pdf", "doc", "docx", "txt"}:
            return ext
    return ""


def add_resume(cid: str, *, data: bytes, original_name: str, mime_type: str,
               note: str = "") -> dict | None:
    """Persist an updated resume for `cid`. Each upload is kept as a version."""
    if not data:
        raise ValueError("Empty upload")
    if len(data) > MAX_RESUME_BYTES:
        raise ValueError(f"File too large (max {MAX_RESUME_BYTES // (1024*1024)} MB)")
    ext = _ext_from_resume_mime(mime_type, original_name)
    if not ext:
        raise ValueError("Only PDF, Word (.doc/.docx), or plain text files are allowed")

    cdata = _load()
    rows = cdata.get("candidates") or []
    idx = next((i for i, r in enumerate(rows) if r.get("id") == cid), -1)
    if idx < 0:
        return None

    existing = list(rows[idx].get("resumes") or [])
    digest = hashlib.sha256(data).hexdigest()

    # Re-uploading the same file is not a new version of anything. One
    # candidate accumulated eight byte-identical copies over eighty minutes
    # because every attempt appended a row -- and the same file uploaded from
    # another of the person's slot rows was stored again there.
    for owner in _resume_owner_rows(cid) or [rows[idx]]:
        for item in owner.get("resumes") or []:
            if _resume_file_present(str(owner.get("id") or ""), item) and _resume_digest(str(owner.get("id") or ""), item) == digest:
                return dict(item)

    rid = uuid.uuid4().hex[:12]
    filename = f"{rid}.{ext}"
    folder = _resume_dir(cid)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)

    entry = {
        "id":            rid,
        "filename":      filename,
        "original_name": (original_name or filename)[:160],
        "mime_type":     mime_type or "application/octet-stream",
        "size":          len(data),
        "sha256":        digest,
        "note":          _clean_str(note)[:200],
        "uploaded_at":   _now_iso(),
        "url":           f"/candidates/{cid}/resumes/{rid}",
    }
    # A candidate has one current resume. A newer one supersedes the last
    # rather than joining a pile nobody can pick the right file out of. The
    # superseded file is moved aside (never deleted) and its record kept as
    # history, until the owner approves a clean-up. Being in a sub-folder, it
    # is not picked up again by reconcile_resume_metadata.
    history = list(rows[idx].get("resume_history") or [])
    for item in existing:
        record = dict(item, superseded_at=_now_iso(), superseded_by=rid)
        current = _resume_file_path(cid, item)
        if item.get("filename") and os.path.isfile(current):
            archive = os.path.join(os.path.dirname(current), SUPERSEDED_RESUME_DIR)
            try:
                os.makedirs(archive, exist_ok=True)
                os.replace(current, os.path.join(archive, str(item["filename"])))
                record["archived_file"] = os.path.join(SUPERSEDED_RESUME_DIR, str(item["filename"]))
            except OSError:
                # A file we cannot move stays where it is; the new resume still lands.
                record["archived_file"] = ""
        history.append(record)
    rows[idx]["resumes"] = [entry]
    if history:
        rows[idx]["resume_history"] = history
    rows[idx]["updated_at"] = _now_iso()
    cdata["candidates"] = rows
    _save(cdata)
    return entry


def _resume_owner_rows(cid: str) -> list[dict]:
    """Every row that can legitimately hold this candidate's resumes.

    One person often has several rows — a new one is cloned for each interview
    slot — and the resume dialog lists all of their files together. A link
    opened from that list therefore names whichever row was on screen, which
    is frequently not the row the file was uploaded against.
    """
    rows = _load().get("candidates") or []
    try:
        identity = {str(value) for value in candidate_identity_ids(cid) if value}
    except Exception:
        identity = {str(cid)}
    identity.add(str(cid))

    row = next((r for r in rows if str(r.get("id")) == str(cid)), None)
    phone_key = candidate_phone_identity(row.get("phone")) if row else ""
    name_key = _normalise_candidate_name_key(row.get("name") or "") if row else ""

    owners = []
    for candidate in rows:
        if str(candidate.get("id")) in identity:
            owners.append(candidate)
            continue
        # Same person, different row: match the identity the candidate list
        # itself uses to collapse duplicates.
        if phone_key and candidate_phone_identity(candidate.get("phone")) == phone_key:
            owners.append(candidate)
        elif name_key and _normalise_candidate_name_key(candidate.get("name") or "") == name_key:
            owners.append(candidate)
    return owners


def find_resume(cid: str, rid: str) -> tuple[str, dict, str] | None:
    """Locate a resume by its immutable id. Returns (path, entry, owner_id).

    The resume id is the stable handle; the candidate id in a URL only says
    which row the reader was looking at. Resolving on the id alone is what
    stops a preview answering "Resume not found" for a file that is present.
    """
    for row in _resume_owner_rows(cid):
        for item in (row.get("resumes") or []):
            if item.get("id") != rid:
                continue
            owner = str(row.get("id") or cid)
            storage_cid = _resume_storage_candidate_id(owner, item)
            path = os.path.join(_resume_dir(storage_cid), str(item.get("filename") or ""))
            if not item.get("filename") or not os.path.exists(path):
                return None
            return path, dict(item), owner
    return None


def get_resume(cid: str, rid: str) -> tuple[str, dict] | None:
    found = find_resume(cid, rid)
    return (found[0], found[1]) if found else None


def delete_resume(cid: str, rid: str) -> bool:
    cdata = _load()
    rows = cdata.get("candidates") or []
    owner_ids = {str(row.get("id")) for row in _resume_owner_rows(cid)}
    for r in rows:
        if str(r.get("id")) not in owner_ids:
            continue
        resumes = list(r.get("resumes") or [])
        for i, item in enumerate(resumes):
            if item.get("id") == rid:
                # The row holding the entry owns the file, not the row the
                # request came in on.
                storage_cid = _resume_storage_candidate_id(str(r.get("id") or cid), item)
                path = os.path.join(_resume_dir(storage_cid), item["filename"])
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except OSError:
                    pass
                resumes.pop(i)
                r["resumes"] = resumes
                r["updated_at"] = _now_iso()
                cdata["candidates"] = rows
                _save(cdata)
                return True
        # Keep looking: the person's other rows may hold it.
    return False


def update_resume_note(cid: str, rid: str, note: str) -> dict | None:
    cdata = _load()
    rows = cdata.get("candidates") or []
    # Renaming touches the display note only. The stored filename and the
    # folder it lives in are never derived from what the reader typed, so a
    # rename cannot detach a record from its file.
    owner_ids = {str(row.get("id")) for row in _resume_owner_rows(cid)}
    for r in rows:
        if str(r.get("id")) not in owner_ids:
            continue
        for item in (r.get("resumes") or []):
            if item.get("id") == rid:
                item["note"] = _clean_str(note)[:200]
                r["updated_at"] = _now_iso()
                cdata["candidates"] = rows
                _save(cdata)
                return dict(item)
    return None


def bulk_replace(rows: list[dict]) -> int:
    """Replace the entire list (used by the one-shot seed importer).
    Returns the count written."""
    cleaned = [_normalise(r) for r in rows if (r.get("name") or "").strip()]
    _save({"candidates": cleaned, "updated_at": _now_iso()})
    return len(cleaned)


def bulk_upsert(rows: list[dict]) -> dict:
    """Append rows, dedup by (name, phone, date) to avoid double-imports.
    Returns counts of added / skipped."""
    data = _load()
    existing = data.get("candidates") or []
    existing_keys = {
        ((r.get("name") or "").lower(), (r.get("phone") or ""), (r.get("date") or ""))
        for r in existing
    }
    added = 0
    skipped = 0
    for raw in rows:
        if not (raw.get("name") or "").strip():
            skipped += 1
            continue
        row = _normalise(raw)
        key = (row["name"].lower(), row["phone"], row["date"])
        if key in existing_keys:
            skipped += 1
            continue
        existing.append(row)
        existing_keys.add(key)
        added += 1
    data["candidates"] = existing
    _save(data)
    return {"added": added, "skipped": skipped, "total": len(existing)}

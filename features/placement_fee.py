"""Placement fee: the profile-service charge on a hired candidate's salary.

Owner, 4 Dec 2026: a profile-service candidate who is hired owes
`% on CTC` of the offered yearly CTC. It is charged on top of the up-front
service fee, falls due as soon as the offer is confirmed, and is the company's
alone -- no referrer share.

The offer counts as confirmed when the candidate is Selected (profile-wise,
stage Completed -- how the team records a placement today) or an offer case
for them is VERIFIED. Nothing moves offer cases to VERIFIED at present (manual
review answers 410), so Selected is the signal that actually fires.

This module only derives figures. It never touches `payment`,
`expected_payment` or the service/BGV allocation, so referrer commission,
complimentary amounts and company revenue are computed exactly as before.
Money received against the fee is recorded on its own field,
`placement_fee_received`.

The yearly CTC comes from, in order:
  1. `placement_ctc` on the candidate, set by an admin (rupees a year);
  2. the newest VERIFIED offer for the candidate's Candidate IDs, when the
     amount it states can be read as a yearly rupee figure ("offer");
  3. the newest offer still awaiting review, read the same way, and shown as
     "offer_unverified" so an admin can check it against the letter.
A confirmed placement with no readable CTC is "needs CTC" so an admin enters
it; nothing is guessed.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Callable, Iterable

logger = logging.getLogger("teleautomation.placement_fee")

# Offer letters state CTC in rupees ("12,00,000") or in lakhs ("12 LPA").
# Below this a number is read as lakhs; at or above LAKH it is rupees. Anything
# between is ambiguous (a monthly figure, or a typo) and needs an admin.
_LAKHS_BELOW = 200
LAKH = 100_000
_RUPEE_CURRENCIES = {"", "INR", "RS", "RS.", "RUPEES", "₹", "LPA", "LAKHS", "LAKH"}

STATUS_AWAITING_OFFER = "awaiting_offer"
STATUS_NEEDS_CTC = "needs_ctc"
STATUS_DUE = "due"
STATUS_PART_PAID = "part_paid"
STATUS_PAID = "paid"


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("₹", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def annual_ctc_rupees(value: Any, currency: Any = None) -> int | None:
    """A yearly CTC in whole rupees, or None when it cannot be read safely."""
    cur = str(currency or "").strip().upper()
    if cur not in _RUPEE_CURRENCIES:
        return None
    amount = _number(value)
    if amount is None or amount <= 0:
        return None
    if amount < _LAKHS_BELOW:
        return int(round(amount * LAKH))
    if amount >= LAKH:
        return int(round(amount))
    return None


def _percentage(row: dict) -> float | None:
    pct = _number(row.get("ctc_percentage"))
    if pct is None or pct <= 0 or pct > 100:
        return None
    return pct


def _manual_ctc(row: dict) -> int | None:
    amount = _number(row.get("placement_ctc"))
    if amount is None or amount <= 0:
        return None
    return int(round(amount))


def received(row: dict) -> int:
    amount = _number(row.get("placement_fee_received"))
    return max(0, int(round(amount))) if amount else 0


def _offer_sort_key(offer: dict) -> str:
    return str(offer.get("reviewed_at") or offer.get("updated_at") or offer.get("offer_date") or "")


def _is_verified(offer: dict) -> bool:
    return str(offer.get("verification_status") or "").upper() == "VERIFIED"


def offers_for(ids: Iterable[str], offers: Iterable[dict]) -> list[dict]:
    """Offers whose Candidate ID is one of `ids`: verified first, each newest first."""
    wanted = {str(i) for i in ids if i}
    matched = [
        offer for offer in offers
        if {str(offer.get("candidate_id") or ""), str(offer.get("canonical_candidate_id") or "")} & wanted
    ]
    matched.sort(key=_offer_sort_key, reverse=True)
    return sorted(matched, key=lambda offer: not _is_verified(offer))


def fee_for(row: dict, offers: Iterable[dict]) -> dict[str, Any] | None:
    """The placement fee for one profile-service candidate row.

    `offers` are that candidate's offer cases as `offers_for` orders them.
    Returns None for a row the fee does not apply to (round-wise, or no valid
    % on CTC).
    """
    from features import candidate_store

    if candidate_store._normalise_service_type(row.get("service_type"), row) != "profile_service":
        return None
    pct = _percentage(row)
    if pct is None:
        return None
    offers = list(offers)
    offer = offers[0] if offers else None
    verified = any(_is_verified(o) for o in offers)
    selected = bool(candidate_store.candidate_is_selected(row))
    manual = _manual_ctc(row)
    if manual is not None:
        ctc, source = manual, "admin"
    else:
        ctc, source = None, ""
        for candidate_offer in offers:
            ctc = annual_ctc_rupees(candidate_offer.get("offered_ctc"), candidate_offer.get("currency"))
            if ctc is not None:
                offer = candidate_offer
                source = "offer" if _is_verified(candidate_offer) else "offer_unverified"
                break
    paid = received(row)
    result: dict[str, Any] = {
        "candidate_id": str(row.get("id") or ""),
        "name": str(row.get("name") or ""),
        "reference": str(row.get("reference") or ""),
        "ctc_percentage": int(pct) if float(pct).is_integer() else pct,
        "company": str((offer or {}).get("company_name") or ""),
        "job_title": str((offer or {}).get("job_title") or ""),
        "offer_date": str((offer or {}).get("offer_date") or "") or None,
        "joining_date": str((offer or {}).get("joining_date") or "") or None,
        "offer_verified": verified,
        "selected": selected,
        "ctc": ctc,
        "ctc_source": source,
        "offered_ctc_raw": (offer or {}).get("offered_ctc"),
        "due": 0,
        "received": paid,
        "outstanding": 0,
    }
    if not (verified or selected):
        # An offer still awaiting review is not yet a placement.
        result["status"] = STATUS_AWAITING_OFFER
        return result
    if ctc is None:
        result["status"] = STATUS_NEEDS_CTC
        return result
    due = int(round(ctc * float(pct) / 100))
    result["due"] = due
    result["outstanding"] = max(0, due - paid)
    if paid <= 0:
        result["status"] = STATUS_DUE
    elif paid < due:
        result["status"] = STATUS_PART_PAID
    else:
        result["status"] = STATUS_PAID
    return result


def _offers() -> list[dict]:
    from core import recruitment_mail_store

    return recruitment_mail_store.placement_offer_rows()


def _candidate_ids(cid: str) -> set[str]:
    from features import candidate_store

    return {str(v) for v in candidate_store.candidate_identity_ids(cid, include_name_matches=False) if v} | {str(cid)}


def placement_fees(
    rows: Iterable[dict] | None = None,
    *,
    offers: Iterable[dict] | None = None,
    ids_for: Callable[[str], set[str]] | None = None,
) -> dict[str, Any]:
    """Every Selected profile-service candidate, and any with a verified offer.

    Candidates not yet placed are left out: nothing is due yet.
    """
    from features import candidate_store

    if rows is None:
        rows = candidate_store.list_candidates()
    offer_list = list(_offers() if offers is None else offers)
    ids_for = ids_for or _candidate_ids
    items: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        cid = str(row.get("id") or "")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        fee = fee_for(row, offers_for(ids_for(cid), offer_list))
        if fee is None or fee["status"] == STATUS_AWAITING_OFFER:
            continue
        items.append(fee)
    order = {STATUS_NEEDS_CTC: 0, STATUS_DUE: 1, STATUS_PART_PAID: 2, STATUS_PAID: 3}
    items.sort(key=lambda f: (order.get(f["status"], 9), -int(f["outstanding"] or 0), f["name"].lower()))
    return {
        "items": items,
        "totals": {
            "due": sum(int(f["due"]) for f in items),
            "received": sum(int(f["received"]) for f in items),
            "outstanding": sum(int(f["outstanding"]) for f in items),
            "needs_ctc": sum(1 for f in items if f["status"] == STATUS_NEEDS_CTC),
            "count": len(items),
        },
    }


# Mail statuses that say an offer exists (candidate_job_status). "Selected"
# from an employer is not one: an offer may still not follow.
OFFER_STAGE_STATUSES = frozenset({
    "Offer Received", "Offer Accepted", "Joining Confirmed", "Onboarding Started", "Joined",
})
_NOT_SELECTABLE_STAGES = {"completed", "dropped"}


def _offer_stage_rows() -> list[dict]:
    from core import recruitment_mail_store

    return recruitment_mail_store.offer_stage_rows()


def _selectable(row: dict) -> bool:
    from features import candidate_store

    return (
        candidate_store._normalise_service_type(row.get("service_type"), row) == "profile_service"
        and str(row.get("stage") or "").strip().lower() not in _NOT_SELECTABLE_STAGES
    )


def offers_not_selected(
    rows: Iterable[dict] | None = None,
    *,
    statuses: Iterable[dict] | None = None,
    ids_for: Callable[[str], set[str]] | None = None,
) -> list[dict[str, Any]]:
    """Profile-service candidates the mail pipeline saw an offer for, not yet Selected.

    Read-only: what an admin confirms with one click (Mark Selected), or what
    AI_OFFER_AUTO_SELECT_ENABLED would select on its own.
    """
    from features import candidate_store

    if rows is None:
        rows = candidate_store.list_candidates()
    by_id: dict[str, dict] = {}
    for status in (_offer_stage_rows() if statuses is None else statuses):
        if str(status.get("status") or "") in OFFER_STAGE_STATUSES:
            by_id[str(status.get("candidate_id") or "")] = status
    ids_for = ids_for or _candidate_ids
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        cid = str(row.get("id") or "")
        if not cid or cid in seen or not _selectable(row):
            continue
        seen.add(cid)
        matches = [by_id[i] for i in ids_for(cid) if i in by_id]
        if not matches:
            continue
        latest = max(matches, key=lambda m: str(m.get("updated_at") or ""))
        out.append({
            "candidate_id": cid,
            "name": str(row.get("name") or ""),
            "reference": str(row.get("reference") or ""),
            "stage": str(row.get("stage") or ""),
            "mail_status": str(latest.get("status") or ""),
            "confidence": latest.get("confidence"),
            "detected_at": str(latest.get("updated_at") or "") or None,
        })
    out.sort(key=lambda item: str(item["detected_at"] or ""), reverse=True)
    return out


def auto_select_enabled() -> bool:
    return os.getenv("AI_OFFER_AUTO_SELECT_ENABLED", "false").strip().lower() == "true"


def select_on_offer(candidate_id: str, mail_status: str) -> bool:
    """Mark a profile-service candidate Selected once the mail pipeline sees an offer.

    Off unless AI_OFFER_AUTO_SELECT_ENABLED=true: Selected releases the
    profile-closure complimentary amounts and makes the placement fee due, so
    the owner turns it on after checking "Offer detected, not Selected" in
    Placement fees. Only the high-confidence, validated transitions
    apply_candidate_job_status already accepts reach here. Never raises: the
    mail pipeline must not fail on it.
    """
    if not auto_select_enabled() or mail_status not in OFFER_STAGE_STATUSES or not candidate_id:
        return False
    try:
        from features import candidate_store

        row = candidate_store.get_candidate(candidate_id)
        if not row or not _selectable(row):
            return False
        updated = candidate_store.update_candidate(candidate_id, {"stage": "completed"})
        if updated:
            logger.info("candidate %s marked Selected on mail status %s", candidate_id, mail_status)
        return bool(updated)
    except Exception:
        logger.exception("could not mark candidate %s Selected on an offer", candidate_id)
        return False

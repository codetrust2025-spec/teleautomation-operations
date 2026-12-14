"""Designations, technology stacks and each candidate's classification.

Reads are open to every signed-in operator. Recording, verifying and importing
a classification is for an administrator: those write to the classification
store only (features/candidate_classification.py), never to a candidate
record, a booking or a payment.
"""

from __future__ import annotations

import asyncio
import csv
import io

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import Response

router = APIRouter()


def _actor(request: Request) -> str:
    from core.operations_api_helpers import operations_actor

    return operations_actor(request)


def _require_admin(request: Request) -> None:
    """Classification changes are the administrator's decision, as payroll is."""
    from core import dashboard_auth_vps as auth
    from core.dashboard_access import is_internal_service_authorized

    if is_internal_service_authorized(request):
        raise HTTPException(status_code=403, detail="Administrator access required")
    profile = auth.operator_profile_from_cookies(dict(request.cookies))
    if not auth.is_payroll_admin_profile(profile):
        raise HTTPException(status_code=403, detail="Administrator access required")


def _can_edit(request: Request) -> bool:
    try:
        _require_admin(request)
        return True
    except HTTPException:
        return False


def _all_rows() -> list[dict]:
    from features import candidate_store

    return candidate_store.list_candidates(stage="all", month="all", include_test_records=False)


def _row(cid: str) -> dict:
    from features import candidate_store

    row = candidate_store.get_candidate(cid)
    if not row:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return row


def _duplicates(row: dict, rows: list[dict]) -> list[dict]:
    """Other records of the same person (by phone identity, else name). Listed,
    never merged."""
    from features import candidate_classification as cc

    key = cc.person_key(row)
    return [
        {
            "id": other.get("id"),
            "stage": other.get("stage"),
            "service_type": other.get("service_type"),
            "technology": other.get("technology") or "",
            "designation_id": other.get("designation_id"),
            "designation": other.get("designation"),
            "classification_status": other.get("classification_status"),
        }
        for other in rows
        if other.get("id") != row.get("id") and cc.person_key(other) == key
    ]


def _review_item(row: dict, rows: list[dict]) -> dict:
    resumes = row.get("resumes") or []
    active = row.get("active_resume") or {}
    return {
        "id": row.get("id"),
        "name": row.get("name") or "",
        "stage": row.get("stage") or "",
        "service_type": row.get("service_type") or "",
        "reference": row.get("reference") or "",
        # The original free-text value, exactly as entered.
        "technology": row.get("technology") or "",
        "interview_role": row.get("interview_role") or "",
        "interview_company": row.get("interview_company") or "",
        "resume_count": len(resumes),
        "active_resume_id": active.get("id") if isinstance(active, dict) else None,
        "resumes": [
            {"id": r.get("id"), "original_name": r.get("original_name") or r.get("filename") or "",
             "uploaded_at": r.get("uploaded_at") or ""}
            for r in resumes if isinstance(r, dict)
        ],
        "duplicates": _duplicates(row, rows),
        **{k: row.get(k) for k in (
            "designation_id", "designation", "designation_basis", "designation_display",
            "designation_family", "designation_specific",
            "technology_stack_id", "technology_stack", "secondary_skills",
            "classification_status", "classification_status_label", "classification_source",
            "classification_note", "classification_updated_at", "classification_updated_by",
            "classification_verified_at", "classification_verified_by",
            "classification_technology_changed",
        )},
    }


@router.get("/designations/taxonomy")
async def designations_taxonomy(request: Request):
    from features import designation_taxonomy

    return {"status": "ok", "taxonomy": designation_taxonomy.taxonomy(), "can_edit": _can_edit(request)}


@router.get("/designations/summary")
async def designations_summary(
    request: Request,
    month: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    reference: str | None = Query(default=None),
):
    """Records and unique people under each designation, stack and status."""
    from core.dashboard_access import handler_reference_scope
    from features import candidate_classification, candidate_store

    reference = handler_reference_scope(request, reference)
    rows = await asyncio.to_thread(
        candidate_store.list_candidates,
        stage=stage, month=month, reference=reference, include_test_records=False,
    )
    return {"status": "ok", **candidate_classification.summary(rows)}


@router.get("/designations/review")
async def designations_review(
    request: Request,
    status: list[str] | None = Query(default=None),
    designation: list[str] | None = Query(default=None),
    search: str | None = Query(default=None),
):
    """The verification queue: every record with its evidence, by status."""
    rows = await asyncio.to_thread(_all_rows)
    wanted_status = {s for s in (status or []) if s and s != "all"}
    wanted_designation = {d for d in (designation or []) if d and d != "all"}
    needle = (search or "").strip().lower()
    items = []
    for row in rows:
        if wanted_status and row.get("classification_status") not in wanted_status:
            continue
        if wanted_designation and row.get("designation_id") not in wanted_designation:
            continue
        if needle and not any(
            needle in str(row.get(k) or "").lower()
            for k in ("name", "technology", "designation", "technology_stack", "interview_role")
        ):
            continue
        items.append(_review_item(row, rows))
    order = {"verification_required": 0, "provisional": 1, "verified": 2}
    items.sort(key=lambda i: (order.get(i["classification_status"], 3), (i["designation"] or "").lower(), i["name"].lower()))
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.get("classification_status") or ""] = counts.get(row.get("classification_status") or "", 0) + 1
    return {"status": "ok", "items": items, "count": len(items), "records": len(rows),
            "by_status": counts, "can_edit": _can_edit(request)}


@router.get("/designations/export.csv")
async def designations_export(request: Request):
    """Every record's classification beside its original technology value."""
    from core.spreadsheet_text import spreadsheet_text

    rows = await asyncio.to_thread(_all_rows)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_ALL)
    writer.writerow([
        "Record ID", "Name", "Stage", "Service", "Technology (as entered)", "Technical Designation",
        "Basis", "Technology stack", "Secondary skills", "Status", "Evidence", "Interview role (from the invite)",
        "Verified by", "Verified at",
    ])
    for row in sorted(rows, key=lambda r: ((r.get("designation") or "").lower(), (r.get("name") or "").lower())):
        writer.writerow([spreadsheet_text(str(v)) for v in (
            row.get("id") or "", row.get("name") or "", row.get("stage") or "", row.get("service_type") or "",
            row.get("technology") or "", row.get("designation") or "",
            "Target role" if row.get("designation_basis") == "target" else "Experience",
            row.get("technology_stack") or "",
            ", ".join(row.get("secondary_skills") or []), row.get("classification_status_label") or "",
            row.get("classification_source") or "", row.get("interview_role") or "",
            row.get("classification_verified_by") or "", row.get("classification_verified_at") or "",
        )])
    return Response(
        content="﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="candidate_designations.csv"'},
    )


@router.post("/designations/suggest")
async def designations_suggest(body: dict = Body(default={})):
    """What a list of skills points to. A suggestion only; nothing is stored."""
    from features import designation_taxonomy

    skills = (body or {}).get("skills")
    suggested = designation_taxonomy.suggest_from_skills(skills)
    found = designation_taxonomy.designation(suggested) if suggested else None
    return {
        "status": "ok",
        "designation_id": suggested,
        "designation": found["label"] if found else None,
        "stack_id": found["default_stack"] if found else None,
        "skills": designation_taxonomy.normalise_skills(skills),
    }


@router.get("/candidates/{cid}/classification")
async def candidate_classification_get(cid: str, request: Request):
    from features import candidate_classification, candidate_store

    row = await asyncio.to_thread(_row, cid)
    rows = await asyncio.to_thread(_all_rows)
    return {
        "status": "ok",
        "classification": _review_item(row, rows),
        "stored": await asyncio.to_thread(candidate_store.classification_record, row),
        "history": await asyncio.to_thread(candidate_classification.history, cid),
        "can_edit": _can_edit(request),
    }


def _apply_one(cid: str, row: dict, body: dict, by: str, *, action: str) -> dict:
    from features import candidate_classification

    evidence = {"source": body.get("evidence_source") or "review"}
    if body.get("resume_id"):
        evidence["resume_id"] = str(body["resume_id"])
    return candidate_classification.set_classification(
        cid,
        designation_id=str(body.get("designation_id") or ""),
        stack_id=str(body.get("stack_id") or ""),
        secondary_skills=body.get("secondary_skills"),
        status=str(body.get("status") or "provisional"),
        evidence=evidence,
        note=str(body.get("note") or ""),
        source_technology=row.get("technology") or "",
        basis=str(body.get("basis") or ""),
        by=by,
        action=action,
    )


@router.put("/candidates/{cid}/classification")
async def candidate_classification_put(cid: str, request: Request, body: dict = Body(default={})):
    """Record a designation, stack, skills and status. With
    `apply_to_duplicates`, the same goes on the person's other records too
    (each keeps its own row; nothing is merged)."""
    from features import candidate_classification

    _require_admin(request)
    by = _actor(request)
    row = await asyncio.to_thread(_row, cid)
    try:
        saved = await asyncio.to_thread(_apply_one, cid, row, body or {}, by, action="set")
        also = []
        if (body or {}).get("apply_to_duplicates"):
            rows = await asyncio.to_thread(_all_rows)
            for dup in _duplicates(row, rows):
                dup_row = await asyncio.to_thread(_row, dup["id"])
                await asyncio.to_thread(_apply_one, dup["id"], dup_row, body or {}, by, action="set_with_duplicate")
                also.append(dup["id"])
    except candidate_classification.ClassificationError as exc:
        return {"status": "error", "message": str(exc)}
    return {"status": "ok", "stored": saved, "also_applied_to": also}


@router.post("/candidates/{cid}/classification/verify")
async def candidate_classification_verify(cid: str, request: Request, body: dict = Body(default={})):
    """Confirm the designation the record shows, from the candidate's resume."""
    from features import candidate_classification, candidate_store

    _require_admin(request)
    row = await asyncio.to_thread(_row, cid)
    try:
        saved = await asyncio.to_thread(
            candidate_classification.verify, cid, by=_actor(request), note=str((body or {}).get("note") or ""),
            resume_id=str((body or {}).get("resume_id") or ""), source_technology=row.get("technology") or "", row=row,
            record=candidate_store.classification_record(row),
        )
    except candidate_classification.ClassificationError as exc:
        return {"status": "error", "message": str(exc)}
    return {"status": "ok", "stored": saved}


def _import_rows() -> list[dict]:
    # Every record, test records included, so the preview can account for each id.
    from features import candidate_store

    return candidate_store.list_candidates(stage="all", month="all", include_test_records=True)


@router.post("/designations/import/preview")
async def designations_import_preview(request: Request, body: dict = Body(default={})):
    """What an audit import would change. Writes nothing."""
    from features import candidate_classification

    _require_admin(request)
    rows = await asyncio.to_thread(_import_rows)
    try:
        preview = candidate_classification.import_preview((body or {}).get("seed") or {}, rows)
    except candidate_classification.ClassificationError as exc:
        return {"status": "error", "message": str(exc)}
    return {"status": "ok", **{k: v for k, v in preview.items() if not k.startswith("_")}}


@router.post("/designations/import/apply")
async def designations_import_apply(request: Request, body: dict = Body(default={})):
    """Apply a reviewed import. Requires {"confirm": "APPLY"}; any problem
    stops it before anything is written."""
    from features import candidate_classification

    _require_admin(request)
    if (body or {}).get("confirm") != "APPLY":
        return {"status": "error", "message": 'Preview first, then send {"confirm": "APPLY"} to apply'}
    rows = await asyncio.to_thread(_import_rows)
    try:
        result = await asyncio.to_thread(
            candidate_classification.import_apply, (body or {}).get("seed") or {}, rows, by=_actor(request),
        )
    except candidate_classification.ClassificationError as exc:
        return {"status": "error", "message": str(exc)}
    return {"status": "ok", **result}

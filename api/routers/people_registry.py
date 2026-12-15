"""The private people registry's status, for an administrator: counts, never names."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from core.operations_api_helpers import require_payroll_admin

router = APIRouter()


@router.get("/api/people-registry/status", dependencies=[Depends(require_payroll_admin)])
async def people_registry_status():
    """Where the names come from and whether the rules agree: counts, never names.

    Reads only. `self_check` replays every stored candidate name through the
    registry rules and through the rules the code carried, and counts any
    disagreement (phase 1 only).
    """
    from features import candidate_store, people_registry

    rows = candidate_store._load().get("candidates") or []
    names = [str(row.get("name") or "") for row in rows if isinstance(row, dict)]
    return {
        "status": "ok",
        "registry": people_registry.status(),
        "self_check": people_registry.self_check(names),
    }

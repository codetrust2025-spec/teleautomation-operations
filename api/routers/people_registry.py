"""The private people registry's status, for an administrator: counts, never names."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from core.operations_api_helpers import require_payroll_admin

router = APIRouter()


@router.get("/api/people-registry/status", dependencies=[Depends(require_payroll_admin)])
async def people_registry_status():
    """Where the names come from: the file, its digest and counts, never names."""
    from features import people_registry

    return {"status": "ok", "registry": people_registry.status()}
